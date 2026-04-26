from __future__ import annotations

import asyncio
import io
import logging
import os
import random
import re
import time
import statistics
import zipfile
from collections import Counter
from datetime import date, timedelta
from io import StringIO

import aiohttp
import pandas as pd
import requests as _requests
from dotenv import load_dotenv

from data.edgar import _load_cik_map

load_dotenv()

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

_SP500_CACHE: list[str] | None = None
_EDGAR_HEADERS = {
    "User-Agent": "Pantheon Trading System pantheon@example.com",
    "Accept-Encoding": "gzip, deflate",
}
_REQUEST_DELAY = 0.15   # 150 ms — safe under SEC's 10 req/sec rate limit
_CONCURRENCY = 8        # 8 concurrent requests, well under 10 req/sec

# Lazy semaphore — re-created whenever the running event loop changes so that
# tests using per-test event loops never see "Future attached to a different loop".
_SEMAPHORE: asyncio.Semaphore | None = None
_SEMAPHORE_LOOP: object = None

_TICKER_RE = re.compile(r"\(([A-Z]{1,5})\)")
_EFTS_BASE = "https://efts.sec.gov/LATEST/search-index"

# ── Scoring tables ─────────────────────────────────────────────────────────────

POSITIVE_SOURCES = {
    "insider_buys", "institutional_accumulation", "ftd",
    "event_filings", "earnings_surprise", "momentum",
    "volume_anomaly", "extreme_put_oi",
    "13f_new_holders", "google_rising",
}
NEGATIVE_SOURCES = {
    "insider_sells", "extreme_call_oi",
    "13f_exits", "google_falling",
}

# ── Alpaca data settings ───────────────────────────────────────────────────────

_ALPACA_DATA_BASE = "https://data.alpaca.markets"
# Calendar history window for daily bars (needs enough rows for 21-bar momentum).
_ALPACA_BAR_CALENDAR_DAYS = int(os.environ.get("ALPACA_BAR_CALENDAR_DAYS", "420"))
_ACCESSION_RE = re.compile(r"\d{10}-\d{2}-\d{6}")


def _alpaca_bar_feed_list() -> list[str]:
    """
    Market-data feeds to try in order (first that returns enough bars wins).

    Default **iex** only — works on Alpaca Basic / free paper without SIP.
    SIP needs Algo Trader Plus; set ``ALPACA_DATA_FEED=sip,iex`` if subscribed.
    """
    raw = os.environ.get("ALPACA_DATA_FEED", "iex").strip().lower()
    feeds = [p.strip() for p in raw.split(",") if p.strip()]
    return feeds or ["iex"]


def _alpaca_bar_page_limit() -> int:
    """Bars API ``limit`` per page (max 10000; lower = more HTTP round-trips)."""
    try:
        n = int(os.environ.get("ALPACA_BAR_PAGE_LIMIT", "10000"))
    except ValueError:
        n = 10000
    return max(100, min(n, 10000))


def _alpaca_data_rpm() -> float:
    """Target Alpaca market-data requests per minute (Basic ≈ 200; default 150 for margin)."""
    try:
        rpm = float(os.environ.get("ALPACA_DATA_RPM", "150") or "150")
    except ValueError:
        rpm = 150.0
    return max(20.0, min(rpm, 195.0))


def _alpaca_options_feed() -> str:
    """
    Options snapshot ``feed`` param. ``indicative`` aligns with Basic; ``opra`` needs paid tier.
    Override with ``ALPACA_OPTIONS_FEED``.
    """
    return (os.environ.get("ALPACA_OPTIONS_FEED", "indicative") or "indicative").strip().lower()


def _alpaca_429_delay(headers, attempt: int) -> float:
    """Seconds to wait after HTTP 429 (Retry-After / X-RateLimit-Reset / exponential)."""
    if not headers:
        return min(90.0, 2.0 * (2 ** min(attempt, 6)))
    ra = headers.get("Retry-After")
    if ra:
        try:
            return float(ra) + 0.25
        except (TypeError, ValueError):
            pass
    reset = headers.get("X-RateLimit-Reset")
    if reset:
        try:
            return max(1.0, float(reset) - time.time() + 0.5)
        except (TypeError, ValueError):
            pass
    return min(90.0, 2.0 * (2 ** min(attempt, 6)))


def _normalize_accession(value: str) -> str:
    """
    Normalize SEC accession strings to digits-only form for robust matching.
    Example: 0000320193-24-000123 -> 000032019324000123
    """
    if not value:
        return ""
    match = _ACCESSION_RE.search(value)
    if match:
        value = match.group(0)
    return re.sub(r"[^0-9]", "", value)


def _efts_page_count(env_name: str, default: int = 3) -> int:
    """How many EFTS pages (100 hits each) to pull; bounded for SEC politeness."""
    try:
        n = int(os.environ.get(env_name, str(default)))
    except ValueError:
        n = default
    return max(1, min(n, 10))

# ── Macro regime defaults ──────────────────────────────────────────────────────

_DEFAULT_MACRO: dict = {
    "vix": 0.0,
    "yield_curve": 0.0,
    "credit_spread": 0.0,
    "fed_funds": 0.0,
    "regime": "neutral",
    "max_positions": 25,
    "conviction_threshold": 0.6,
}

# ── Google Trends search-term overrides for high-volume tickers ────────────────

_TRENDS_TERMS: dict[str, str] = {
    "AAPL": "Apple iPhone", "MSFT": "Microsoft", "GOOGL": "Google Search",
    "GOOG": "Google Search", "AMZN": "Amazon", "META": "Facebook",
    "TSLA": "Tesla", "NVDA": "Nvidia", "NFLX": "Netflix",
    "JPM": "JPMorgan Chase", "V": "Visa card", "MA": "Mastercard",
    "UNH": "UnitedHealth", "COST": "Costco", "HD": "Home Depot",
    "BAC": "Bank of America", "WMT": "Walmart", "XOM": "Exxon",
    "CVX": "Chevron", "LLY": "Eli Lilly", "ABBV": "AbbVie",
    "PG": "Procter Gamble", "PFE": "Pfizer", "MRK": "Merck",
    "ORCL": "Oracle", "ADBE": "Adobe", "AMD": "AMD processor",
    "INTC": "Intel", "IBM": "IBM", "QCOM": "Qualcomm",
    "CSCO": "Cisco", "INTU": "Intuit", "NOW": "ServiceNow",
    "PANW": "Palo Alto Networks", "UBER": "Uber", "DIS": "Disney",
    "SBUX": "Starbucks", "MCD": "McDonald's", "NKE": "Nike",
    "PYPL": "PayPal", "CRM": "Salesforce", "SNOW": "Snowflake",
    "ABNB": "Airbnb", "SPOT": "Spotify",
}

# ── 13F cache (quarterly data — recomputed once per day) ──────────────────────

_13F_CACHE: tuple[list[str], list[str]] | None = None
_13F_CACHE_DAY: date | None = None

# ── S&P 500 name map (for 13F matching) ───────────────────────────────────────

_SP500_NAME_MAP: dict[str, str] | None = None  # normalized_name → ticker


def _get_semaphore() -> asyncio.Semaphore:
    global _SEMAPHORE, _SEMAPHORE_LOOP
    try:
        loop: object = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _SEMAPHORE is None or _SEMAPHORE_LOOP is not loop:
        _SEMAPHORE = asyncio.Semaphore(_CONCURRENCY)
        _SEMAPHORE_LOOP = loop
    return _SEMAPHORE


# ── S&P 500 universe ──────────────────────────────────────────────────────────

def _get_sp500_tickers() -> list[str]:
    """
    Fetch the S&P 500 constituent list from Wikipedia.
    Uses requests with a browser User-Agent (Wikipedia blocks the default
    urllib agent). Cached for the process lifetime.
    """
    global _SP500_CACHE
    if _SP500_CACHE is None:
        url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        }
        resp = _requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
        table = pd.read_html(StringIO(resp.text))[0]
        _SP500_CACHE = table["Symbol"].str.replace(".", "-", regex=False).tolist()
        logger.info("S&P 500 tickers loaded from Wikipedia: %d", len(_SP500_CACHE))
    return _SP500_CACHE


def _normalize_company_name(name: str) -> str:
    """Normalize a company name for fuzzy matching against 13F NAMEOFISSUER."""
    name = name.lower().strip()
    for suffix in [
        ", inc.", " inc.", " inc", ", corp.", " corp.", " corp",
        ", ltd.", " ltd.", " ltd", " llc", " lp", " plc",
        " co.", " co", " class a", " class b", " class c",
        " common stock", " ordinary shares", ", the",
    ]:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    name = re.sub(r"[^a-z0-9 ]", " ", name)
    return re.sub(r"\s+", " ", name).strip()


def _get_sp500_name_map() -> dict[str, str]:
    """Return {normalized_company_name: ticker} from Wikipedia S&P 500 table."""
    global _SP500_NAME_MAP
    if _SP500_NAME_MAP is not None:
        return _SP500_NAME_MAP
    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }
    try:
        resp = _requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
        table = pd.read_html(StringIO(resp.text))[0]
    except Exception as exc:
        logger.warning("Failed to fetch S&P 500 name map: %s", exc)
        _SP500_NAME_MAP = {}
        return {}
    result: dict[str, str] = {}
    for _, row in table.iterrows():
        ticker = str(row.get("Symbol", "")).replace(".", "-")
        name = str(row.get("Security", ""))
        normalized = _normalize_company_name(name)
        if normalized:
            result[normalized] = ticker
    _SP500_NAME_MAP = result
    return result


# ── HTTP helper ───────────────────────────────────────────────────────────────

async def _safe_get(
    session: aiohttp.ClientSession,
    url: str,
    label: str,
    params: dict | None = None,
    binary: bool = False,
    as_text: bool = False,
) -> dict | list | bytes | str | None:
    """
    Single GET with global concurrency and rate-limit handling. Never raises.

    params   → passed directly to aiohttp (URL encoding handled by aiohttp)
    binary   → returns bytes (for zip downloads)
    as_text  → returns str  (for .txt / HTML documents)
    default  → parses and returns JSON dict/list

    On 429: backs off using Retry-After / X-RateLimit-Reset when available.
    On any other failure: logs ERROR and returns None.
    """
    async def _read(resp: aiohttp.ClientResponse) -> dict | list | bytes | str:
        if binary:
            return await resp.read()
        if as_text:
            return await resp.text(errors="replace")
        return await resp.json(content_type=None)

    async with _get_semaphore():
        await asyncio.sleep(_REQUEST_DELAY)
        logger.debug("Fetching %s", label)
        for attempt in range(3):
            try:
                async with session.get(
                    url,
                    params=params,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as resp:
                    if resp.status == 404 and label.startswith("ftd_"):
                        logger.info(
                            "FTD file not yet published for %s (expected around month boundary)",
                            label,
                        )
                        return None
                    if resp.status == 429:
                        delay = _alpaca_429_delay(resp.headers, attempt)
                        logger.warning("Rate limited on %s — waiting %.1fs", label, delay)
                        await asyncio.sleep(delay)
                        continue
                    resp.raise_for_status()
                    return await _read(resp)
            except Exception as exc:
                if attempt == 2:
                    logger.error("Fetch failed for %s: %s", label, exc)
                    return None
                await asyncio.sleep(1.0 + attempt)
        return None


# ── Ticker extraction helper ──────────────────────────────────────────────────

def _extract_tickers_from_hits(hits: list, sp500: set[str]) -> list[str]:
    """Extract S&P 500 tickers from EDGAR EFTS search result hits."""
    found = []
    for hit in hits:
        names = hit.get("_source", {}).get("display_names", [])
        if isinstance(names, str):
            names = [names]
        for name in names:
            for m in _TICKER_RE.finditer(name):
                t = m.group(1)
                if t in sp500:
                    found.append(t)
    return found


# ── Signal source 1: Insider cluster buys ────────────────────────────────────

async def _get_insider_cluster_buys(
    sp500: set[str],
    session: aiohttp.ClientSession,
    days: int = 14,
) -> list[str]:
    """
    Fetch Form 4 open-market purchase filings via EDGAR EFTS (multi-page).
    Flags tickers where 2+ distinct insiders bought within the window.
    Pages: EFTS_FORM4_BUY_PAGES (default 3) × 100 hits, under SEC rate limits.
    """
    start_date = (date.today() - timedelta(days=days)).isoformat()
    base = {
        "q": '"transaction code" "P"',
        "forms": "4",
        "dateRange": "custom",
        "startdt": start_date,
        "_source": "display_names,file_date,entity_name",
        "size": "100",
    }
    all_hits: list[dict] = []
    for page in range(_efts_page_count("EFTS_FORM4_BUY_PAGES", 3)):
        data = await _safe_get(
            session,
            _EFTS_BASE,
            f"insider_form4_p{page}",
            params={**base, "from": str(page * 100)},
        )
        if not data:
            break
        chunk = data.get("hits", {}).get("hits", [])
        if not chunk:
            break
        all_hits.extend(chunk)

    filer_map: dict[str, set[str]] = {}
    for hit in all_hits:
        src = hit.get("_source", {})
        entity_name = src.get("entity_name", "")
        names = src.get("display_names", [])
        if isinstance(names, str):
            names = [names]
        for name in names:
            for m in _TICKER_RE.finditer(name):
                t = m.group(1)
                if t in sp500:
                    filer_map.setdefault(t, set()).add(entity_name)

    cluster_tickers = [t for t, filers in filer_map.items() if len(filers) >= 2]
    logger.info(
        "insider_buys | Form 4 hits=%d (multi-page) | cluster tickers=%d",
        len(all_hits),
        len(cluster_tickers),
    )
    return cluster_tickers


# ── Signal source 2: Institutional accumulation (SC 13G proxy) ───────────────

async def _get_institutional_accumulation(
    sp500: set[str],
    session: aiohttp.ClientSession,
    days: int = 30,
) -> list[str]:
    """
    Search EDGAR EFTS for recent SC 13G and SC 13G/A filings.
    SC 13G  = new passive institutional position (≥5% stake).
    SC 13G/A = amendment — often signals an increase in position.

    Returns all S&P 500 tickers found across both filing types.
    Replaces FINRA short interest (CDN blocks non-browser User-Agent).
    """
    start = (date.today() - timedelta(days=days)).isoformat()
    base_params: dict = {
        "dateRange": "custom",
        "startdt": start,
        "_source": "display_names,file_date",
        "size": "100",
    }
    n_pages = _efts_page_count("EFTS_13G_PAGES", 2)

    async def _scroll_13g(form: str, label: str) -> list[dict]:
        hits: list[dict] = []
        for page in range(n_pages):
            data = await _safe_get(
                session,
                _EFTS_BASE,
                f"{label}_p{page}",
                params={**base_params, "forms": form, "from": str(page * 100)},
            )
            if not data:
                break
            chunk = data.get("hits", {}).get("hits", [])
            if not chunk:
                break
            hits.extend(chunk)
        return hits

    hits_13g, hits_13ga = await asyncio.gather(
        _scroll_13g("SC 13G", "13G_search"),
        _scroll_13g("SC 13G/A", "13GA_search"),
        return_exceptions=True,
    )

    tickers_13g: set[str] = set()
    tickers_13ga: set[str] = set()

    if hits_13g and not isinstance(hits_13g, Exception):
        tickers_13g = set(_extract_tickers_from_hits(hits_13g, sp500))
    if hits_13ga and not isinstance(hits_13ga, Exception):
        tickers_13ga = set(_extract_tickers_from_hits(hits_13ga, sp500))

    all_tickers = list(tickers_13g | tickers_13ga)
    logger.info(
        "institutional_accumulation | 13G hits=%d tickers=%d | 13G/A hits=%d tickers=%d | union=%d",
        len(hits_13g) if isinstance(hits_13g, list) else 0,
        len(tickers_13g),
        len(hits_13ga) if isinstance(hits_13ga, list) else 0,
        len(tickers_13ga),
        len(all_tickers),
    )
    return all_tickers


# ── Signal source 3: Failed-to-deliver spikes ────────────────────────────────

async def _get_ftd_signals(
    sp500: set[str],
    session: aiohttp.ClientSession,
) -> list[str]:
    """
    Download SEC FTD bulk zip files directly — no index-page scraping.

    URL pattern:
        https://www.sec.gov/files/data/fails-deliver-data/cnsfails{YYYYMM}{half}.zip
    half = 'a' (first half) or 'b' (second half of month).
    Tries candidates newest-first until 2 files are downloaded.
    Flags tickers with FTDs > 10,000 AND > 50% spike vs prior period.
    """
    today = date.today()

    # Candidate (year, month, half) tuples, newest first
    candidates: list[tuple[int, int, str]] = []
    for months_back in range(0, 6):
        month = today.month - months_back
        year = today.year
        while month <= 0:
            month += 12
            year -= 1
        for half in ("b", "a"):
            candidates.append((year, month, half))

    _FTD_BASE = (
        "https://www.sec.gov/files/data/fails-deliver-data/"
        "cnsfails{}{:02d}{}.zip"
    )

    def _parse_ftd_zip(content: bytes) -> pd.DataFrame:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            fname = zf.namelist()[0]
            raw = zf.read(fname).decode("latin-1", errors="replace")
        df = pd.read_csv(
            io.StringIO(raw), sep="|", header=0, dtype=str, on_bad_lines="skip"
        )
        df.columns = [c.strip() for c in df.columns]
        return df

    def _get_qty(df: pd.DataFrame) -> pd.Series:
        sym_col = next((c for c in df.columns if "SYMBOL" in c.upper()), None)
        qty_col = next(
            (c for c in df.columns if "QUANTITY" in c.upper() or "FAIL" in c.upper()),
            None,
        )
        if not sym_col or not qty_col:
            return pd.Series(dtype=float)
        grp = df[[sym_col, qty_col]].copy()
        grp[qty_col] = pd.to_numeric(grp[qty_col], errors="coerce")
        return grp.groupby(sym_col)[qty_col].sum()

    dfs: list[pd.DataFrame] = []
    downloaded = 0

    for year, month, half in candidates:
        if downloaded >= 2:
            break
        url = _FTD_BASE.format(year, month, half)
        content = await _safe_get(
            session, url, f"ftd_{year}{month:02d}{half}", binary=True
        )
        if not content or not isinstance(content, bytes):
            continue
        try:
            dfs.append(_parse_ftd_zip(content))
            downloaded += 1
        except Exception as exc:
            logger.warning(
                "FTD | failed to parse cnsfails%d%02d%s.zip: %s",
                year, month, half, exc,
            )

    if downloaded < 2:
        logger.warning("FTD | only %d zip(s) downloaded — skipping", downloaded)
        return []

    qty_new = _get_qty(dfs[0])  # dfs[0] = most recent
    qty_old = _get_qty(dfs[1])

    flagged: list[str] = []
    for ticker in sp500:
        q_new = qty_new.get(ticker)
        q_old = qty_old.get(ticker)
        if q_new is None or q_new <= 0:
            continue
        if q_new > 10_000 and (q_old is None or q_old == 0 or q_new > q_old * 1.5):
            flagged.append(ticker)

    logger.info(
        "ftd | zips downloaded=%d | tickers_flagged=%d",
        downloaded,
        len(flagged),
    )
    return flagged


# ── Signal source 4: Event filings ───────────────────────────────────────────

async def _get_event_filings(
    sp500: set[str],
    session: aiohttp.ClientSession,
    days: int = 30,
) -> list[str]:
    """
    Three concurrent EFTS searches for high-signal corporate events:
      SC 13D  — activist stake (>5%, with intent)
      SC TO-T — tender offer (merger target)
      10-12B  — spin-off registration

    Form types are passed as aiohttp params dict so that aiohttp handles
    URL encoding correctly (SC 13D → SC%2013D, not SC+13D).
    """
    start = (date.today() - timedelta(days=days)).isoformat()
    form_configs = [
        ("SC 13D",  {"forms": "SC 13D",  "dateRange": "custom", "startdt": start,
                     "_source": "display_names,file_date", "size": "40"}),
        ("SC TO-T", {"forms": "SC TO-T", "dateRange": "custom", "startdt": start,
                     "_source": "display_names,file_date", "size": "40"}),
        ("10-12B",  {"forms": "10-12B",  "dateRange": "custom", "startdt": start,
                     "_source": "display_names,file_date", "size": "40"}),
    ]

    raw_results = await asyncio.gather(
        *[_safe_get(session, _EFTS_BASE, f"events_{label}", params=params)
          for label, params in form_configs],
        return_exceptions=True,
    )

    found: set[str] = set()
    counts: dict[str, int] = {}

    for (label, _), result in zip(form_configs, raw_results):
        if isinstance(result, Exception) or not result:
            counts[label] = 0
            continue
        tickers = _extract_tickers_from_hits(
            result.get("hits", {}).get("hits", []), sp500
        )
        counts[label] = len(tickers)
        found.update(tickers)

    logger.info(
        "event_filings | SC 13D=%d | SC TO-T=%d | 10-12B=%d",
        counts.get("SC 13D", 0),
        counts.get("SC TO-T", 0),
        counts.get("10-12B", 0),
    )
    return list(found)


# ── Signal source 5: Earnings surprises from 8-K filings ─────────────────────

async def _get_earnings_surprises(
    sp500: set[str],
    session: aiohttp.ClientSession,
    days: int = 30,
) -> list[str]:
    """
    Find S&P 500 tickers with material EPS surprises in recent 8-K filings.
    Step 1: EFTS search for recent 8-Ks (multi-page, 100 hits per page).
    Step 2: Fetch primary documents and parse for EPS data (capped).
    Wrapped with a 90-second timeout.
    """
    async def _inner() -> list[str]:
        start = (date.today() - timedelta(days=days)).isoformat()
        base_params = {
            "forms": "8-K",
            "dateRange": "custom",
            "startdt": start,
            "_source": "display_names,file_date,period_of_report",
            "size": "100",
        }
        hits: list[dict] = []
        for page in range(_efts_page_count("EFTS_8K_PAGES", 5)):
            data = await _safe_get(
                session,
                _EFTS_BASE,
                f"earnings_8k_search_p{page}",
                params={**base_params, "from": str(page * 100)},
            )
            if not data:
                break
            chunk = data.get("hits", {}).get("hits", [])
            if not chunk:
                break
            hits.extend(chunk)

        if not hits:
            logger.info("earnings_surprise | EFTS returned 0 hits across pages")
            return []

        # Collect one accession per S&P 500 ticker
        seen: dict[str, str] = {}
        for hit in hits:
            accession = _normalize_accession(hit.get("_id", ""))
            if not accession:
                continue
            names = hit.get("_source", {}).get("display_names", [])
            if isinstance(names, str):
                names = [names]
            for name in names:
                for m in _TICKER_RE.finditer(name):
                    t = m.group(1)
                    if t in sp500 and t not in seen:
                        seen[t] = accession

        max_docs = int(os.environ.get("EARNINGS_8K_MAX_DOCS", "20"))
        max_docs = max(4, min(max_docs, 40))
        candidates = list(seen.items())[:max_docs]

        logger.info(
            "earnings_surprise | EFTS hits=%d | sp500_8k_tickers=%d | doc_cap=%d",
            len(hits),
            len(seen),
            max_docs,
        )
        cik_map = _load_cik_map()

        _reported_re = re.compile(
            r"\$(\d+\.\d+)\s+per\s+(?:diluted\s+)?share", re.IGNORECASE
        )
        _consensus_re = re.compile(
            r"(?:consensus|estimate[sd]?|expected?|analyst)[^\$]{0,60}\$(\d+\.\d+)",
            re.IGNORECASE,
        )
        _surprise_re = re.compile(
            r"\b(?:exceeded|surpassed|beat|missed|fell\s+short)\b", re.IGNORECASE
        )

        flagged: list[str] = []
        fetched = 0
        matched_submission = 0
        matched_index_fallback = 0

        for ticker, accession in candidates:
            cik = cik_map.get(ticker.upper())
            if not cik:
                continue

            # Fetch submissions JSON to locate the primary document
            subs = await _safe_get(
                session,
                f"https://data.sec.gov/submissions/CIK{cik}.json",
                f"subs_{ticker}",
            )
            if not subs:
                continue

            filings = subs.get("filings", {}).get("recent", {})
            primary_doc = None
            for acc, pdoc in zip(
                filings.get("accessionNumber", []),
                filings.get("primaryDocument", []),
            ):
                if _normalize_accession(str(acc)) == accession:
                    primary_doc = pdoc
                    matched_submission += 1
                    break

            accession_clean = _normalize_accession(accession)
            doc_url = None
            if primary_doc:
                doc_url = (
                    f"https://www.sec.gov/Archives/edgar/data/"
                    f"{int(cik)}/{accession_clean}/{primary_doc}"
                )
            else:
                # Fallback: enumerate filing directory index when recent arrays miss mapping.
                idx_url = (
                    f"https://www.sec.gov/Archives/edgar/data/"
                    f"{int(cik)}/{accession_clean}/index.json"
                )
                idx_data = await _safe_get(
                    session,
                    idx_url,
                    f"8k_index_{ticker}",
                )
                if isinstance(idx_data, dict):
                    item_list = (
                        idx_data.get("directory", {}).get("item", [])
                        if isinstance(idx_data.get("directory"), dict)
                        else []
                    )
                    names = [
                        str(it.get("name", ""))
                        for it in item_list
                        if isinstance(it, dict)
                    ]
                    preferred = sorted(
                        [
                            n for n in names
                            if n.lower().endswith((".htm", ".html", ".txt", ".xml"))
                        ],
                        key=lambda n: (
                            0 if "8-k" in n.lower() or "form8" in n.lower() else 1,
                            len(n),
                        ),
                    )
                    if preferred:
                        doc_url = (
                            f"https://www.sec.gov/Archives/edgar/data/"
                            f"{int(cik)}/{accession_clean}/{preferred[0]}"
                        )
                        matched_index_fallback += 1

            if not doc_url:
                continue

            text = await _safe_get(
                session, doc_url, f"8k_doc_{ticker}", as_text=True
            )
            if not text:
                continue

            fetched += 1
            flagged_this = False

            reported_m = _reported_re.findall(text)
            consensus_m = _consensus_re.findall(text)
            if reported_m and consensus_m:
                try:
                    reported = float(reported_m[0])
                    consensus = float(consensus_m[0])
                    if abs(consensus) > 0:
                        surprise_pct = (reported - consensus) / abs(consensus)
                        if abs(surprise_pct) > 0.05:
                            flagged_this = True
                except (ValueError, ZeroDivisionError):
                    pass

            if not flagged_this and _surprise_re.search(text):
                flagged_this = True

            if flagged_this:
                flagged.append(ticker)

        logger.info(
            "earnings_surprise | 8-Ks fetched=%d | tickers flagged=%d | "
            "matched_subs=%d | index_fallback=%d",
            fetched,
            len(flagged),
            matched_submission,
            matched_index_fallback,
        )
        return flagged

    try:
        return await asyncio.wait_for(_inner(), timeout=90.0)
    except asyncio.TimeoutError:
        logger.warning("earnings_surprise | timed out at 90s")
        return []


# ── Signal source 6+7: Price momentum + volume anomaly (Alpaca) ──────────────

async def _get_price_signals(
    sp500: set[str],
) -> tuple[list[str], list[str]]:
    """
    Returns (momentum_tickers, volume_anomaly_tickers).

    Uses **Alpaca Market Data v2** ``GET /v2/stocks/bars`` with ``start``/``end``,
    pagination, and ``ALPACA_DATA_FEED`` (default **iex** for Basic / free paper).

    Requests are **serial** with spacing from ``ALPACA_DATA_RPM`` (default 150/min,
    under Alpaca Basic’s ~200/min) plus **429** backoff using ``Retry-After`` /
    ``X-RateLimit-Reset`` when present.

    Momentum: return from bar[0] to bar[-21] (skips last 20 days). Flags top
    quintile (>80th pct) and names within 3% of 52-week high.

    Volume anomaly: latest volume > mean + 2σ of prior bars.
    """
    async def _inner() -> tuple[list[str], list[str]]:
        api_key = os.environ.get("ALPACA_API_KEY", "")
        secret_key = os.environ.get("ALPACA_SECRET_KEY", "")
        if not api_key or not secret_key:
            logger.warning("price_signals | ALPACA_API_KEY/ALPACA_SECRET_KEY not set — skipping")
            return [], []

        alpaca_headers = {
            "APCA-API-KEY-ID": api_key,
            "APCA-API-SECRET-KEY": secret_key,
        }

        feeds_try = _alpaca_bar_feed_list()
        rpm = _alpaca_data_rpm()
        gap = 60.0 / rpm
        bar_limit = _alpaca_bar_page_limit()
        end_d = date.today()
        start_d = end_d - timedelta(days=_ALPACA_BAR_CALENDAR_DAYS)
        start_s, end_s = start_d.isoformat(), end_d.isoformat()

        logger.info(
            "price_signals | Alpaca v2 bars | window=%s→%s (%d cal days) | feeds=%s | "
            "~%.0f req/min serial",
            start_s,
            end_s,
            _ALPACA_BAR_CALENDAR_DAYS,
            ",".join(feeds_try),
            rpm,
        )

        tickers = sorted(sp500)
        rate_lock = asyncio.Lock()
        next_allowed: list[float] = [0.0]

        momentum_scores: dict[str, float] = {}
        near_52wk_flags: dict[str, bool] = {}
        volume_anomaly: list[str] = []
        processed = 0
        n_too_short = 0
        n_empty = 0

        async def _fetch_bars_v2(
            session: aiohttp.ClientSession, ticker: str
        ) -> list[dict] | None:
            """Pull full daily history via v2 bars API; try each feed until ≥22 rows."""
            url = f"{_ALPACA_DATA_BASE}/v2/stocks/bars"
            for feed in feeds_try:
                merged: list[dict] = []
                page_token: str | None = None
                for _page in range(25):
                    params: dict[str, str] = {
                        "symbols": ticker,
                        "timeframe": "1Day",
                        "start": start_s,
                        "end": end_s,
                        "limit": str(bar_limit),
                        "feed": feed,
                        "sort": "asc",
                        "adjustment": "raw",
                    }
                    if page_token:
                        params["page_token"] = page_token
                    data: dict | list | None = None
                    for attempt in range(12):
                        retry_after_sleep = 0.0
                        got_response = False
                        try:
                            async with rate_lock:
                                now = time.monotonic()
                                if now < next_allowed[0]:
                                    await asyncio.sleep(next_allowed[0] - now)
                                async with session.get(
                                    url,
                                    params=params,
                                    timeout=aiohttp.ClientTimeout(total=25),
                                ) as resp:
                                    hdrs = resp.headers
                                    if resp.status == 403:
                                        logger.debug(
                                            "price_signals | %s feed=%s HTTP 403 (try next feed)",
                                            ticker,
                                            feed,
                                        )
                                        data = None
                                        got_response = True
                                    elif resp.status == 429:
                                        retry_after_sleep = _alpaca_429_delay(hdrs, attempt)
                                        logger.info(
                                            "price_signals | %s HTTP 429 — sleeping %.1fs",
                                            ticker,
                                            retry_after_sleep,
                                        )
                                        next_allowed[0] = time.monotonic() + gap
                                    elif resp.status in (400, 404, 422):
                                        data = None
                                        got_response = True
                                    else:
                                        resp.raise_for_status()
                                        data = await resp.json(content_type=None)
                                        got_response = True
                                next_allowed[0] = time.monotonic() + gap
                        except Exception as exc:
                            logger.debug("price_signals | %s feed=%s error: %s", ticker, feed, exc)
                            async with rate_lock:
                                next_allowed[0] = time.monotonic() + gap
                            data = None
                            break
                        if retry_after_sleep > 0:
                            await asyncio.sleep(retry_after_sleep)
                            continue
                        if got_response:
                            break
                    else:
                        data = None

                    if not isinstance(data, dict):
                        break

                    bars_block = data.get("bars")
                    chunk: list[dict] = []
                    if isinstance(bars_block, dict):
                        chunk = (
                            bars_block.get(ticker)
                            or bars_block.get(ticker.upper())
                            or next(iter(bars_block.values()), [])
                        ) or []
                    elif isinstance(bars_block, list):
                        chunk = bars_block

                    merged.extend(chunk)
                    page_token = data.get("next_page_token") if isinstance(data, dict) else None
                    if not page_token:
                        break

                # De-dupe by bar timestamp
                seen_t: set[str] = set()
                deduped: list[dict] = []
                for b in merged:
                    ts = str(b.get("t", ""))
                    if ts and ts not in seen_t:
                        seen_t.add(ts)
                        deduped.append(b)
                deduped.sort(key=lambda b: str(b.get("t", "")))

                if len(deduped) >= 22:
                    return deduped
            return None

        async with aiohttp.ClientSession(headers=alpaca_headers) as session:
            for ticker in tickers:
                bars = await _fetch_bars_v2(session, ticker)
                if not bars:
                    n_empty += 1
                    continue
                if len(bars) < 22:
                    n_too_short += 1
                    continue

                processed += 1
                closes = [float(b["c"]) for b in bars]
                highs = [float(b["h"]) for b in bars]
                vols = [float(b["v"]) for b in bars]

                if closes[0] > 0:
                    momentum_scores[ticker] = (closes[-21] - closes[0]) / closes[0]

                high_52wk = max(highs)
                near_52wk_flags[ticker] = (
                    high_52wk > 0 and closes[-1] >= high_52wk * 0.97
                )

                baseline_vols = vols[:-1]
                if len(baseline_vols) >= 2:
                    mean_v = sum(baseline_vols) / len(baseline_vols)
                    std_v = statistics.stdev(baseline_vols)
                    if std_v > 0 and vols[-1] > mean_v + 2 * std_v:
                        volume_anomaly.append(ticker)

        # Top quintile by momentum score (80th percentile)
        sorted_scores = sorted(momentum_scores.items(), key=lambda x: x[1])
        n = len(sorted_scores)
        p80_cutoff = sorted_scores[int(n * 0.80)][1] if n > 0 else float("inf")

        top_quintile = {t for t, s in sorted_scores if s >= p80_cutoff}
        near_high = {t for t, flag in near_52wk_flags.items() if flag}
        momentum_tickers = list(top_quintile | near_high)

        logger.info(
            "price_signals | ok=%d empty=%d short=%d | "
            "momentum_flagged=%d volume_anomaly_flagged=%d",
            processed,
            n_empty,
            n_too_short,
            len(momentum_tickers),
            len(volume_anomaly),
        )
        return momentum_tickers, volume_anomaly

    try:
        return await asyncio.wait_for(_inner(), timeout=900.0)
    except asyncio.TimeoutError:
        logger.warning("price_signals | timed out at 900s")
        return [], []


# ── Signal source 8: Insider cluster sells ────────────────────────────────────

async def _get_insider_cluster_sells(
    sp500: set[str],
    session: aiohttp.ClientSession,
    days: int = 14,
) -> list[str]:
    """
    Form 4 open-market sales (transaction code S). Excludes F (tax withholding).
    Flags tickers where 3+ distinct insiders sold within the window.
    NEGATIVE signal — contributes -1 to net score.
    """
    start_date = (date.today() - timedelta(days=days)).isoformat()
    params = {
        "q": '"transaction code" "S"',
        "forms": "4",
        "dateRange": "custom",
        "startdt": start_date,
        "_source": "display_names,file_date,entity_name",
        "from": "0",
        "size": "100",
    }
    all_hits: list[dict] = []
    for page in range(_efts_page_count("EFTS_FORM4_SELL_PAGES", 3)):
        data = await _safe_get(
            session,
            _EFTS_BASE,
            f"insider_form4_sells_p{page}",
            params={**params, "from": str(page * 100)},
        )
        if not data:
            break
        chunk = data.get("hits", {}).get("hits", [])
        if not chunk:
            break
        all_hits.extend(chunk)

    filer_map: dict[str, set[str]] = {}
    for hit in all_hits:
        src = hit.get("_source", {})
        entity_name = src.get("entity_name", "")
        names = src.get("display_names", [])
        if isinstance(names, str):
            names = [names]
        for name in names:
            for m in _TICKER_RE.finditer(name):
                t = m.group(1)
                if t in sp500:
                    filer_map.setdefault(t, set()).add(entity_name)

    # Higher threshold (3+) because insiders sell for many non-bearish reasons
    cluster_tickers = [t for t, filers in filer_map.items() if len(filers) >= 3]
    logger.info(
        "insider_sells | Form 4 hits=%d (multi-page) | cluster sell tickers=%d",
        len(all_hits),
        len(cluster_tickers),
    )
    return cluster_tickers


# ── Signal source 9: Options put/call ratio extremes (Alpaca) ─────────────────

async def _get_options_flow_signals(
    sp500: set[str],
    candidates: list[str],
) -> tuple[list[str], list[str]]:
    """
    Returns (extreme_put_tickers, extreme_call_tickers).
    extreme_put  = put/call OI ratio > 2.0 → contrarian long (too much pessimism)
    extreme_call = put/call OI ratio < 0.3 → contrarian short (too much optimism)

    Processes top 50 candidates only. Serial requests spaced by ``ALPACA_DATA_RPM``
    (same default as bars). Uses ``ALPACA_OPTIONS_FEED`` (default ``indicative`` for Basic).
    """
    async def _inner() -> tuple[list[str], list[str]]:
        api_key = os.environ.get("ALPACA_API_KEY", "")
        secret_key = os.environ.get("ALPACA_SECRET_KEY", "")
        if not api_key or not secret_key:
            logger.warning("options_flow | ALPACA keys not set — skipping")
            return [], []

        alpaca_headers = {
            "APCA-API-KEY-ID": api_key,
            "APCA-API-SECRET-KEY": secret_key,
        }

        check_list = [t for t in candidates if t in sp500][:50]
        opt_feed = _alpaca_options_feed()
        gap = 60.0 / _alpaca_data_rpm()
        extreme_put: list[str] = []
        extreme_call: list[str] = []

        async def _fetch_options(
            session: aiohttp.ClientSession, ticker: str
        ) -> tuple[str, float] | None:
            url = f"{_ALPACA_DATA_BASE}/v1beta1/options/snapshots"
            params = {"underlying_symbols": ticker, "feed": opt_feed, "limit": "1000"}
            try:
                async with session.get(
                    url,
                    params=params,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status in (400, 403, 404, 422):
                        return None
                    resp.raise_for_status()
                    data = await resp.json(content_type=None)
            except Exception:
                return None

            snapshots = data.get("snapshots", {})
            put_oi = 0.0
            call_oi = 0.0
            for contract_sym, snap in snapshots.items():
                oi = float(snap.get("openInterest") or snap.get("open_interest") or 0)
                # Determine contract type from symbol (standard OCC format:
                # e.g. AAPL240119C00180000 — 7th char from end of root+date block)
                details = snap.get("details") or snap.get("greeks") or {}
                ct = (
                    details.get("contractType") or
                    details.get("type") or
                    details.get("optionType") or
                    ""
                ).lower()
                if not ct:
                    # Parse from OCC symbol: look for C or P before the strike
                    m = re.search(r"[CP]\d{8}$", contract_sym)
                    if m:
                        ct = "call" if m.group(0)[0] == "C" else "put"
                if ct == "put":
                    put_oi += oi
                elif ct in ("call", "c"):
                    call_oi += oi

            if call_oi == 0:
                return None
            return ticker, put_oi / call_oi

        async with aiohttp.ClientSession(headers=alpaca_headers) as session:
            for tkr in check_list:
                await asyncio.sleep(gap)
                result = await _fetch_options(session, tkr)
                if result is None:
                    continue
                ticker, ratio = result
                if ratio > 2.0:
                    extreme_put.append(ticker)
                elif ratio < 0.3:
                    extreme_call.append(ticker)

        logger.info(
            "options_flow | feed=%s tickers_checked=%d | extreme_put=%d | extreme_call=%d",
            opt_feed,
            len(check_list),
            len(extreme_put),
            len(extreme_call),
        )
        return extreme_put, extreme_call

    try:
        return await asyncio.wait_for(_inner(), timeout=180.0)
    except asyncio.TimeoutError:
        logger.warning("options_flow | timed out at 180s")
        return [], []


# ── Signal source 10: Macro regime filter (FRED API) ─────────────────────────

async def _get_macro_regime(
    session: aiohttp.ClientSession,
) -> dict:
    """
    Fetches 4 FRED series and returns a regime assessment dict.
    Risk-off conditions (any one triggers): VIX > 30, T10Y2Y < -0.50,
    BAMLH0A0HYM2 > 5.0 (500 bps).
    Risk-on: all of VIX < 18, T10Y2Y > 0, BAMLH0A0HYM2 < 3.5.
    Otherwise: neutral.
    Returns neutral defaults if FRED_API_KEY not set or requests fail.
    """
    fred_key = os.environ.get("FRED_API_KEY", "")
    if not fred_key:
        logger.info("macro_regime | FRED_API_KEY not set — returning neutral defaults")
        return _DEFAULT_MACRO.copy()

    _FRED_BASE = "https://api.stlouisfed.org/fred/series/observations"
    series_ids = ["VIXCLS", "T10Y2Y", "BAMLH0A0HYM2", "FEDFUNDS"]

    async def _fetch_series(sid: str) -> float | None:
        params = {
            "series_id": sid,
            "api_key": fred_key,
            "sort_order": "desc",
            "limit": "5",
            "file_type": "json",
        }
        data = await _safe_get(session, _FRED_BASE, f"fred_{sid}", params=params)
        if not data:
            return None
        for obs in data.get("observations", []):
            val_str = obs.get("value", ".")
            if val_str != ".":
                try:
                    return float(val_str)
                except ValueError:
                    continue
        return None

    raw = await asyncio.gather(
        *[_fetch_series(sid) for sid in series_ids],
        return_exceptions=True,
    )

    def _safe_val(v: object) -> float:
        if isinstance(v, (int, float)):
            return float(v)
        return 0.0

    vix = _safe_val(raw[0])
    yc = _safe_val(raw[1])    # T10Y2Y in percentage points
    cs = _safe_val(raw[2])    # BAMLH0A0HYM2 in percent (5.0 = 500 bps)
    ff = _safe_val(raw[3])

    # Regime classification
    risk_off = vix > 30 or yc < -0.50 or cs > 5.0
    risk_on = vix < 18 and yc > 0 and cs < 3.5
    if risk_off:
        regime = "risk_off"
        max_pos = 15
        conv_thresh = 0.75
    elif risk_on:
        regime = "risk_on"
        max_pos = 25
        conv_thresh = 0.6
    else:
        regime = "neutral"
        max_pos = 25
        conv_thresh = 0.6

    logger.info(
        "macro_regime | vix=%.1f | yield_curve=%.0fbps | credit_spread=%.0fbps | regime=%s",
        vix,
        yc * 100,   # convert to bps for display
        cs * 100,
        regime,
    )
    return {
        "vix": vix,
        "yield_curve": yc,
        "credit_spread": cs,
        "fed_funds": ff,
        "regime": regime,
        "max_positions": max_pos,
        "conviction_threshold": conv_thresh,
    }


# ── Signal source 11: 13F institutional conviction changes (EFTS proxy) ──────

async def _get_13f_conviction_changes(
    sp500: set[str],
    session: aiohttp.ClientSession,
) -> tuple[list[str], list[str]]:
    """
    Proxy for institutional conviction changes via EFTS 13F-HR searches.

    Compares the count of distinct 13F-HR filers mentioning each S&P 500
    company in two 90-day windows (current vs. prior quarter).  Uses the
    EDGAR EFTS search-index `display_names` field which contains the filing
    institution's name and CIK.  Because EFTS only indexes the filer, not
    individual holdings, we use SC 13G/13D amendment frequency as the
    measurable proxy for large institutional position changes.

    Two EFTS calls total:
      - SC 13G filings in the last 90 days  (new / increased positions)
      - SC 13G/A amendments in last 90 days (updated / trimmed positions)

    Tickers with ≥2 new 13G filings → new_longs  (positive signal)
    Tickers with ≥2 13G/A amendments and 0 new 13G → exits  (negative)

    Cached per day (institutional data is quarterly in nature).
    """
    async def _inner() -> tuple[list[str], list[str]]:
        global _13F_CACHE, _13F_CACHE_DAY
        if _13F_CACHE is not None and _13F_CACHE_DAY == date.today():
            return _13F_CACHE

        start = (date.today() - timedelta(days=90)).isoformat()

        # Fetch SC 13G (new positions) and SC 13G/A (amendments) concurrently
        new_data, amend_data = await asyncio.gather(
            _safe_get(
                session, _EFTS_BASE, "13g_new",
                params={
                    "forms": "SC 13G",
                    "dateRange": "custom",
                    "startdt": start,
                    "_source": "display_names,file_date",
                    "from": "0",
                    "size": "100",
                },
            ),
            _safe_get(
                session, _EFTS_BASE, "13g_amend",
                params={
                    "forms": "SC 13G/A",
                    "dateRange": "custom",
                    "startdt": start,
                    "_source": "display_names,file_date",
                    "from": "0",
                    "size": "100",
                },
            ),
        )

        new_counts: Counter = Counter()
        amend_counts: Counter = Counter()

        for hit in (new_data or {}).get("hits", {}).get("hits", []):
            for t in _extract_tickers_from_hits([hit], sp500):
                new_counts[t] += 1

        for hit in (amend_data or {}).get("hits", {}).get("hits", []):
            for t in _extract_tickers_from_hits([hit], sp500):
                amend_counts[t] += 1

        new_longs = [t for t, cnt in new_counts.items() if cnt >= 2]
        exits = [
            t for t, cnt in amend_counts.items()
            if cnt >= 2 and new_counts.get(t, 0) == 0
        ]

        logger.info(
            "13f_changes | new_13G_tickers=%d | amend_tickers=%d | new_longs=%d | exits=%d",
            len(new_counts),
            len(amend_counts),
            len(new_longs),
            len(exits),
        )

        _13F_CACHE = (new_longs, exits)
        _13F_CACHE_DAY = date.today()
        return new_longs, exits

    try:
        return await asyncio.wait_for(_inner(), timeout=30.0)
    except asyncio.TimeoutError:
        logger.warning("13f_changes | timed out at 30s")
        return [], []


# ── Signal source 12: Google Trends divergence (pytrends) ────────────────────

async def _get_google_trends_signals(
    sp500: set[str],
    top_candidates: list[str],
) -> tuple[list[str], list[str]]:
    """
    Returns (rising_interest_tickers, falling_interest_tickers).
    Processes top candidates via pytrends in small batches with backoff; this
    source is best-effort because Google may throttle aggressively.
    Runs in executor (blocking library). 180-second total timeout.

    Rising:  last-30d avg > prior-60d avg by >20% → bullish
    Falling: last-30d avg < prior-60d avg by >20% → bearish
    """
    def _fetch_trends_sync(tickers_to_check: list[str]) -> tuple[list[str], list[str]]:
        try:
            from pytrends.request import TrendReq  # lazy import
        except ImportError:
            logger.warning(
                "google_trends | pytrends not installed — run: pip install pytrends==4.9.2"
            )
            return [], []

        import time

        rising: list[str] = []
        falling: list[str] = []

        batch_size = max(1, min(int(os.environ.get("TRENDS_BATCH_SIZE", "3")), 5))
        per_batch_sleep = float(os.environ.get("TRENDS_BATCH_SLEEP", "4.0"))
        cooldown_429 = float(os.environ.get("TRENDS_429_COOLDOWN", "60.0"))
        max_429 = max(1, int(os.environ.get("TRENDS_MAX_429", "2")))

        consecutive_429 = 0
        batches = [
            tickers_to_check[i:i + batch_size]
            for i in range(0, len(tickers_to_check), batch_size)
        ]
        for batch in batches:
            terms = [_TRENDS_TERMS.get(t, t) for t in batch]
            try:
                pt = TrendReq(
                    hl="en-US",
                    tz=360,
                    timeout=(10, 30),
                    retries=2,
                    backoff_factor=0.5,
                )
                pt.build_payload(terms, cat=0, timeframe="today 3-m", geo="US", gprop="")
                df = pt.interest_over_time()
                consecutive_429 = 0
                time.sleep(per_batch_sleep + random.uniform(0.2, 0.8))

                if df.empty:
                    continue

                for ticker, term in zip(batch, terms):
                    if term not in df.columns:
                        continue
                    series = df[term].dropna().values
                    if len(series) < 30:
                        continue
                    # 90 observations ≈ 90 days at weekly resolution
                    # Use last 30 days (≈ last 4-5 weekly obs) vs prior 60
                    n = len(series)
                    last_30 = series[max(0, n - 5):]
                    prior_60 = series[max(0, n - 13): max(0, n - 5)]
                    if len(last_30) == 0 or len(prior_60) == 0:
                        continue
                    avg_recent = sum(last_30) / len(last_30)
                    avg_prior = sum(prior_60) / len(prior_60)
                    if avg_prior == 0:
                        continue
                    change = (avg_recent - avg_prior) / avg_prior
                    if change > 0.20:
                        rising.append(ticker)
                    elif change < -0.20:
                        falling.append(ticker)
            except Exception as exc:
                logger.warning("google_trends | batch failed: %s", exc)
                if "429" in str(exc):
                    consecutive_429 += 1
                    delay = cooldown_429 * consecutive_429
                    logger.warning(
                        "google_trends | received 429, cooling down %.1fs (consecutive=%d)",
                        delay,
                        consecutive_429,
                    )
                    time.sleep(delay)
                    if consecutive_429 >= max_429:
                        logger.warning(
                            "google_trends | stopping after repeated 429s; keeping best-effort results"
                        )
                        break
                    continue
                time.sleep(2.0)
                continue

        return rising, falling

    check_list = [t for t in top_candidates if t in sp500][:20]
    if not check_list:
        return [], []

    loop = asyncio.get_event_loop()
    try:
        result = await asyncio.wait_for(
            loop.run_in_executor(None, _fetch_trends_sync, check_list),
            timeout=180.0,
        )
        rising, falling = result
        logger.info(
            "google_trends | tickers_checked=%d | rising=%d | falling=%d",
            len(check_list),
            len(rising),
            len(falling),
        )
        return rising, falling
    except asyncio.TimeoutError:
        logger.warning("google_trends | timed out at 180s")
        return [], []
    except Exception as exc:
        logger.error("google_trends | failed: %s", exc)
        return [], []


# ── Fallback: recent filers ───────────────────────────────────────────────────

async def _get_recent_filers(
    sp500: set[str],
    days: int = 14,
) -> list[str]:
    """
    Fallback: per-ticker EDGAR submissions check for recent 10-K/10-Q/8-K.
    Only runs when primary signal sources yield fewer than 5 candidates.
    Capped at 50 tickers (alphabetically from S&P 500 ∩ CIK map).
    Wrapped with a 30-second timeout.
    """
    async def _inner() -> list[str]:
        cik_map = _load_cik_map()
        tickers = sorted(sp500 & set(cik_map.keys()))[:50]
        cutoff = date.today() - timedelta(days=days)
        _TARGET_FORMS = {"10-K", "10-Q", "8-K"}

        flagged: list[str] = []
        batches = [tickers[i:i + 10] for i in range(0, len(tickers), 10)]

        async with aiohttp.ClientSession(headers=_EDGAR_HEADERS) as session:
            for batch in batches:
                tasks = [
                    _safe_get(
                        session,
                        f"https://data.sec.gov/submissions/CIK{cik_map[t]}.json",
                        f"recent_filing_{t}",
                    )
                    for t in batch
                ]
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for ticker, result in zip(batch, results):
                    if isinstance(result, Exception) or not result:
                        continue
                    filings = result.get("filings", {}).get("recent", {})
                    for form, date_str in zip(
                        filings.get("form", []), filings.get("filingDate", [])
                    ):
                        if form in _TARGET_FORMS:
                            try:
                                if date.fromisoformat(date_str) >= cutoff:
                                    flagged.append(ticker)
                                    break
                            except ValueError:
                                continue
                await asyncio.sleep(0.5)

        logger.info("recent_filers | fallback produced %d tickers", len(flagged))
        return flagged

    try:
        return await asyncio.wait_for(_inner(), timeout=30.0)
    except asyncio.TimeoutError:
        logger.warning("_get_recent_filers timed out at 30s")
        return []


# ── Main screener ─────────────────────────────────────────────────────────────

async def screen_sp500() -> list[str]:
    """
    Screen the S&P 500 universe using 12 signal sources across 4 sequential phases.

    Phase 1 — EDGAR + FRED (concurrent, ~10-30 s):
      insider_buys, institutional_accumulation, ftd, event_filings,
      earnings_surprise, insider_sells, macro_regime, 13f_conviction_changes

    Phase 2 — Alpaca price signals (serial IEX bars, often several minutes on full S&P 500):
      momentum, volume_anomaly (per-ticker bars)

    Phase 3 — Alpaca options flow on top 50 (serial, indicative feed on Basic):
      extreme_put_oi (contrarian long), extreme_call_oi (contrarian short)

    Phase 4 — Google Trends on top 20 (~30-60 s):
      google_rising (bullish), google_falling (bearish)

    Net score = positive signal count − negative signal count.
    Macro regime gate: risk_off requires net ≥ 2, others net ≥ 1.
    """
    loop = asyncio.get_event_loop()
    t0 = time.monotonic()

    # ── Load S&P 500 universe ──────────────────────────────────────────────────
    try:
        tickers = await loop.run_in_executor(None, _get_sp500_tickers)
        sp500 = {t for t in tickers if "-" not in t}
    except Exception as exc:
        logger.error("Failed to load S&P 500: %s", exc)
        return ["AAPL", "MSFT", "GOOGL", "AMZN", "META"]

    # ── Per-source timeout wrapper ────────────────────────────────────────────
    async def _guarded(coro, name: str, default=None, timeout: float = 60.0):
        _default = [] if default is None else default
        try:
            return await asyncio.wait_for(coro, timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning("Signal source %s timed out at %.0fs", name, timeout)
            return _default
        except Exception as exc:
            logger.error("Signal source %s raised: %s", name, exc)
            return _default

    # ── Phase 1: EDGAR + FRED signals ────────────────────────────────────────
    phase1_t0 = time.monotonic()
    p1: list = [[], [], [], [], [], [], _DEFAULT_MACRO.copy(), ([], [])]
    try:
        async with aiohttp.ClientSession(headers=_EDGAR_HEADERS) as session:
            p1 = list(
                await asyncio.wait_for(
                    asyncio.gather(
                        _guarded(
                            _get_insider_cluster_buys(sp500, session, days=14),
                            "insider_buys",
                        ),
                        _guarded(
                            _get_institutional_accumulation(sp500, session, days=30),
                            "institutional_accumulation",
                        ),
                        _guarded(_get_ftd_signals(sp500, session), "ftd"),
                        _guarded(
                            _get_event_filings(sp500, session, days=30),
                            "event_filings",
                        ),
                        _guarded(
                            _get_earnings_surprises(sp500, session, days=30),
                            "earnings_surprise",
                            timeout=100.0,
                        ),
                        _guarded(
                            _get_insider_cluster_sells(sp500, session, days=14),
                            "insider_sells",
                        ),
                        _guarded(
                            _get_macro_regime(session),
                            "macro",
                            default=_DEFAULT_MACRO.copy(),
                        ),
                        _guarded(
                            _get_13f_conviction_changes(sp500, session),
                            "13f",
                            default=([], []),
                            timeout=90.0,
                        ),
                    ),
                    timeout=180.0,
                )
            )
    except asyncio.TimeoutError:
        logger.warning("Phase 1 timed out at 180s — continuing with partial results")
    logger.info("Screener timing | phase1=%.1fs", time.monotonic() - phase1_t0)

    (
        ib_tickers,     # insider_buys
        ia_tickers,     # institutional_accumulation
        ftd_tickers,    # ftd
        ef_tickers,     # event_filings
        es_tickers,     # earnings_surprise
        is_tickers,     # insider_sells (negative)
        macro_result,   # dict
        p13f_result,    # (new_longs, exits)
    ) = p1

    macro: dict = macro_result if isinstance(macro_result, dict) else _DEFAULT_MACRO.copy()
    p13f_new, p13f_exits = p13f_result if isinstance(p13f_result, tuple) else ([], [])
    regime = macro.get("regime", "neutral")

    logger.info(
        "Screener | universe=%d tickers | running 15 signal sources | macro_regime=%s",
        len(sp500),
        regime,
    )

    # ── Phase 2: Alpaca price signals ─────────────────────────────────────────
    phase2_t0 = time.monotonic()
    price_result = await _guarded(
        _get_price_signals(sp500),
        "price_signals",
        default=([], []),
        timeout=900.0,
    )
    logger.info("Screener timing | phase2=%.1fs", time.monotonic() - phase2_t0)
    momentum_tickers, volume_tickers = (
        price_result if isinstance(price_result, tuple) else ([], [])
    )

    # ── Preliminary scoring to select top candidates for options + trends ──────
    prelim_pos: dict[str, list[str]] = {
        "insider_buys": ib_tickers,
        "institutional_accumulation": ia_tickers,
        "ftd": ftd_tickers,
        "event_filings": ef_tickers,
        "earnings_surprise": es_tickers,
        "momentum": momentum_tickers,
        "volume_anomaly": volume_tickers,
        "13f_new_holders": p13f_new,
    }
    prelim_neg: dict[str, list[str]] = {
        "insider_sells": is_tickers,
        "13f_exits": p13f_exits,
    }

    prelim_scores: Counter = Counter()
    for source, tkrs in prelim_pos.items():
        for t in tkrs:
            if t in sp500:
                prelim_scores[t] += 1
    for source, tkrs in prelim_neg.items():
        for t in tkrs:
            if t in sp500:
                prelim_scores[t] -= 1

    # Top 50 with positive preliminary score, prioritised for options checking
    top_50 = [t for t, s in prelim_scores.most_common(60) if s > 0][:50]

    # ── Phase 3: Options flow ─────────────────────────────────────────────────
    phase3_t0 = time.monotonic()
    options_result = await _guarded(
        _get_options_flow_signals(sp500, top_50),
        "options_flow",
        default=([], []),
    )
    logger.info("Screener timing | phase3=%.1fs", time.monotonic() - phase3_t0)
    put_tickers, call_tickers = (
        options_result if isinstance(options_result, tuple) else ([], [])
    )

    # Refresh scores with options signals and get top 20 for Trends
    for t in put_tickers:
        if t in sp500:
            prelim_scores[t] += 1
    for t in call_tickers:
        if t in sp500:
            prelim_scores[t] -= 1

    top_20 = [t for t, s in prelim_scores.most_common(20)]

    # ── Phase 4: Google Trends ────────────────────────────────────────────────
    phase4_t0 = time.monotonic()
    trends_result = await _guarded(
        _get_google_trends_signals(sp500, top_20),
        "google_trends",
        default=([], []),
    )
    logger.info("Screener timing | phase4=%.1fs", time.monotonic() - phase4_t0)
    rising_tickers, falling_tickers = (
        trends_result if isinstance(trends_result, tuple) else ([], [])
    )

    # ── Final net scoring ─────────────────────────────────────────────────────
    all_positive: dict[str, list[str]] = {
        **prelim_pos,
        "extreme_put_oi": put_tickers,
        "google_rising": rising_tickers,
    }
    all_negative: dict[str, list[str]] = {
        **prelim_neg,
        "extreme_call_oi": call_tickers,
        "google_falling": falling_tickers,
    }

    net_scores: Counter = Counter()
    for source, tkrs in all_positive.items():
        for t in tkrs:
            if t in sp500:
                net_scores[t] += 1
    for source, tkrs in all_negative.items():
        for t in tkrs:
            if t in sp500:
                net_scores[t] -= 1

    # Log per-source candidate counts
    all_sources = list(all_positive.items()) + list(all_negative.items())
    for name, tkrs in all_sources:
        valid = [t for t in tkrs if t in sp500]
        logger.info("Signal source %s | %d candidates", name, len(valid))

    # ── Macro regime gate ─────────────────────────────────────────────────────
    min_net_score = 2 if regime == "risk_off" else 1
    max_positions = macro.get("max_positions", 25)

    filtered = sorted(
        [(t, s) for t, s in net_scores.items() if s >= min_net_score],
        key=lambda x: x[1],
        reverse=True,
    )

    candidates = [t for t, _ in filtered[:max_positions]]

    unique_candidates = len(net_scores)
    multi_signal = sum(1 for t in net_scores if net_scores[t] > 1)
    logger.info(
        "Screener | %d unique candidates | multi-signal: %d | top signals: %s",
        unique_candidates,
        multi_signal,
        dict(Counter({t: s for t, s in net_scores.items()}).most_common(5)),
    )

    # ── Fallback if primary sources are thin ──────────────────────────────────
    if len(candidates) < 5:
        logger.warning(
            "Only %d candidates after scoring — supplementing with recent filers",
            len(candidates),
        )
        recent = await _get_recent_filers(sp500, days=14)
        existing = set(candidates)
        for t in recent:
            if t not in existing:
                candidates.append(t)
        candidates = candidates[:max_positions]

    if not candidates:
        logger.warning("Screener produced no candidates — using fallback universe")
        return ["AAPL", "MSFT", "GOOGL", "AMZN", "META"]

    min_score = net_scores.get(candidates[-1], 0)
    logger.info(
        "Screener | final candidates=%d | min_net_score=%d | top=%s",
        len(candidates),
        min_score,
        candidates[0],
    )
    logger.info("Screener timing | total=%.1fs", time.monotonic() - t0)
    return candidates
