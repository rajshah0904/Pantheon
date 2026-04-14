def kelly_criterion(win_rate: float, avg_win: float, avg_loss: float) -> float:
    """
    Calculate optimal position size fraction using the Kelly Criterion.

    Formula: f* = (p * b - q) / b
    where p = win_rate, q = 1 - p, b = avg_win / avg_loss

    Args:
        win_rate: Historical fraction of winning trades (0.0 to 1.0)
        avg_win: Average profit per winning trade (as a fraction, e.g. 0.12)
        avg_loss: Average loss per losing trade (as a positive fraction, e.g. 0.05)

    Returns:
        Recommended fraction of portfolio to risk per trade (0.0 to 1.0)

    TODO: Implement in Phase 4 when we have sufficient trade history (min 30 trades)
    """
    raise NotImplementedError(
        "Kelly criterion requires a live trade history. Implement in Phase 4."
    )


def volatility_adjusted_size(
    conviction: float, volatility: float, max_size: float
) -> float:
    """
    Size positions inversely proportional to realized volatility.

    Higher volatility = smaller position to maintain consistent risk per trade.
    Conviction acts as a scalar on the base allocation.

    Args:
        conviction: Agent conviction score (0.0 to 1.0)
        volatility: Annualized volatility of the stock (e.g. 0.25 for 25%)
        max_size: Maximum allowed position size as fraction of NAV

    Returns:
        Recommended position size fraction (0.0 to max_size)

    TODO: Implement in Phase 3
    """
    raise NotImplementedError(
        "Volatility-adjusted sizing requires realized vol data. Implement in Phase 3."
    )
