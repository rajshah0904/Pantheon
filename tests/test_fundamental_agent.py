import pytest
from agents.fundamental import FundamentalAgent
from models.signals import FundamentalSignal


@pytest.mark.asyncio
async def test_fundamental_agent_returns_valid_signal():
    agent = FundamentalAgent()
    mock_mda = """
    Revenue increased 15% year over year to $89.5 billion.
    Gross margin expanded to 45.2% from 43.1% last year.
    Services segment grew 23% representing our highest margin business.
    Management raised full year guidance by 5%.
    Operating cash flow increased to $28.3 billion, up 18% year over year.
    """
    signal = await agent.analyze("AAPL", mock_mda)

    assert isinstance(signal, FundamentalSignal)
    assert signal.ticker == "AAPL"
    assert signal.direction in ["long", "short", "neutral"]
    assert 0 <= signal.conviction <= 1
    assert len(signal.thesis) > 0
    assert isinstance(signal.key_metrics, dict)
    assert isinstance(signal.red_flags, list)


@pytest.mark.asyncio
async def test_fundamental_agent_handles_empty_filing():
    agent = FundamentalAgent()
    signal = await agent.analyze("AAPL", "")

    assert isinstance(signal, FundamentalSignal)
    assert signal.ticker == "AAPL"
    assert signal.direction == "neutral"
    assert signal.conviction < 0.3


@pytest.mark.asyncio
async def test_fundamental_agent_handles_bearish_filing():
    agent = FundamentalAgent()
    mock_mda = """
    Revenue declined 12% year over year to $45.2 billion, missing analyst estimates.
    Gross margin compressed to 28.4% from 34.1% due to elevated input costs.
    Management lowered full year guidance by 15%.
    Inventory increased 45% as demand softened across all segments.
    We face significant liquidity risk and may need additional financing.
    """
    signal = await agent.analyze("XYZ", mock_mda)

    assert isinstance(signal, FundamentalSignal)
    assert signal.ticker == "XYZ"
    assert signal.direction in ["short", "neutral"]  # Bearish data should push toward short
    assert 0 <= signal.conviction <= 1
