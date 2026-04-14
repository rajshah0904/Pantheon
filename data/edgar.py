import asyncio
import logging
import re

import aiohttp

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


def get_cik_for_ticker(ticker: str) -> str:
    """
    Look up the SEC CIK number for a given ticker symbol using EDGAR's
    company_tickers.json endpoint.

    Args:
        ticker: Stock ticker symbol (e.g. "AAPL")

    Returns:
        Zero-padded 10-digit CIK string (e.g. "0000320193")

    Raises:
        ValueError: If the ticker is not found in EDGAR's registry
        RuntimeError: If the EDGAR API call fails
    """
    import requests

    try:
        resp = requests.get(
            _TICKER_CIK_URL,
            headers={"User-Agent": "Pantheon Trading System pantheon@example.com"},
            timeout=10,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to fetch EDGAR ticker-CIK mapping: {exc}") from exc

    data = resp.json()
    ticker_upper = ticker.upper()
    for entry in data.values():
        if entry.get("ticker", "").upper() == ticker_upper:
            cik = str(entry["cik_str"]).zfill(10)
            logger.info("CIK for %s: %s", ticker, cik)
            return cik

    raise ValueError(f"Ticker '{ticker}' not found in SEC EDGAR registry")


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

    Searches for the ITEM 7 header and extracts text until ITEM 7A or ITEM 8,
    whichever comes first. Handles common formatting variations.

    Args:
        raw_filing: Full plain-text content of the 10-K filing

    Returns:
        Extracted MD&A section text, or the full filing if the section
        cannot be located
    """
    if not raw_filing:
        return ""

    # Patterns for ITEM 7 start (MD&A) — handle various formatting styles
    item7_patterns = [
        r"ITEM\s+7[\.\s]+MANAGEMENT[''']?S?\s+DISCUSSION",
        r"Item\s+7[\.\s]+Management[''']?s?\s+Discussion",
        r"ITEM\s+7\b",
    ]

    # Patterns for ITEM 7A or ITEM 8 end boundary
    end_patterns = [
        r"ITEM\s+7A\b",
        r"Item\s+7A\b",
        r"ITEM\s+8[\.\s]",
        r"Item\s+8[\.\s]",
    ]

    start_match = None
    for pattern in item7_patterns:
        start_match = re.search(pattern, raw_filing, re.IGNORECASE)
        if start_match:
            break

    if not start_match:
        logger.warning("Could not locate ITEM 7 (MD&A) section — returning full text")
        return raw_filing[:50_000]  # Return first 50k chars as fallback

    start_pos = start_match.start()
    search_region = raw_filing[start_pos:]

    end_pos = len(search_region)
    for pattern in end_patterns:
        end_match = re.search(pattern, search_region[100:], re.IGNORECASE)  # Skip the ITEM 7 header itself
        if end_match:
            candidate_end = end_match.start() + 100
            if candidate_end < end_pos:
                end_pos = candidate_end

    mda = search_region[:end_pos].strip()
    logger.info("MD&A section extracted | length=%d chars", len(mda))
    return mda


def _strip_html(text: str) -> str:
    """Remove HTML tags and normalize whitespace."""
    # Remove HTML tags
    text = re.sub(r"<[^>]+>", " ", text)
    # Decode common HTML entities
    text = (
        text.replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&nbsp;", " ")
        .replace("&#160;", " ")
        .replace("&quot;", '"')
    )
    # Collapse excessive whitespace
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r" {2,}", " ", text)
    return text.strip()
