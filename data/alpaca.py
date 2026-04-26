import logging
import os

import alpaca_trade_api as tradeapi
from alpaca_trade_api.rest import TimeFrame, TimeFrameUnit

from models.signals import TradeDecision

logger = logging.getLogger(__name__)


def get_client() -> tradeapi.REST:
    """
    Initialize and return an Alpaca REST client using credentials from environment.

    Reads ALPACA_API_KEY, ALPACA_SECRET_KEY, and ALPACA_BASE_URL from environment.
    Defaults to paper trading endpoint if ALPACA_BASE_URL is not set.

    Returns:
        Configured alpaca_trade_api.REST client

    Raises:
        EnvironmentError: If required API keys are not set
    """
    api_key = os.getenv("ALPACA_API_KEY")
    secret_key = os.getenv("ALPACA_SECRET_KEY")
    base_url = os.getenv("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")

    if not api_key or not secret_key:
        raise EnvironmentError(
            "ALPACA_API_KEY and ALPACA_SECRET_KEY must be set in environment"
        )

    logger.debug("Initializing Alpaca client | base_url=%s", base_url)
    return tradeapi.REST(api_key, secret_key, base_url, api_version="v2")


async def get_current_price(ticker: str) -> float:
    """
    Fetch the latest trade price for a ticker from Alpaca.

    Args:
        ticker: Stock ticker symbol (e.g. "AAPL")

    Returns:
        Current market price as a float

    Raises:
        RuntimeError: If the price cannot be retrieved from Alpaca
    """
    import asyncio

    loop = asyncio.get_event_loop()

    def _fetch():
        client = get_client()
        try:
            trade = client.get_latest_trade(ticker)
            return float(trade.price)
        except Exception as exc:
            raise RuntimeError(f"Failed to get price for {ticker}: {exc}") from exc

    price = await loop.run_in_executor(None, _fetch)
    logger.debug("Current price for %s: $%.2f", ticker, price)
    return price


async def get_account() -> dict:
    """
    Retrieve account information from Alpaca including cash and portfolio value.

    Returns:
        dict with keys: portfolio_value, cash, buying_power, equity

    Raises:
        RuntimeError: If the account info cannot be retrieved
    """
    import asyncio

    loop = asyncio.get_event_loop()

    def _fetch():
        client = get_client()
        try:
            account = client.get_account()
            return {
                "portfolio_value": float(account.portfolio_value),
                "cash": float(account.cash),
                "buying_power": float(account.buying_power),
                "equity": float(account.equity),
            }
        except Exception as exc:
            raise RuntimeError(f"Failed to fetch Alpaca account info: {exc}") from exc

    info = await loop.run_in_executor(None, _fetch)
    logger.info(
        "Alpaca account | portfolio_value=$%.2f cash=$%.2f",
        info["portfolio_value"],
        info["cash"],
    )
    return info


async def place_order(decision: TradeDecision, quantity: int) -> dict:
    """
    Place a market order on Alpaca paper trading account.

    Args:
        decision: TradeDecision containing ticker and direction
        quantity: Number of shares to buy (long) or sell short

    Returns:
        dict with order confirmation: order_id, status, ticker, qty, side

    Raises:
        ValueError: If direction is 'neutral' (cannot place neutral order)
        RuntimeError: If Alpaca rejects the order
    """
    import asyncio

    if decision.direction == "neutral":
        raise ValueError(f"Cannot place order for neutral direction on {decision.ticker}")

    side = "buy" if decision.direction == "long" else "sell"
    loop = asyncio.get_event_loop()

    def _place():
        client = get_client()
        try:
            order = client.submit_order(
                symbol=decision.ticker,
                qty=quantity,
                side=side,
                type="market",
                time_in_force="day",
            )
            return {
                "order_id": order.id,
                "status": order.status,
                "ticker": order.symbol,
                "qty": int(order.qty),
                "side": order.side,
            }
        except Exception as exc:
            raise RuntimeError(
                f"Alpaca order rejected for {decision.ticker} "
                f"{side} {quantity} shares: {exc}"
            ) from exc

    result = await loop.run_in_executor(None, _place)
    logger.info(
        "Order placed | ticker=%s side=%s qty=%d order_id=%s status=%s",
        result["ticker"],
        result["side"],
        result["qty"],
        result["order_id"],
        result["status"],
    )
    return result


async def get_positions() -> list[dict]:
    """
    Return all currently open positions from the Alpaca account.

    Returns:
        List of dicts with keys: ticker, qty, side, avg_entry_price,
        current_price, unrealized_pl, unrealized_plpc

    Raises:
        RuntimeError: If positions cannot be retrieved
    """
    import asyncio

    loop = asyncio.get_event_loop()

    def _fetch():
        client = get_client()
        try:
            positions = client.list_positions()
            return [
                {
                    "ticker": p.symbol,
                    "qty": int(p.qty),
                    "side": p.side,
                    "avg_entry_price": float(p.avg_entry_price),
                    "current_price": float(p.current_price),
                    "unrealized_pl": float(p.unrealized_pl),
                    "unrealized_plpc": float(p.unrealized_plpc),
                }
                for p in positions
            ]
        except Exception as exc:
            raise RuntimeError(f"Failed to fetch Alpaca positions: {exc}") from exc

    positions = await loop.run_in_executor(None, _fetch)
    logger.info("Alpaca positions: %d open", len(positions))
    return positions


async def get_bars(ticker: str, limit: int = 25) -> list[dict]:
    """
    Fetch the most recent daily OHLCV bars for a ticker from Alpaca.
    Feed: first value in ``ALPACA_DATA_FEED`` (comma-separated), default ``iex``.

    Uses an explicit date range window sized to the requested limit (approximately
    1.5× calendar days to account for weekends and holidays) so the returned
    DataFrame contains at most `limit` trading days.

    Args:
        ticker: Stock ticker symbol (e.g. "AAPL")
        limit: Approximate number of trading days to retrieve (default 25)

    Returns:
        List of dicts with keys: timestamp, open, high, low, close, volume
        Sorted oldest-first. May contain slightly fewer rows than limit if
        trading days are sparse in the window.

    Raises:
        RuntimeError: If bars cannot be retrieved from Alpaca
    """
    import asyncio
    from datetime import date, timedelta

    loop = asyncio.get_event_loop()

    def _fetch():
        client = get_client()
        try:
            # Use ~1.5× calendar days to cover weekends/holidays
            end = date.today().isoformat()
            start = (date.today() - timedelta(days=int(limit * 1.5) + 5)).isoformat()
            feed = (os.getenv("ALPACA_DATA_FEED", "iex") or "iex").split(",")[0].strip() or "iex"
            bars = client.get_bars(
                ticker,
                TimeFrame(1, TimeFrameUnit.Day),
                start=start,
                end=end,
                feed=feed,
            )
            df = bars.df
            if df.empty:
                raise RuntimeError(f"No bars returned for {ticker}")
            # Return only the most recent `limit` rows
            df = df.tail(limit)
            return [
                {
                    "timestamp": str(ts),
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": int(row["volume"]),
                }
                for ts, row in df.iterrows()
            ]
        except Exception as exc:
            raise RuntimeError(f"Failed to get bars for {ticker}: {exc}") from exc

    result = await loop.run_in_executor(None, _fetch)
    logger.debug("Fetched %d bars for %s", len(result), ticker)
    return result


async def close_position(ticker: str) -> dict:
    """
    Close the entire open position for a given ticker.

    Args:
        ticker: Stock ticker symbol

    Returns:
        dict with close order confirmation: order_id, status, ticker

    Raises:
        RuntimeError: If the position cannot be closed
    """
    import asyncio

    loop = asyncio.get_event_loop()

    def _close():
        client = get_client()
        try:
            order = client.close_position(ticker)
            return {
                "order_id": order.id,
                "status": order.status,
                "ticker": order.symbol,
            }
        except Exception as exc:
            raise RuntimeError(f"Failed to close position for {ticker}: {exc}") from exc

    result = await loop.run_in_executor(None, _close)
    logger.info("Position closed | ticker=%s order_id=%s", result["ticker"], result["order_id"])
    return result
