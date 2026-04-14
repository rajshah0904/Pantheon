from .base import BaseAgent
from models.signals import (
    TradeDecision,
    FundamentalSignal,
    SentimentSignal,
    MacroRegime,
    RiskAssessment,
)


class SupervisorAgent(BaseAgent):
    """
    Portfolio supervisor. Receives signals from all specialist agents,
    synthesizes them into a final trade decision with a full reasoning chain.

    Decision logic:
    - All four signals (fundamental, sentiment, macro, risk) must be available
    - Fundamental and sentiment must agree on direction (or fundamental overrides
      with conviction > 0.8)
    - Macro regime must support the direction (risk_on for longs, risk_off for shorts)
    - Risk assessment must indicate can_add_position = True
    - Final conviction is a weighted blend of agent convictions
    - Position size is conviction * max_position_size_pct, capped by RiskAssessment

    Runs all specialist agents in parallel via asyncio.gather() before deciding.

    TODO: Implement in Phase 4
    """

    async def decide(
        self,
        ticker: str,
        fundamental: FundamentalSignal,
        sentiment: SentimentSignal,
        macro: MacroRegime,
        risk: RiskAssessment,
    ) -> TradeDecision:
        """
        Synthesize specialist agent signals into a final trade decision.

        Args:
            ticker: Stock ticker symbol
            fundamental: Signal from FundamentalAgent
            sentiment: Signal from SentimentAgent
            macro: Current market regime from MacroAgent
            risk: Portfolio risk state from RiskAgent

        Returns:
            TradeDecision with full reasoning chain, entry/target/stop prices,
            and position sizing

        Raises:
            NotImplementedError: Until Phase 4 implementation
        """
        raise NotImplementedError("SupervisorAgent not yet implemented")

    async def analyze(self, *args, **kwargs):
        raise NotImplementedError("SupervisorAgent not yet implemented")
