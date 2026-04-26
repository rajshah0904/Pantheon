import os

import pytest

from models.factor_model import estimate_factor_loadings


pytestmark = pytest.mark.skipif(
    not os.getenv("ALPACA_API_KEY") or not os.getenv("ALPACA_SECRET_KEY"),
    reason="ALPACA_API_KEY and ALPACA_SECRET_KEY required for Alpaca bar data",
)


@pytest.mark.asyncio
async def test_factor_loadings_aapl():
    result = await estimate_factor_loadings(["AAPL"])
    assert "AAPL" in result.loadings
    loadings = result.loadings["AAPL"]
    assert 0 < loadings.beta_market < 3    # AAPL beta should be ~1.2
    assert 0 <= loadings.r_squared <= 1


@pytest.mark.asyncio
async def test_factor_model_handles_bad_ticker():
    result = await estimate_factor_loadings(["AAPL", "INVALIDTICKER999"])
    assert "AAPL" in result.loadings
    assert "INVALIDTICKER999" not in result.loadings  # skipped gracefully
