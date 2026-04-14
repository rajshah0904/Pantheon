from .base import BaseAgent
from models.signals import RiskAssessment
from models.portfolio import Portfolio


class RiskAgent(BaseAgent):
    """
    Monitors live portfolio for concentration risk, drawdown limits,
    and position sizing violations. Receives real-time position data
    from the C++ execution core via ZeroMQ bridge.

    Enforces:
    - Max position size (default 10% of NAV)
    - Max sector concentration (default 30% in any single GICS sector)
    - Portfolio drawdown limit (default 8% from HWM triggers risk-off mode)
    - Max open positions (default 10)

    TODO: Implement in Phase 3
    """

    async def check_portfolio(self, portfolio: Portfolio) -> RiskAssessment:
        """
        Assess current portfolio risk and return a structured RiskAssessment.

        Args:
            portfolio: Current portfolio state including positions and cash

        Returns:
            RiskAssessment with utilization metrics, warnings, and can_add_position flag

        Raises:
            NotImplementedError: Until Phase 3 implementation
        """
        raise NotImplementedError("RiskAgent not yet implemented")

    async def analyze(self, *args, **kwargs):
        raise NotImplementedError("RiskAgent not yet implemented")
