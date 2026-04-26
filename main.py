import asyncio
import logging
import sys
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

from data.edgar import get_latest_10k, parse_mda_section
from data.alpaca import get_current_price
from data.screener import screen_sp500
from agents.fundamental import FundamentalAgent
from models.signals import TradeDecision
from strategy.portfolio import PortfolioManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(name)s | %(levelname)s | %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(f"logs/pantheon_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"),
    ],
)
logger = logging.getLogger("pantheon")


async def run_pipeline(ticker: str = None):
    """
    Execute the full Pantheon pipeline for a single ticker.

    If no ticker is provided, runs the S&P 500 screener first and analyzes
    the top candidate.

    Steps:
      1. Pull latest 10-K from SEC EDGAR
      2. Extract MD&A section
      3. Run FundamentalAgent to produce a signal
      4. Fetch current market price from Alpaca
      5. Construct a TradeDecision from the signal + pass to PortfolioManager
      6. Estimate Fama-French + momentum factor loadings

    Args:
        ticker: Stock ticker symbol to analyze. If None, screener selects one.

    Returns:
        TradeLog recording the outcome (executed or skipped with reason)
    """
    logger.info("=" * 60)
    if ticker is None:
        logger.info("Pantheon pipeline starting | mode=screener")
        candidates = await screen_sp500()
        ticker = candidates[0]
        logger.info("Screener selected: %s", ticker)
    else:
        logger.info("Pantheon pipeline starting | ticker=%s", ticker)
    logger.info("=" * 60)

    # Step 1: Pull filing from EDGAR
    logger.info("Step 1/6 | Pulling latest 10-K for %s from SEC EDGAR", ticker)
    try:
        filing = await get_latest_10k(ticker)
    except Exception as exc:
        logger.error("EDGAR fetch failed for %s: %s", ticker, exc, exc_info=True)
        raise

    mda = parse_mda_section(filing["raw_text"])
    logger.info(
        "Step 1/6 | Done | filing_date=%s accession=%s mda_length=%d chars",
        filing["filing_date"],
        filing["accession_number"],
        len(mda),
    )

    # Step 2: Run Fundamental Agent
    logger.info("Step 2/6 | Running FundamentalAgent on %s", ticker)
    try:
        agent = FundamentalAgent()
        signal = await agent.analyze(ticker, mda)
    except Exception as exc:
        logger.error("FundamentalAgent failed for %s: %s", ticker, exc, exc_info=True)
        raise

    logger.info(
        "Step 2/6 | Done | direction=%s conviction=%.2f",
        signal.direction,
        signal.conviction,
    )
    logger.info("Thesis: %s", signal.thesis)
    if signal.red_flags:
        logger.info("Red flags: %s", " | ".join(signal.red_flags))

    # Step 3: Get current market price
    logger.info("Step 3/6 | Fetching current price for %s", ticker)
    try:
        price = await get_current_price(ticker)
    except Exception as exc:
        logger.error("Price fetch failed for %s: %s", ticker, exc, exc_info=True)
        raise

    logger.info("Step 3/6 | Done | price=$%.2f", price)

    # Step 4: Construct trade decision
    logger.info("Step 4/6 | Constructing TradeDecision for %s", ticker)
    if signal.direction == "long":
        target_price = round(price * 1.12, 2)
        stop_price = round(price * 0.95, 2)
    elif signal.direction == "short":
        target_price = round(price * 0.88, 2)
        stop_price = round(price * 1.05, 2)
    else:  # neutral — no directional targets
        target_price = price
        stop_price = price

    decision = TradeDecision(
        ticker=ticker,
        direction=signal.direction,
        conviction=signal.conviction,
        thesis=signal.thesis,
        entry_price=price,
        target_price=target_price,
        stop_loss=stop_price,
        position_size_pct=round(signal.conviction * 0.10, 4),
        holding_period_days=14,
        key_risks=signal.red_flags,
        fundamental_signal=signal,
    )
    logger.info(
        "Step 4/6 | Done | entry=$%.2f target=$%.2f stop=$%.2f size=%.1f%%",
        decision.entry_price,
        decision.target_price,
        decision.stop_loss,
        decision.position_size_pct * 100,
    )

    # Step 5: Portfolio decision and execution
    logger.info("Step 5/6 | Portfolio manager evaluating trade for %s", ticker)
    manager = PortfolioManager()
    try:
        trade_log = await manager.process_decision(decision)
    except Exception as exc:
        logger.error("PortfolioManager failed for %s: %s", ticker, exc, exc_info=True)
        raise

    if trade_log.executed:
        logger.info(
            "Step 5/6 | TRADE EXECUTED | order_id=%s",
            trade_log.alpaca_order_id,
        )
    else:
        logger.info("Step 5/6 | TRADE SKIPPED | reason=%s", trade_log.skip_reason)

    # Step 6: Factor model
    logger.info("Step 6/6 | Estimating factor loadings for %s", ticker)
    from models.factor_model import estimate_factor_loadings
    factor_result = await estimate_factor_loadings([ticker])
    loadings = factor_result.loadings[ticker]
    logger.info(
        "Factor loadings | beta=%.2f SMB=%.2f HML=%.2f Mom=%.2f R²=%.2f",
        loadings.beta_market,
        loadings.beta_smb,
        loadings.beta_hml,
        loadings.beta_wml,
        loadings.r_squared,
    )

    logger.info("=" * 60)
    logger.info("Pipeline complete")
    logger.info("=" * 60)
    return trade_log


if __name__ == "__main__":
    ticker = sys.argv[1] if len(sys.argv) > 1 else None
    asyncio.run(run_pipeline(ticker))
