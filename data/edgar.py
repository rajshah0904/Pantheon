from __future__ import annotations

import asyncio
import logging
import re

import warnings

import aiohttp
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

logger = logging.getLogger(__name__)

# EDGAR requires a descriptive User-Agent with a contact email
_HEADERS = {
    "User-Agent": "Pantheon Trading System pantheon@example.com",
    "Accept-Encoding": "gzip, deflate",
    "Host": "data.sec.gov",
}

_COMPANY_FACTS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_FILING_BASE_URL = "https://www.sec.gov/Archives/edgar/full-index/"
_TICKER_CIK_URL = "https://www.sec.gov/files/company_tickers.json"

# Module-level cache: populated once on first call, reused for all subsequent lookups
_CIK_MAP: dict | None = None


def _load_cik_map() -> dict:
    """
    Download and cache the full EDGAR ticker→CIK mapping.

    Makes exactly one network request per process lifetime; every subsequent
    call returns the in-memory dict instantly.

    Returns:
        dict mapping uppercase ticker symbol → zero-padded 10-digit CIK string
    """
    import requests

    global _CIK_MAP
    if _CIK_MAP is not None:
        return _CIK_MAP

    try:
        resp = requests.get(
            _TICKER_CIK_URL,
            headers={"User-Agent": "Pantheon Trading System pantheon@example.com"},
            timeout=15,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to fetch EDGAR ticker-CIK mapping: {exc}") from exc

    data = resp.json()
    _CIK_MAP = {
        v["ticker"].upper(): str(v["cik_str"]).zfill(10)
        for v in data.values()
    }
    logger.info("EDGAR CIK map loaded: %d tickers", len(_CIK_MAP))
    return _CIK_MAP


def get_cik_for_ticker(ticker: str) -> str:
    """
    Look up the SEC CIK number for a given ticker symbol.

    Uses a module-level cache of company_tickers.json so the JSON is fetched
    only once per process, regardless of how many tickers are looked up.

    Args:
        ticker: Stock ticker symbol (e.g. "AAPL")

    Returns:
        Zero-padded 10-digit CIK string (e.g. "0000320193")

    Raises:
        ValueError: If the ticker is not found in EDGAR's registry
        RuntimeError: If the EDGAR API call fails
    """
    cik_map = _load_cik_map()
    ticker_upper = ticker.upper()
    if ticker_upper not in cik_map:
        raise ValueError(f"Ticker '{ticker}' not found in SEC EDGAR registry")
    cik = cik_map[ticker_upper]
    logger.info("CIK for %s: %s", ticker, cik)
    return cik


async def get_latest_10k(ticker: str) -> dict:
    """
    Pull the most recent 10-K filing for a ticker from SEC EDGAR.

    Uses the EDGAR submissions API to find the latest 10-K accession number,
    then downloads the primary document text.

    Args:
        ticker: Stock ticker symbol (e.g. "AAPL")

    Returns:
        dict with keys: ticker, filing_date, accession_number, raw_text, mda_section

    Raises:
        ValueError: If no 10-K found for this ticker
        RuntimeError: If EDGAR API requests fail
    """
    loop = asyncio.get_event_loop()
    cik = await loop.run_in_executor(None, get_cik_for_ticker, ticker)

    submissions_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    headers = {"User-Agent": "Pantheon Trading System pantheon@example.com"}

    async with aiohttp.ClientSession(headers=headers) as session:
        # Step 1: Fetch company submissions metadata
        try:
            async with session.get(submissions_url, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                resp.raise_for_status()
                submissions = await resp.json(content_type=None)
        except aiohttp.ClientError as exc:
            raise RuntimeError(f"EDGAR submissions fetch failed for {ticker}: {exc}") from exc

        # Step 2: Find the latest 10-K in the filings index
        filings = submissions.get("filings", {}).get("recent", {})
        forms = filings.get("form", [])
        accession_numbers = filings.get("accessionNumber", [])
        filing_dates = filings.get("filingDate", [])
        primary_documents = filings.get("primaryDocument", [])

        latest_10k_idx = None
        for i, form in enumerate(forms):
            if form == "10-K":
                latest_10k_idx = i
                break

        if latest_10k_idx is None:
            raise ValueError(f"No 10-K filing found for ticker '{ticker}' (CIK {cik})")

        accession = accession_numbers[latest_10k_idx]
        filing_date = filing_dates[latest_10k_idx]
        primary_doc = primary_documents[latest_10k_idx]
        accession_clean = accession.replace("-", "")

        logger.info(
            "Found 10-K for %s | date=%s | accession=%s | doc=%s",
            ticker,
            filing_date,
            accession,
            primary_doc,
        )

        # Step 3: Download the primary filing document
        # EDGAR archive URL: https://www.sec.gov/Archives/edgar/data/{CIK}/{accession_no_dashes}/{doc}
        doc_url = (
            f"https://www.sec.gov/Archives/edgar/"
            f"data/{int(cik)}/{accession_clean}/{primary_doc}"
        )

        try:
            async with session.get(doc_url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                resp.raise_for_status()
                raw_text = await resp.text(encoding="utf-8", errors="replace")
        except aiohttp.ClientError as exc:
            raise RuntimeError(
                f"Failed to download 10-K document for {ticker} from {doc_url}: {exc}"
            ) from exc

        # Strip HTML tags for plain text processing
        raw_text = _strip_html(raw_text)
        mda_section = parse_mda_section(raw_text)

        logger.info(
            "10-K downloaded for %s | raw_length=%d | mda_length=%d chars",
            ticker,
            len(raw_text),
            len(mda_section),
        )

        return {
            "ticker": ticker,
            "filing_date": filing_date,
            "accession_number": accession,
            "raw_text": raw_text,
            "mda_section": mda_section,
        }


async def get_latest_earnings_transcript(ticker: str) -> str:
    """
    Attempt to retrieve an earnings call transcript for the given ticker
    from SEC 8-K filings (Exhibit 99.1 — prepared remarks).

    Note: Full transcripts are not filed with the SEC. This function pulls
    8-K press releases which often contain prepared earnings remarks.
    Full transcript integration with a paid provider is planned for Phase 3.

    Args:
        ticker: Stock ticker symbol

    Returns:
        Transcript or press release text

    TODO: Integrate a transcript provider (e.g. Seeking Alpha, Motley Fool)
          or scrape 8-K exhibits in Phase 3
    """
    raise NotImplementedError(
        "Full transcript ingestion not yet implemented. "
        "Integrate a transcript source in Phase 3."
    )


def parse_mda_section(raw_filing: str) -> str:
    """
    Extract the Management Discussion and Analysis section from a 10-K filing.

    Finds all occurrences of ITEM 7 headers and selects the one followed by
    the most substantial content before ITEM 7A or ITEM 8 begins. This skips
    table-of-contents entries (which match Item 7 but have almost no text before
    the next item marker) and returns the actual MD&A body.

    Args:
        raw_filing: Full plain-text content of the 10-K filing (HTML already stripped)

    Returns:
        Extracted MD&A section text, or the full filing if the section
        cannot be located
    """
    if not raw_filing:
        return ""

    # Section-header start: "Item 7." followed on the SAME LINE by "Management".
    # With _strip_html's separator="\n", the real section header lands on one line
    # ("Item 7. Management's Discussion…") while the TOC entry has "Item 7." on its
    # own line (next line is the title text), so the TOC never matches this pattern.
    _item7_start = re.compile(
        r"^Item\s+7[. ]+Management",
        re.IGNORECASE | re.MULTILINE,
    )

    # End-boundary patterns anchored to line start so inline cross-references
    # like "Item 8 of this Form 10-K" (mid-sentence) are never matched.
    _item_end = re.compile(
        r"^Item\s+7A\b|^Item\s+8[. ]",
        re.IGNORECASE | re.MULTILINE,
    )

    _MIN_MDA_CHARS = 5_000

    best_mda = ""
    for start_match in _item7_start.finditer(raw_filing):
        start_pos = start_match.start()
        search_region = raw_filing[start_pos:]

        end_pos = len(search_region)
        for end_match in _item_end.finditer(search_region[1:]):
            candidate = end_match.start() + 1
            if candidate >= _MIN_MDA_CHARS:
                end_pos = candidate
                break

        mda = search_region[:end_pos].strip()
        if len(mda) >= _MIN_MDA_CHARS:
            best_mda = mda
            break  # Use the first qualifying occurrence

    if not best_mda:
        logger.warning("Could not locate ITEM 7 (MD&A) section — returning full text")
        return raw_filing[:50_000]

    logger.info("MD&A section extracted | length=%d chars", len(best_mda))
    return best_mda


def _strip_html(text: str) -> str:
    """Remove HTML tags and normalize whitespace using BeautifulSoup + lxml.

    Uses newline as the tag separator so that block-level elements (paragraphs,
    headings, table cells) end up on separate lines.  This preserves enough
    structure for section-header detection in parse_mda_section.
    """
    soup = BeautifulSoup(text, "lxml")
    plain = soup.get_text(separator="\n")
    plain = plain.replace("\xa0", " ")   # normalize non-breaking spaces
    plain = re.sub(r"\n{3,}", "\n\n", plain)
    plain = re.sub(r"[ \t]{2,}", " ", plain)
    return plain.strip()
