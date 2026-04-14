from pydantic import BaseModel, Field
from typing import Literal, Optional
from datetime import datetime


class FundamentalSignal(BaseModel):
    ticker: str
    direction: Literal['long', 'short', 'neutral']
    conviction: float = Field(ge=0, le=1)
    thesis: str
    key_metrics: dict
    red_flags: list[str]
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class SentimentSignal(BaseModel):
    ticker: str
    tone: Literal['positive', 'neutral', 'negative']
    management_confidence: float = Field(ge=0, le=1)
    guidance_direction: Literal['up', 'flat', 'down']
    key_phrases: list[str]
    red_flags: list[str]
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class MacroRegime(BaseModel):
    regime: Literal['risk_on', 'risk_off', 'neutral']
    vix_level: float
    fed_stance: Literal['hawkish', 'neutral', 'dovish']
    sector_rotation: str
    supports_long: bool
    supports_short: bool
    reasoning: str
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class RiskAssessment(BaseModel):
    portfolio_utilization: float
    open_positions: int
    max_positions: int
    largest_position_pct: float
    sector_concentration: dict
    current_drawdown: float
    can_add_position: bool
    warnings: list[str]
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class TradeDecision(BaseModel):
    ticker: str
    direction: Literal['long', 'short', 'neutral']
    conviction: float = Field(ge=0, le=1)
    thesis: str
    entry_price: float
    target_price: float
    stop_loss: float
    position_size_pct: float
    holding_period_days: int
    key_risks: list[str]
    fundamental_signal: Optional[FundamentalSignal] = None
    sentiment_signal: Optional[SentimentSignal] = None
    macro_regime: Optional[MacroRegime] = None
    risk_assessment: Optional[RiskAssessment] = None
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class Position(BaseModel):
    ticker: str
    direction: Literal['long', 'short']
    quantity: int
    entry_price: float
    current_price: float
    unrealized_pnl: float
    position_size_pct: float
    entry_time: datetime
    thesis: str
    target_price: float
    stop_loss: float
