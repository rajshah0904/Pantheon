from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime

from .signals import Position, TradeDecision


class Portfolio(BaseModel):
    positions: dict[str, Position] = {}
    cash: float = 100_000.0
    total_value: float = 100_000.0
    realized_pnl: float = 0.0
    max_positions: int = 10
    max_position_size_pct: float = 0.10


class TradeLog(BaseModel):
    decision: TradeDecision
    executed: bool
    skip_reason: Optional[str] = None
    alpaca_order_id: Optional[str] = None
    timestamp: datetime = Field(default_factory=datetime.utcnow)
