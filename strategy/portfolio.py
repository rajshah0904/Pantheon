import logging
import math

from models.signals import TradeDecision
from models.portfolio import TradeLog
from data.alpaca import get_current_price, place_order, get_account

logger = logging.getLogger(__name__)


class PortfolioManager:
    def __init__(self):
        self.max_positions = 10
        self.max_position_size_pct = 0.10
        self.min_conviction = 0.6

    async def process_decision(self, decision: TradeDecision) -> TradeLog:
        """
        Evaluate a TradeDecision against portfolio rules and execute or skip.

        Checks:
        1. Conviction threshold (>= min_conviction)
        2. Direction is actionable (not neutral)
        3. Open position count < max_positions (fetched from Alpaca)
        4. Calculates quantity and places order

        Args:
            decision: Fully formed TradeDecision from agents

        Returns:
            TradeLog recording whether the trade was executed or skipped
        """
        logger.info(
            "Processing decision | ticker=%s direction=%s conviction=%.2f",
            decision.ticker,
            decision.direction,
            decision.conviction,
        )

        # Check 1: Conviction threshold
        if decision.conviction < self.min_conviction:
            reason = (
                f"Conviction {decision.conviction:.2f} below minimum {self.min_conviction}"
            )
            logger.info("Trade SKIPPED | %s | ticker=%s", reason, decision.ticker)
            return TradeLog(decision=decision, executed=False, skip_reason=reason)

        # Check 2: Neutral direction is not actionable
        if decision.direction == "neutral":
            reason = "Direction is neutral — no trade to place"
            logger.info("Trade SKIPPED | %s | ticker=%s", reason, decision.ticker)
            return TradeLog(decision=decision, executed=False, skip_reason=reason)

        # Check 3: Position count limit (infer from Alpaca live positions)
        try:
            from data.alpaca import get_positions
            open_positions = await get_positions()
            if len(open_positions) >= self.max_positions:
                reason = (
                    f"Max positions reached ({self.max_positions}); "
                    f"currently {len(open_positions)} open"
                )
                logger.warning("Trade SKIPPED | %s | ticker=%s", reason, decision.ticker)
                return TradeLog(decision=decision, executed=False, skip_reason=reason)
        except RuntimeError as exc:
            logger.error("Failed to fetch open positions: %s", exc, exc_info=True)
            reason = f"Could not verify open position count: {exc}"
            return TradeLog(decision=decision, executed=False, skip_reason=reason)

        # Calculate quantity
        try:
            quantity = await self.calculate_quantity(
                decision.ticker, decision.position_size_pct
            )
        except Exception as exc:
            logger.error(
                "Failed to calculate quantity for %s: %s", decision.ticker, exc, exc_info=True
            )
            reason = f"Quantity calculation failed: {exc}"
            return TradeLog(decision=decision, executed=False, skip_reason=reason)

        if quantity <= 0:
            reason = f"Calculated quantity is {quantity} — insufficient buying power"
            logger.warning("Trade SKIPPED | %s | ticker=%s", reason, decision.ticker)
            return TradeLog(decision=decision, executed=False, skip_reason=reason)

        # Place order
        try:
            order = await place_order(decision, quantity)
        except RuntimeError as exc:
            logger.error(
                "Order placement failed for %s: %s", decision.ticker, exc, exc_info=True
            )
            reason = f"Alpaca order rejected: {exc}"
            return TradeLog(decision=decision, executed=False, skip_reason=reason)

        logger.info(
            "Trade EXECUTED | ticker=%s direction=%s qty=%d order_id=%s",
            decision.ticker,
            decision.direction,
            quantity,
            order["order_id"],
        )
        return TradeLog(
            decision=decision,
            executed=True,
            alpaca_order_id=order["order_id"],
        )

    async def calculate_quantity(self, ticker: str, position_size_pct: float) -> int:
        """
        Calculate the number of shares to buy for a given position size percentage.

        Args:
            ticker: Stock ticker symbol
            position_size_pct: Fraction of portfolio to allocate (0.0 to 1.0)

        Returns:
            Integer number of shares (floored, minimum 0)
        """
        # Clamp position size to maximum allowed
        effective_pct = min(position_size_pct, self.max_position_size_pct)

        account = await get_account()
        portfolio_value = account["portfolio_value"]
        dollar_amount = portfolio_value * effective_pct

        current_price = await get_current_price(ticker)
        if current_price <= 0:
            raise ValueError(f"Invalid price {current_price} for {ticker}")

        quantity = math.floor(dollar_amount / current_price)
        logger.info(
            "Quantity calc | ticker=%s portfolio_value=$%.2f pct=%.2f%% "
            "dollar_amount=$%.2f price=$%.2f qty=%d",
            ticker,
            portfolio_value,
            effective_pct * 100,
            dollar_amount,
            current_price,
            quantity,
        )
        return quantity
