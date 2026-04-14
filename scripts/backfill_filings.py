"""
Backfill historical SEC filings into ClickHouse for a list of tickers.

Usage:
    python scripts/backfill_filings.py --tickers AAPL MSFT GOOGL --years 3

TODO: Implement in Phase 2 after ClickHouse integration is complete.
"""
import argparse
import asyncio
import logging
import sys

logger = logging.getLogger("backfill_filings")


async def backfill(tickers: list[str], years: int):
    """
    For each ticker, pull up to `years` years of 10-K and 10-Q filings
    from EDGAR and store them in ClickHouse.

    TODO: Implement in Phase 2
    """
    raise NotImplementedError("Filing backfill requires ClickHouse integration (Phase 2)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backfill SEC filings into ClickHouse")
    parser.add_argument("--tickers", nargs="+", required=True, help="Ticker symbols to backfill")
    parser.add_argument("--years", type=int, default=3, help="Years of history to pull")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(name)s | %(levelname)s | %(message)s")
    asyncio.run(backfill(args.tickers, args.years))
