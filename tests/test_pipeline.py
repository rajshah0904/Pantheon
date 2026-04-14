import pytest
from main import run_pipeline


@pytest.mark.asyncio
async def test_full_pipeline_runs():
    trade_log = await run_pipeline("AAPL")

    assert trade_log is not None
    assert trade_log.decision.ticker == "AAPL"
    # Either executed or skipped with a reason — both are valid outcomes
    assert trade_log.executed or trade_log.skip_reason is not None


@pytest.mark.asyncio
async def test_pipeline_returns_valid_decision():
    trade_log = await run_pipeline("MSFT")

    assert trade_log.decision.direction in ["long", "short", "neutral"]
    assert 0 <= trade_log.decision.conviction <= 1
    assert trade_log.decision.entry_price > 0
    assert trade_log.decision.target_price > 0
    assert trade_log.decision.stop_loss > 0
    assert len(trade_log.decision.thesis) > 0
