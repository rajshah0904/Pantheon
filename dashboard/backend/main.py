"""
Pantheon Dashboard — FastAPI backend.

Endpoints (Phase 5):
  GET  /portfolio          — Current portfolio state (positions, P&L, cash)
  GET  /positions          — All open positions with Greeks
  GET  /trades             — Trade history from ClickHouse
  GET  /agent-feed         — Recent agent reasoning chains
  GET  /risk               — Live risk metrics from C++ layer
  GET  /filings            — Filing ingestion status

WebSocket (Phase 5):
  WS   /ws/portfolio       — Live portfolio P&L stream

TODO: Implement in Phase 5
"""

from fastapi import FastAPI

app = FastAPI(title="Pantheon Dashboard API", version="0.1.0")


@app.get("/health")
async def health():
    return {"status": "ok", "phase": 1}
