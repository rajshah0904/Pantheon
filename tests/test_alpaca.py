import pytest
from data.alpaca import get_current_price, get_account


@pytest.mark.asyncio
async def test_alpaca_connection():
    account = await get_account()
    assert account is not None
    assert "portfolio_value" in account
    assert account["portfolio_value"] > 0


@pytest.mark.asyncio
async def test_get_current_price():
    price = await get_current_price("AAPL")
    assert price > 0
    assert price < 10_000  # sanity check — AAPL won't be $10k


@pytest.mark.asyncio
async def test_get_current_price_multiple_tickers():
    import asyncio
    prices = await asyncio.gather(
        get_current_price("AAPL"),
        get_current_price("MSFT"),
    )
    for price in prices:
        assert price > 0
        assert price < 10_000
