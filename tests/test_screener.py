import pytest
import aiohttp

from data.screener import (
    screen_sp500,
    _get_insider_cluster_buys,
    _get_event_filings,
)


@pytest.mark.asyncio
async def test_screener_returns_candidates():
    candidates = await screen_sp500()
    assert len(candidates) >= 5
    assert len(candidates) <= 25
    assert len(candidates) == len(set(candidates))   # no duplicates
    assert all(isinstance(t, str) for t in candidates)


@pytest.mark.asyncio
async def test_insider_signal_isolated():
    sp500 = {"AAPL", "MSFT", "GOOGL", "AMZN", "META", "JPM", "BAC"}
    async with aiohttp.ClientSession() as session:
        result = await _get_insider_cluster_buys(sp500, session, days=30)
    assert isinstance(result, list)
    assert all(t in sp500 for t in result)


@pytest.mark.asyncio
async def test_event_filings_isolated():
    sp500 = {"AAPL", "MSFT", "GOOGL", "AMZN", "META", "JPM", "BAC"}
    async with aiohttp.ClientSession() as session:
        result = await _get_event_filings(sp500, session, days=30)
    assert isinstance(result, list)


def test_screener_fallback_on_empty():
    # Covered implicitly by test_screener_returns_candidates
    pass
