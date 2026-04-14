CREATE DATABASE IF NOT EXISTS pantheon;

CREATE TABLE IF NOT EXISTS pantheon.filings (
    ticker       String,
    filing_type  String,
    filed_at     DateTime,
    accession_number String,
    mda_text     String,
    raw_text     String,
    ingested_at  DateTime DEFAULT now()
) ENGINE = MergeTree()
ORDER BY (ticker, filed_at);

CREATE TABLE IF NOT EXISTS pantheon.agent_decisions (
    ticker      String,
    agent_name  String,
    timestamp   DateTime DEFAULT now(),
    input_hash  String,
    signal_json String,
    reasoning   String
) ENGINE = MergeTree()
ORDER BY (ticker, timestamp);

CREATE TABLE IF NOT EXISTS pantheon.trades (
    ticker             String,
    direction          String,
    quantity           Int32,
    entry_price        Float64,
    target_price       Float64,
    stop_loss          Float64,
    position_size_pct  Float64,
    conviction         Float64,
    thesis             String,
    placed_at          DateTime DEFAULT now(),
    closed_at          Nullable(DateTime),
    exit_price         Nullable(Float64),
    realized_pnl       Nullable(Float64),
    alpaca_order_id    String
) ENGINE = MergeTree()
ORDER BY placed_at;

CREATE TABLE IF NOT EXISTS pantheon.portfolio_snapshots (
    timestamp        DateTime DEFAULT now(),
    total_value      Float64,
    cash             Float64,
    unrealized_pnl   Float64,
    realized_pnl     Float64,
    open_positions   Int32
) ENGINE = MergeTree()
ORDER BY timestamp;
