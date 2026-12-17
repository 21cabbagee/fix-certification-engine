-- Institutional FIX 4.4 / 5.0 Session Simulator & Order-Routing Validator
-- PostgreSQL Audit & Certification Schema

CREATE TABLE IF NOT EXISTS fix_sessions (
    session_id          TEXT PRIMARY KEY,
    begin_string        TEXT NOT NULL,          -- 'FIX.4.4' or 'FIXT.1.1'
    default_appl_ver_id TEXT,                   -- NULL for 4.4, '9' (FIX 5.0 SP2) for FIXT.1.1
    sender_comp_id      TEXT NOT NULL,
    target_comp_id      TEXT NOT NULL,
    counterparty_name   TEXT NOT NULL,
    asset_scope         TEXT NOT NULL DEFAULT 'EQUITIES_FUTURES',
    in_seq_num          INTEGER NOT NULL DEFAULT 1,
    out_seq_num         INTEGER NOT NULL DEFAULT 1,
    heartbeat_int       INTEGER NOT NULL DEFAULT 30,
    status              TEXT NOT NULL DEFAULT 'DISCONNECTED', -- DISCONNECTED, LOGON_SENT, ACTIVE, LOGGED_OUT
    last_logon_at       TIMESTAMPTZ,
    last_heartbeat_at   TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS fix_messages (
    id                  BIGSERIAL PRIMARY KEY,
    session_id          TEXT NOT NULL REFERENCES fix_sessions(session_id) ON DELETE CASCADE,
    direction           TEXT NOT NULL CHECK (direction IN ('INBOUND', 'OUTBOUND')),
    begin_string        TEXT NOT NULL,
    msg_type            TEXT NOT NULL,
    msg_type_name       TEXT NOT NULL,
    msg_seq_num         INTEGER NOT NULL,
    poss_dup_flag       BOOLEAN NOT NULL DEFAULT FALSE,
    sender_comp_id      TEXT NOT NULL,
    target_comp_id      TEXT NOT NULL,
    sending_time        TEXT,
    raw_fix             TEXT NOT NULL,          -- SOH replaced with '|' for readable storage or exact wire
    wire_hex            TEXT,                   -- Exact wire hex or SOH-preserving representation
    parsed_tags         JSONB NOT NULL,
    validation_valid    BOOLEAN NOT NULL DEFAULT TRUE,
    validation_errors   JSONB NOT NULL DEFAULT '[]'::jsonb,
    latency_us          INTEGER DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_fix_messages_session_seq ON fix_messages(session_id, msg_seq_num);
CREATE INDEX IF NOT EXISTS idx_fix_messages_msg_type ON fix_messages(msg_type);
CREATE INDEX IF NOT EXISTS idx_fix_messages_created_at ON fix_messages(created_at DESC);

CREATE TABLE IF NOT EXISTS fix_orders (
    cl_ord_id           TEXT NOT NULL,
    session_id          TEXT NOT NULL REFERENCES fix_sessions(session_id) ON DELETE CASCADE,
    order_id            TEXT NOT NULL,
    orig_cl_ord_id      TEXT,
    asset_class         TEXT NOT NULL CHECK (asset_class IN ('EQUITY', 'FUTURES')),
    symbol              TEXT NOT NULL,
    security_type       TEXT NOT NULL DEFAULT 'CS', -- 'CS' or 'FUT'
    maturity_month_year TEXT,                       -- Tag 200 for Futures (e.g., 202612)
    cfi_code            TEXT,                       -- Tag 461 (e.g., FXXXXS)
    security_exchange   TEXT,                       -- Tag 207 (e.g., XNAS, CME, NYMEX)
    contract_multiplier NUMERIC(18, 6) DEFAULT 1,
    account             TEXT,
    side                TEXT NOT NULL,              -- '1'=Buy, '2'=Sell, '5'=SellShort
    ord_type            TEXT NOT NULL,              -- '1'=Market, '2'=Limit, '3'=Stop, '4'=StopLimit
    time_in_force       TEXT NOT NULL DEFAULT '0',  -- '0'=Day, '1'=GTC, '3'=IOC, '4'=FOK
    order_qty           NUMERIC(18, 4) NOT NULL,
    cum_qty             NUMERIC(18, 4) NOT NULL DEFAULT 0,
    leaves_qty          NUMERIC(18, 4) NOT NULL,
    price               NUMERIC(18, 6),
    stop_px             NUMERIC(18, 6),
    avg_px              NUMERIC(18, 6) NOT NULL DEFAULT 0,
    ord_status          TEXT NOT NULL,              -- '0'=New, '1'=PartialFill, '2'=Filled, '4'=Canceled, '5'=Replaced, '8'=Rejected
    text_msg            TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (session_id, cl_ord_id)
);

CREATE INDEX IF NOT EXISTS idx_fix_orders_order_id ON fix_orders(order_id);
CREATE INDEX IF NOT EXISTS idx_fix_orders_symbol ON fix_orders(symbol);

CREATE TABLE IF NOT EXISTS fix_executions (
    exec_id             TEXT PRIMARY KEY,
    session_id          TEXT NOT NULL REFERENCES fix_sessions(session_id) ON DELETE CASCADE,
    order_id            TEXT NOT NULL,
    cl_ord_id           TEXT NOT NULL,
    orig_cl_ord_id      TEXT,
    asset_class         TEXT NOT NULL,
    symbol              TEXT NOT NULL,
    side                TEXT NOT NULL,
    exec_type           TEXT NOT NULL,              -- '0'=New, '4'=Canceled, '5'=Replaced, '8'=Rejected, 'F'=Trade
    ord_status          TEXT NOT NULL,
    last_qty            NUMERIC(18, 4) NOT NULL DEFAULT 0,
    last_px             NUMERIC(18, 6) NOT NULL DEFAULT 0,
    cum_qty             NUMERIC(18, 4) NOT NULL DEFAULT 0,
    leaves_qty          NUMERIC(18, 4) NOT NULL DEFAULT 0,
    avg_px              NUMERIC(18, 6) NOT NULL DEFAULT 0,
    transact_time       TEXT NOT NULL,
    text_msg            TEXT,
    raw_exec_report     TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_fix_executions_session ON fix_executions(session_id, created_at DESC);

CREATE TABLE IF NOT EXISTS sequence_recovery_events (
    id                  BIGSERIAL PRIMARY KEY,
    session_id          TEXT NOT NULL REFERENCES fix_sessions(session_id) ON DELETE CASCADE,
    event_type          TEXT NOT NULL, -- 'GAP_DETECTED', 'RESEND_REQUEST_SENT', 'POSS_DUP_REPLAYED', 'GAP_FILL_SENT', 'STALE_SEQ_REJECTED'
    expected_seq        INTEGER NOT NULL,
    received_seq        INTEGER NOT NULL,
    begin_seq_no        INTEGER,
    end_seq_no          INTEGER,
    details             TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS certification_runs (
    run_id              TEXT PRIMARY KEY,
    counterparty_filter TEXT,
    protocol_filter     TEXT,
    total_cases         INTEGER NOT NULL,
    passed_cases        INTEGER NOT NULL,
    failed_cases        INTEGER NOT NULL,
    duration_ms         INTEGER NOT NULL,
    triggered_by        TEXT NOT NULL DEFAULT 'API',
    started_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS certification_case_results (
    id                  BIGSERIAL PRIMARY KEY,
    run_id              TEXT NOT NULL REFERENCES certification_runs(run_id) ON DELETE CASCADE,
    case_id             TEXT NOT NULL,
    suite_name          TEXT NOT NULL,
    counterparty        TEXT NOT NULL,
    protocol            TEXT NOT NULL,
    asset_class         TEXT NOT NULL,
    title               TEXT NOT NULL,
    passed              BOOLEAN NOT NULL,
    duration_ms         INTEGER NOT NULL,
    assertions          JSONB NOT NULL,
    wire_trace          JSONB NOT NULL,
    error_message       TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cert_case_run ON certification_case_results(run_id);
