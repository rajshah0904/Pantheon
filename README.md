# Pantheon

An AI-native long/short equity trading system where LLM agent swarms act as fund managers.

## The Vision

Most "AI trading" bolts a model onto an existing quant strategy. Pantheon is architected differently: **the agents ARE the strategy**. They read SEC filings, reason about mispricing, and make autonomous trading decisions. The execution infrastructure exists to serve them — not the other way around.

The thesis: the next Renaissance Technologies will be built on AI from the ground up, not retrofitted.

## Current Status: Phase 1 — Foundation Pipeline

The core pipeline is live:
- SEC EDGAR 10-K ingestion with MD&A extraction
- FundamentalAgent powered by Claude (Anthropic API) producing structured signals
- Alpaca paper trading execution
- Full structured logging throughout

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                        AGENT SWARM                          │
│                                                             │
│  ScreenerAgent  →  FundamentalAgent  +  SentimentAgent      │
│                         ↓                                   │
│                    MacroAgent  +  RiskAgent                 │
│                         ↓                                   │
│                   SupervisorAgent                           │
│             (final decision + reasoning chain)              │
└──────────────────────────┬──────────────────────────────────┘
                           │ TradeDecision (Pydantic)
┌──────────────────────────▼──────────────────────────────────┐
│                    STRATEGY LAYER (Python)                   │
│                                                             │
│  PortfolioManager → conviction check → size calc → order   │
└──────────────────────────┬──────────────────────────────────┘
                           │ ZeroMQ (Phase 2)
┌──────────────────────────▼──────────────────────────────────┐
│                 EXECUTION CORE (C++)                         │
│                                                             │
│  OrderBook  →  PositionTracker  →  RiskEnforcement          │
└──────────────────────────┬──────────────────────────────────┘
                           │
┌──────────────────────────▼──────────────────────────────────┐
│                      DATA LAYER                              │
│                                                             │
│  SEC EDGAR API  │  Alpaca API  │  ClickHouse  │  Alt Data   │
└─────────────────────────────────────────────────────────────┘
                           │
┌──────────────────────────▼──────────────────────────────────┐
│                     DASHBOARD                                │
│                                                             │
│  React frontend  +  FastAPI backend                         │
│  Live P&L  │  Agent reasoning feed  │  Risk metrics         │
└─────────────────────────────────────────────────────────────┘
```

### Data Flow

1. **ScreenerAgent** narrows S&P 500 to 20-30 candidates (price movement, filings, options activity)
2. **FundamentalAgent** reads 10-Ks and 10-Qs, builds long/short thesis with conviction score
3. **SentimentAgent** reads earnings call transcripts for tone, guidance direction, management confidence
4. **MacroAgent** synthesizes Fed communications, VIX, and sector rotation into a regime assessment
5. **RiskAgent** monitors live portfolio Greeks, drawdown, and concentration limits
6. **SupervisorAgent** synthesizes all signals into a final `TradeDecision` with full reasoning chain
7. **PortfolioManager** validates against rules, sizes the position, and places the order via Alpaca

## Setup

```bash
# Clone and set up environment
git clone <repo>
cd pantheon
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Configure credentials
cp .env.example .env
# Edit .env with your actual keys:
#   ANTHROPIC_API_KEY — from console.anthropic.com
#   ALPACA_API_KEY / ALPACA_SECRET_KEY — from app.alpaca.markets (paper account)
```

## Running

```bash
# Run the full pipeline on AAPL
python main.py

# Run on a different ticker
python main.py MSFT

# Run tests (unit + integration)
pytest tests/

# Start ClickHouse (for Phase 2+)
cd infra && docker compose up -d
```

## Project Structure

```
pantheon/
  agents/
    base.py              # BaseAgent: Anthropic API calls, JSON parsing, retry logic
    fundamental.py       # FundamentalAgent: reads 10-Ks, builds long/short thesis ✓
    sentiment.py         # SentimentAgent: earnings transcript analysis (Phase 3)
    macro.py             # MacroAgent: regime assessment (Phase 3)
    risk.py              # RiskAgent: portfolio risk monitoring (Phase 3)
    supervisor.py        # SupervisorAgent: synthesizes all signals (Phase 4)
  data/
    edgar.py             # SEC EDGAR API: 10-K/10-Q/8-K ingestion ✓
    alpaca.py            # Alpaca paper trading: orders, positions, prices ✓
    screener.py          # S&P 500 candidate screener (Phase 2)
  models/
    signals.py           # Pydantic models: signals, decisions, positions ✓
    portfolio.py         # Portfolio and TradeLog models ✓
  strategy/
    portfolio.py         # PortfolioManager: execute/skip decisions ✓
    sizing.py            # Kelly criterion, vol-adjusted sizing (Phase 3/4)
    hedging.py           # Beta neutralization via SPY (Phase 3)
  core/
    __init__.py          # C++ order book + position tracker interfaces (Phase 2)
  infra/
    docker-compose.yml   # ClickHouse
    clickhouse/schema.sql
    zeromq/config.py     # ZeroMQ socket configuration
  dashboard/
    backend/main.py      # FastAPI dashboard API (Phase 5)
    frontend/            # React dashboard (Phase 5)
  scripts/
    backfill_filings.py  # Historical filing ingestion (Phase 2)
    backtest.py          # Walk-forward backtester (Phase 4)
  tests/
    test_edgar.py        # EDGAR integration tests
    test_fundamental_agent.py  # Agent unit tests
    test_alpaca.py       # Alpaca integration tests
    test_pipeline.py     # End-to-end pipeline tests
  main.py                # Pipeline entry point ✓
```

## Build Roadmap

| Phase | Focus | Key Deliverables |
|-------|-------|-----------------|
| **1 — Foundation** ✓ | Core pipeline | FundamentalAgent + EDGAR + Alpaca paper trading |
| **2 — Screener + Data** | Candidate generation | ScreenerAgent, EDGAR backfill, ClickHouse integration |
| **3 — Full Agent Swarm** | All specialist agents | SentimentAgent, MacroAgent, RiskAgent, vol-sizing |
| **4 — Supervisor + Backtest** | Decision synthesis | SupervisorAgent, Kelly sizing, walk-forward backtest |
| **5 — C++ Core** | Execution infrastructure | Order book, position tracker, ZeroMQ bridge |
| **6 — Dashboard** | Observability | React frontend, live P&L feed, agent reasoning viewer |

## Design Principles

- **Async throughout**: every IO operation is `async`. Parallel agent calls via `asyncio.gather()`.
- **Pydantic validation everywhere**: no raw dicts between layers. Every data structure is a model.
- **Structured logging**: `timestamp | module | level | message`. Every significant step logged.
- **No hardcoded credentials**: everything reads from `.env` via `python-dotenv`.
- **Stub-first interfaces**: future components have type-annotated method signatures now, so the strategy layer can be written against them before implementation.
