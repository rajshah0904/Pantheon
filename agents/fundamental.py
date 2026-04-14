import logging

from .base import BaseAgent
from models.signals import FundamentalSignal

logger = logging.getLogger(__name__)


class FundamentalAgent(BaseAgent):

    SYSTEM_PROMPT = """You are a senior equity analyst at a long/short hedge fund.
Your job is to read SEC filings and identify whether a stock is mispriced.

You think like this:
- What are the 2-3 key drivers of this business?
- Are those drivers accelerating or decelerating?
- What is management telling us vs what the numbers show?
- What would make this thesis wrong?

You are direct, precise, and quantitative. You back every claim with specific
numbers from the filing. You are skeptical of management spin.

If the filing text is empty or lacks sufficient information, return direction=neutral
with a conviction below 0.3 and explain the data gap in the thesis field.

You output structured JSON only."""

    async def analyze(self, ticker: str, filing_text: str) -> FundamentalSignal:
        """
        Analyze SEC filing text for a given ticker and return a FundamentalSignal.

        Args:
            ticker: Stock ticker symbol (e.g. "AAPL")
            filing_text: MD&A section text from a 10-K or 10-Q filing

        Returns:
            FundamentalSignal with direction, conviction, thesis, and key metrics
        """
        logger.info("FundamentalAgent analyzing %s | filing_length=%d chars", ticker, len(filing_text))

        if not filing_text or len(filing_text.strip()) < 50:
            logger.warning("Insufficient filing text for %s — returning neutral signal", ticker)
            return FundamentalSignal(
                ticker=ticker,
                direction="neutral",
                conviction=0.1,
                thesis="Insufficient filing data to form a view.",
                key_metrics={},
                red_flags=["Empty or near-empty filing text provided"],
            )

        prompt = f"""Analyze this SEC filing excerpt for {ticker} and produce a structured investment signal.

FILING TEXT:
{filing_text}

Evaluate:
1. Revenue growth trajectory — accelerating, decelerating, or flat?
2. Margin trends — expanding or compressing, and why?
3. Key business segment performance
4. Management guidance vs prior period language — is guidance going up, flat, or down?
5. Any red flags in risk factors, litigation, or accounting changes?
6. Overall: is this stock likely OVERVALUED (short), UNDERVALUED (long), or FAIRLY VALUED (neutral)?

Provide specific numbers from the filing to support every claim. Be skeptical of spin."""

        signal = await self.call_llm(
            prompt=prompt,
            output_model=FundamentalSignal,
            system_prompt=self.SYSTEM_PROMPT,
        )

        # Ensure ticker is correctly set regardless of what the model returns
        signal = signal.model_copy(update={"ticker": ticker})

        logger.info(
            "FundamentalAgent result for %s | direction=%s conviction=%.2f",
            ticker,
            signal.direction,
            signal.conviction,
        )
        return signal
