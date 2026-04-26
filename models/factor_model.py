from __future__ import annotations

import asyncio
import logging
import warnings
from datetime import date

import pandas as pd
import pandas_datareader.data as pdr
import statsmodels.api as sm
from pydantic import BaseModel

from data.alpaca import get_bars

logger = logging.getLogger(__name__)


class FactorLoadings(BaseModel):
    ticker: str
    beta_market: float
    beta_smb: float       # size factor
    beta_hml: float       # value factor
    beta_wml: float       # momentum factor
    r_squared: float
    estimation_date: str
    window_months: int = 36


class FactorModelResult(BaseModel):
    tickers: list[str]
    loadings: dict[str, FactorLoadings]
    estimation_date: str
    factor_names: list[str]


def _fetch_ff_factors() -> pd.DataFrame:
    """
    Download Fama-French 3-factor + Momentum data from Ken French's data library.

    Returns a DataFrame with columns: Mkt-RF, SMB, HML, RF, Mom
    Index is a DatetimeIndex (first calendar day of each month).
    All values are in percent (e.g. 1.5 = 1.5%).

    Intended to run inside an executor — this is a blocking network call.
    """
    # Suppress pandas FutureWarning from pandas_datareader's internal date parsing
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", FutureWarning)
        ff3 = pdr.get_data_famafrench("F-F_Research_Data_Factors", start="2020-01-01")[0]
        mom = pdr.get_data_famafrench("F-F_Momentum_Factor", start="2020-01-01")[0]

    # Both return PeriodIndex (monthly). Convert to DatetimeIndex for alignment.
    ff3.index = ff3.index.to_timestamp()
    mom.index = mom.index.to_timestamp()

    factors = ff3.join(mom, how="inner")
    logger.debug(
        "FF factors loaded: %d months, columns=%s",
        len(factors),
        list(factors.columns),
    )
    return factors


async def _compute_loadings_for_ticker(
    ticker: str,
    factors: pd.DataFrame,
    estimation_date: str,
) -> FactorLoadings | None:
    """
    Compute Fama-French + momentum factor loadings for a single ticker via OLS.

    Downloads ~3 years of daily bars, resamples to monthly returns, aligns with
    FF factors, and fits an OLS regression:

        (stock_return - RF) = α + β_mkt·(Mkt-RF) + β_smb·SMB + β_hml·HML + β_mom·Mom + ε

    Returns None if the ticker has insufficient history or data issues.
    """
    try:
        bars = await get_bars(ticker, limit=800)
    except RuntimeError as exc:
        logger.warning("Could not fetch bars for %s: %s", ticker, exc)
        return None

    if len(bars) < 60:
        logger.warning("Insufficient history for %s: only %d bars", ticker, len(bars))
        return None

    try:
        df = pd.DataFrame(bars)
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        df = df.set_index("timestamp").sort_index()

        # Strip timezone info (Alpaca returns UTC) before resampling/period conversion
        df.index = df.index.tz_localize(None)

        # Resample daily close prices to month-end, then compute monthly returns
        # pandas 2.x requires "ME" (month-end) instead of deprecated "M"
        monthly_close = df["close"].resample("ME").last()
        monthly_returns = monthly_close.pct_change().dropna()

        # Align timestamps: convert month-end dates → period → period-start timestamp
        # so they match the FF factor index (which uses period-start dates)
        monthly_returns.index = monthly_returns.index.to_period("M").to_timestamp()

        merged = monthly_returns.to_frame("stock_ret").join(factors, how="inner")

        if len(merged) < 24:
            logger.warning(
                "Insufficient overlapping months for %s: %d (need 24)",
                ticker,
                len(merged),
            )
            return None

        # FF data is in percent; convert both stock returns and factors to decimal
        rf_decimal = merged["RF"] / 100.0
        excess_ret = merged["stock_ret"] - rf_decimal

        X = merged[["Mkt-RF", "SMB", "HML", "Mom"]] / 100.0
        X = sm.add_constant(X)

        result = sm.OLS(excess_ret, X).fit()
        params = result.params  # Series: const, Mkt-RF, SMB, HML, Mom

        return FactorLoadings(
            ticker=ticker,
            beta_market=float(params["Mkt-RF"]),
            beta_smb=float(params["SMB"]),
            beta_hml=float(params["HML"]),
            beta_wml=float(params["Mom"]),
            r_squared=float(result.rsquared),
            estimation_date=estimation_date,
            window_months=len(merged),
        )

    except Exception as exc:
        logger.error("OLS regression failed for %s: %s", ticker, exc, exc_info=True)
        return None


async def estimate_factor_loadings(tickers: list[str]) -> FactorModelResult:
    """
    Estimate Fama-French 3-factor + Momentum loadings for a list of tickers.

    Downloads FF factors from Ken French's data library (no API key required),
    fetches ~3 years of daily bars from Alpaca, resamples to monthly returns,
    and runs OLS regressions concurrently for all tickers.

    Tickers with insufficient history or data errors are logged and skipped —
    they will not appear in the returned loadings dict.

    Args:
        tickers: List of ticker symbols to estimate

    Returns:
        FactorModelResult with loadings for every ticker that succeeded

    Raises:
        RuntimeError: If FF factor data cannot be downloaded
    """
    loop = asyncio.get_event_loop()
    estimation_date = date.today().isoformat()

    logger.info("Fetching Fama-French factors from Ken French data library")
    try:
        factors = await loop.run_in_executor(None, _fetch_ff_factors)
    except Exception as exc:
        raise RuntimeError(f"Failed to fetch FF factors: {exc}") from exc

    logger.info(
        "FF factors loaded | %d monthly observations | columns=%s",
        len(factors),
        list(factors.columns),
    )

    # Run all ticker regressions concurrently
    tasks = [_compute_loadings_for_ticker(t, factors, estimation_date) for t in tickers]
    raw_results = await asyncio.gather(*tasks, return_exceptions=True)

    loadings: dict[str, FactorLoadings] = {}
    for ticker, result in zip(tickers, raw_results):
        if isinstance(result, Exception):
            logger.error("Factor loading task raised for %s: %s", ticker, result)
        elif result is None:
            logger.warning("No loadings produced for %s (insufficient data)", ticker)
        else:
            loadings[ticker] = result

    logger.info(
        "Factor model complete | %d/%d tickers succeeded",
        len(loadings),
        len(tickers),
    )

    return FactorModelResult(
        tickers=tickers,
        loadings=loadings,
        estimation_date=estimation_date,
        factor_names=["Mkt-RF", "SMB", "HML", "Mom"],
    )
