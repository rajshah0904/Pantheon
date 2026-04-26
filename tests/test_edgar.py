import pytest
from data.edgar import get_latest_10k, parse_mda_section, get_cik_for_ticker


@pytest.mark.asyncio
async def test_get_cik_for_ticker():
    cik = get_cik_for_ticker("AAPL")
    assert cik is not None
    assert len(cik) > 0
    # AAPL's CIK should be 0000320193
    assert cik == "0000320193"


@pytest.mark.asyncio
async def test_get_latest_10k():
    filing = await get_latest_10k("AAPL")
    assert filing["ticker"] == "AAPL"
    assert filing["raw_text"] is not None
    assert len(filing["raw_text"]) > 1000
    assert "filing_date" in filing
    assert "accession_number" in filing
    assert "mda_section" in filing


def test_parse_mda_section_extracts_content():
    # parse_mda_section only accepts an Item 7 block when "Item 7." and "Management"
    # appear on the same line, and the span to Item 8 is at least 5_000 chars (skips TOC).
    filler = "Discussion of results and outlook. " * 200  # >5k chars
    mock_text = (
        "Some boilerplate text before the section.\n"
        "ITEM 7. MANAGEMENT'S DISCUSSION AND ANALYSIS OF FINANCIAL CONDITION\n"
        f"{filler}"
        "Revenue grew 15% year over year to $89.5 billion.\n"
        "Gross margin expanded to 45.2%.\n"
        "ITEM 8. FINANCIAL STATEMENTS\n"
        "Balance sheet data here."
    )
    mda = parse_mda_section(mock_text)
    assert "revenue grew 15%" in mda.lower()
    assert "ITEM 8" not in mda


def test_parse_mda_section_handles_missing_section():
    mock_text = "Annual report with no standard section headers."
    mda = parse_mda_section(mock_text)
    # Should return fallback content, not raise
    assert len(mda) > 0


def test_parse_mda_section_empty_input():
    mda = parse_mda_section("")
    assert mda == ""
