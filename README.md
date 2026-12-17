# FIX 4.4 / 5.0 Session Simulator & Order-Routing Validator

> **Live Demo Website:** https://21cabbagee.github.io/fix-certification-engine/

An institutional **FIX protocol testing and certification engine** built with **Python**, **QuickFIX**, **PostgreSQL**, and **FastAPI**—plus an interactive web workbench you can try right in your browser or run locally with a real database and C++ QuickFIX TCP sockets.

---

## Wait—What is FIX? (Beginner Explanation)

When banks, hedge funds, and stock/futures exchanges send buy and sell orders to each other, they don't use slow REST/JSON APIs—they talk over a super-fast text format called **FIX** (*Financial Information eXchange*).

A FIX message looks like a string of `tag=value` pairs separated by `|` (on the real wire, an invisible character called `SOH`):

```text
8=FIX.4.4|9=139|35=D|49=BUY_DESK|56=NASDAQ|34=2|52=20261217-16:30:00.000|11=ORD-101|55=AAPL|54=1|38=100|40=2|44=192.50|10=084|
```

Here is what the main message types in this project mean in plain English:

| FIX Code | Name | What it does |
| :--- | :--- | :--- |
| `35=A` | **Logon** | Opens a session ("Hello, let's start trading!") |
| `35=0` | **Heartbeat** | Keeps the connection alive ("I'm still here") |
| `35=1` | **TestRequest** | Pings the other side to prove they are alive |
| `35=2` | **ResendRequest** | "I missed message #4—please replay it!" |
| `35=4` | **SequenceReset** | Skips or resets message sequence counters |
| `35=D` | **NewOrderSingle** | Places a new Buy or Sell order (Stocks or Futures) |
| `35=F` | **OrderCancelRequest** | Cancels an open order |
| `35=G` | **OrderCancelReplaceRequest** | Changes the quantity or price of an open order |
| `35=8` | **ExecutionReport** | Exchange reply: Accepted, Partially Filled, Filled, Canceled, or Rejected |
| `35=9` | **OrderCancelReject** | Exchange says "Too late or unknown order—can't cancel/replace" |

---

## What This Project Does

1. **Simulates Real FIX 4.4 & FIX 5.0 SP2 (`FIXT.1.1`) Sessions**:
   - Handles Logon, Heartbeats, TestRequests, Logout, and **real QuickFIX `SocketAcceptor` / `SocketInitiator` TCP sockets**.
2. **Routes Equity & Futures Orders**:
   - Supports **Equities** (`AAPL`, `MSFT`, `NVDA` — Market, Limit, Stop, IOC, FOK, Sell Short) and **Futures** (`ESZ6`, `CLF7`, `GCZ6` — requires contract maturity month tag `200` and exchange tag `207`).
3. **Validates Every Tag, Byte Length, and Checksum**:
   - Checks exact `BodyLength (9)`, mod-256 `CheckSum (10)`, conditional order fields, and validates against official QuickFIX XML dictionaries (`FIX44.xml`, `FIXT11.xml`, `FIX50SP2.xml`).
4. **Recovers From Dropped Messages (Sequence Recovery)**:
   - Detects gaps in `MsgSeqNum (34)`, sends `ResendRequest (35=2)`, replays orders with `PossDupFlag (43=Y)`, and skips admin messages with `SequenceReset-GapFill (35=4)`.
5. **Logs Everything to PostgreSQL**:
   - Saves every raw wire message, order, fill (`ExecutionReport`), sequence-recovery event, and test run into PostgreSQL tables (`sql/schema.sql`).
6. **Runs 56 Counterparty Certification Tests**:
   - One click (or one `pytest` command) runs 56 automated certification scenarios across 6 institutional suites.

---

## Try It Instantly (No Setup Needed)

Open the **Live Demo Website**:
**https://21cabbagee.github.io/fix-certification-engine/**

The GitHub Pages site runs a built-in browser FIX simulator so you can click **Logon (35=A)**, send **AAPL** or **ESZ6 Futures** orders, inject sequence gaps, inspect individual tags, and run all **56 certification cases** right from your browser.

---

## Run Locally With Real QuickFIX + PostgreSQL (Step-by-Step for Beginners)

### Step 1: Check Prerequisites
Make sure you have:
- **Python 3.11** (recommended because `quickfix` C++ bindings compile cleanly on 3.11)
- **PostgreSQL 14+** running locally (`pg_isready` should say `accepting connections`)
- **Git**

On macOS with Homebrew, you can install them in one command:
```bash
brew install python@3.11 postgresql@14
brew services start postgresql@14
```

### Step 2: Download the Project
```bash
git clone https://github.com/21cabbagee/fix-certification-engine.git
cd fix-certification-engine
```

### Step 3: Create a Virtual Environment & Install Packages
A virtual environment keeps this project's libraries isolated from the rest of your computer:
```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```
*(Note: `quickfix` compiles C++ code during `pip install`, so it takes ~45 seconds.)*

### Step 4: Create the PostgreSQL Database & Tables
```bash
createdb fix_cert_engine
psql -d fix_cert_engine -f sql/schema.sql
```
*(If your Postgres user/password requires a custom connection string, set `export FIX_CERT_PG_DSN="dbname=fix_cert_engine user=postgres password=yourpass host=localhost port=5432"`.)*

### Step 5: Run All Automated Tests (Including 56 Certification Suites)
```bash
pytest -v
```
You should see `3 passed`—which runs API checks, an interactive Equity order lifecycle against PostgreSQL, and all **56 counterparty certification cases** (including live QuickFIX TCP sockets).

### Step 6: Start the Local Live Demo Web App
```bash
python run_demo.py
```
Then open your browser to: **http://127.0.0.1:8000**

Now every click in the web UI talks directly to your local **FastAPI + QuickFIX C++ + PostgreSQL** backend!

---

## Project Folder Guide

```text
fix-certification-engine/
├── api/
│   └── app.py                     # FastAPI web server & REST endpoints
├── fix_engine/
│   ├── protocol.py                # FIX tag dictionaries, BodyLength (9) & CheckSum (10) builder/parser
│   ├── schema_validator.py        # Tag-value rules + QuickFIX XML DataDictionary validator
│   ├── sequence_recovery.py       # Gap detection, ResendRequest (35=2) & PossDupFlag (43=Y) replay
│   ├── order_router.py            # Equities & Futures order book + ExecutionReport (35=8) engine
│   ├── session_engine.py          # Session coordinator + real QuickFIX TCP SocketAcceptor/Initiator
│   ├── db.py                      # PostgreSQL audit repository
│   └── suites/
│       └── certification_suites.py # All 56 counterparty certification test cases
├── spec/
│   ├── FIX44.xml                  # Official FIX 4.4 QuickFIX DataDictionary
│   ├── FIXT11.xml                 # Official FIXT 1.1 transport dictionary
│   └── FIX50SP2.xml               # Official FIX 5.0 SP2 application dictionary
├── sql/
│   └── schema.sql                 # PostgreSQL tables for sessions, wire logs, orders & executions
├── tests/
│   └── test_end_to_end.py         # Pytest suite verifying API, 56 suites & PostgreSQL
├── web/
│   ├── index.html                 # Interactive web workbench UI
│   ├── styles.css                 # Adaptive dark/light theme styles
│   ├── app.js                     # UI controller (talks to FastAPI or Browser Demo runtime)
│   └── browser_fix_runtime.js     # Client-side FIX engine for GitHub Pages static hosting
├── run_demo.py                    # One-command launcher (`python run_demo.py`)
└── requirements.txt               # Python dependencies
```

---

## Troubleshooting (Common Beginner Questions)

- **`createdb: command not found` or Postgres refuses connection?**
  Make sure PostgreSQL is running: `brew services start postgresql@14` (macOS) or `sudo service postgresql start` (Linux), then run `pg_isready`.
- **`quickfix` fails to install on Python 3.13/3.14/3.15?**
  Use Python 3.11 (`python3.11 -m venv .venv`). QuickFIX's C++ SWIG bindings compile cleanly on Python 3.11.
- **`Address already in use` on port 8000?**
  Another server is already using port 8000. Run `.venv/bin/uvicorn api.app:app --port 8080` and open `http://127.0.0.1:8080`.
