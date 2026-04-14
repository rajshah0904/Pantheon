import logging

logger = logging.getLogger(__name__)


async def screen_sp500() -> list[str]:
    """
    Screens S&P 500 universe for candidates worth deep research.

    Filters for:
    - Price movement > 5% in last week
    - Recent 10-K, 10-Q, or 8-K filing within the last 14 days
    - Upcoming earnings within 30 days
    - Unusual options activity (volume/OI ratio > 2x 30-day avg)

    Returns list of 20-30 ticker candidates ranked by signal strength.

    Data sources:
    - Alpaca for price data
    - SEC EDGAR for recent filing activity
    - CBOE for options data (Phase 2)

    TODO: Implement in Phase 2
    """
    logger.info("Screener returning hardcoded test universe (Phase 2 pending)")
    # Hardcoded liquid names for testing Phase 1 pipeline
    return ["AAPL", "MSFT", "GOOGL", "AMZN", "META"]
