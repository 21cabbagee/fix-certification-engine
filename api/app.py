"""FastAPI Backend for Institutional FIX 4.4 / 5.0 Session Simulator & Order-Routing Validator."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import quickfix as fix

from fix_engine.db import AuditRepository
from fix_engine.protocol import utc_timestamp
from fix_engine.schema_validator import FixSchemaValidator
from fix_engine.session_engine import FixCertificationEngine, run_quickfix_tcp_roundtrip
from fix_engine.suites import get_all_cases, run_certification_suites

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

repo = AuditRepository()
engine = FixCertificationEngine(repo=repo)
validator = FixSchemaValidator()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    repo.ensure_schema()
    if "LIVE_EQ_FIX44" not in engine.sessions:
        engine.create_or_get_session(
            session_id="LIVE_EQ_FIX44",
            begin_string="FIX.4.4",
            client_comp_id="INST_BUY_DESK",
            venue_comp_id="NASDAQ_SIM_44",
            counterparty_name="NASDAQ Equities FIX 4.4 Venue",
            heartbeat_int=30,
        )
    if "LIVE_FUT_FIX50" not in engine.sessions:
        engine.create_or_get_session(
            session_id="LIVE_FUT_FIX50",
            begin_string="FIXT.1.1",
            client_comp_id="CTA_DESK_01",
            venue_comp_id="CME_GLOBEX_50",
            counterparty_name="CME Globex FIX 5.0 SP2 Venue",
            default_appl_ver_id="9",
            heartbeat_int=30,
        )
    yield


app = FastAPI(
    title="FIX 4.4 / 5.0 Session Simulator & Order-Routing Validator",
    version="1.0.0",
    lifespan=lifespan,
)


# ------------------------------------------------------------------------------
# Request Models
# ------------------------------------------------------------------------------

class CreateSessionRequest(BaseModel):
    session_id: str = Field(..., min_length=2, max_length=64)
    begin_string: str = Field("FIX.4.4", pattern="^(FIX\\.4\\.4|FIXT\\.1\\.1)$")
    client_comp_id: str = "INST_BUY_DESK"
    venue_comp_id: str = "INST_EXCH_SIM"
    counterparty_name: str = "Institutional Venue"
    heartbeat_int: int = 30
    reset: bool = False


class AdminActionRequest(BaseModel):
    msg_type: str = Field(..., pattern="^(A|0|1|2|4|5|GAP)$")
    reset_seq_num: bool = False
    test_req_id: Optional[str] = None
    begin_seq_no: Optional[int] = None
    end_seq_no: Optional[int] = None
    new_seq_no: Optional[int] = None
    gap_fill: bool = True
    seq_override: Optional[int] = None


class OrderActionRequest(BaseModel):
    action: str = Field(..., pattern="^(D|F|G)$")
    cl_ord_id: str
    orig_cl_ord_id: Optional[str] = None
    asset_class: str = Field("EQUITY", pattern="^(EQUITY|FUTURES)$")
    symbol: str = "AAPL"
    side: str = "1"
    ord_type: str = "2"
    order_qty: float = 100
    price: Optional[float] = 192.50
    stop_px: Optional[float] = None
    time_in_force: str = "0"
    maturity_month_year: Optional[str] = None
    security_exchange: Optional[str] = None
    cfi_code: Optional[str] = None
    contract_multiplier: Optional[float] = None
    account: Optional[str] = None
    locate_reqd: Optional[str] = None


class FillRequest(BaseModel):
    cl_ord_id: str
    fill_qty: float = Field(..., gt=0)
    fill_px: float = Field(..., gt=0)


class RawMessageRequest(BaseModel):
    raw_fix: str


class ValidateMessageRequest(BaseModel):
    raw_fix: str
    strict_quickfix: bool = True


class RunSuitesRequest(BaseModel):
    suite_filter: Optional[str] = None
    counterparty_filter: Optional[str] = None
    protocol_filter: Optional[str] = None


class QuickFixTcpRequest(BaseModel):
    begin_string: str = Field("FIX.4.4", pattern="^(FIX\\.4\\.4|FIXT\\.1\\.1)$")
    symbol: str = "AAPL"
    asset_class: str = Field("EQUITY", pattern="^(EQUITY|FUTURES)$")
    order_qty: float = 100
    price: float = 192.50


# ------------------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------------------

@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "quickfix_loaded": True,
        "quickfix_module": fix.__name__,
        "postgres_connected": True,
        "audit_summary": repo.get_audit_summary(),
        "total_certification_cases": len(get_all_cases()),
    }


@app.get("/api/sessions")
def list_sessions() -> List[Dict[str, Any]]:
    return repo.list_sessions()


@app.post("/api/sessions")
def create_session(req: CreateSessionRequest) -> Dict[str, Any]:
    ctx = engine.create_or_get_session(
        session_id=req.session_id,
        begin_string=req.begin_string,
        client_comp_id=req.client_comp_id,
        venue_comp_id=req.venue_comp_id,
        counterparty_name=req.counterparty_name,
        heartbeat_int=req.heartbeat_int,
        reset=req.reset,
    )
    return {
        "session_id": ctx.session_id,
        "begin_string": ctx.begin_string,
        "status": ctx.status,
        "expected_in_seq": ctx.seq_mgr.expected_in_seq,
        "next_out_seq": ctx.seq_mgr.next_out_seq,
    }


def _ensure_session(session_id: str) -> None:
    if session_id not in engine.sessions:
        rows = [s for s in repo.list_sessions() if s["session_id"] == session_id]
        if not rows:
            raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
        row = rows[0]
        engine.create_or_get_session(
            session_id=row["session_id"],
            begin_string=row["begin_string"],
            client_comp_id=row["sender_comp_id"],
            venue_comp_id=row["target_comp_id"],
            counterparty_name=row["counterparty_name"],
            default_appl_ver_id=row.get("default_appl_ver_id"),
            heartbeat_int=row.get("heartbeat_int", 30),
        )


@app.post("/api/sessions/{session_id}/admin")
def session_admin(session_id: str, req: AdminActionRequest) -> Dict[str, Any]:
    _ensure_session(session_id)
    ctx = engine.sessions[session_id]

    if req.msg_type == "GAP":
        # Intentionally skip ahead by +3 sequence numbers to demonstrate ResendRequest (35=2)
        gap_seq = ctx.client_out_seq + 3
        ctx.client_out_seq = gap_seq + 1
        return engine.send_client_message(session_id, "0", [], seq_override=gap_seq)

    body: List[tuple[int, str]] = []
    if req.msg_type == "A":
        body = [(98, "0"), (108, str(ctx.heartbeat_int))]
        if req.reset_seq_num:
            body.append((141, "Y"))
        if ctx.begin_string == "FIXT.1.1":
            body.append((1137, ctx.default_appl_ver_id or "9"))
    elif req.msg_type == "1":
        body = [(112, req.test_req_id or f"TEST-{int(utc_timestamp()[-3:])}")]
    elif req.msg_type == "2":
        body = [(7, str(req.begin_seq_no or 1)), (16, str(req.end_seq_no or 0))]
    elif req.msg_type == "4":
        body = [(123, "Y" if req.gap_fill else "N"), (36, str(req.new_seq_no or ctx.seq_mgr.expected_in_seq + 1))]
    elif req.msg_type == "5":
        body = [(58, "Interactive session logout")]

    return engine.send_client_message(session_id, req.msg_type, body, seq_override=req.seq_override)


@app.post("/api/sessions/{session_id}/order")
def session_order(session_id: str, req: OrderActionRequest) -> Dict[str, Any]:
    _ensure_session(session_id)
    ts = utc_timestamp()
    qty_str = str(int(req.order_qty)) if float(req.order_qty).is_integer() else str(req.order_qty)
    body: List[tuple[int, str]] = []

    if req.action == "D":
        body.extend(
            [
                (11, req.cl_ord_id),
                (21, "1"),
                (55, req.symbol),
                (54, req.side),
                (60, ts),
                (38, qty_str),
                (40, req.ord_type),
                (59, req.time_in_force),
            ]
        )
        if req.price is not None and req.ord_type in ("2", "4"):
            body.append((44, str(req.price)))
        if req.stop_px is not None and req.ord_type in ("3", "4"):
            body.append((99, str(req.stop_px)))
        if req.account:
            body.append((1, req.account))
        if req.side == "5":
            body.append((114, req.locate_reqd or "N"))
        if req.asset_class == "FUTURES":
            body.append((167, "FUT"))
            if req.maturity_month_year:
                body.append((200, req.maturity_month_year))
            if req.security_exchange:
                body.append((207, req.security_exchange))
            if req.cfi_code:
                body.append((461, req.cfi_code))
            if req.contract_multiplier:
                body.append((231, str(req.contract_multiplier)))
        else:
            body.append((167, "CS"))
            if req.security_exchange:
                body.append((207, req.security_exchange))
    elif req.action == "F":
        if not req.orig_cl_ord_id:
            raise HTTPException(status_code=400, detail="orig_cl_ord_id is required for Cancel (35=F)")
        body.extend(
            [
                (41, req.orig_cl_ord_id),
                (11, req.cl_ord_id),
                (55, req.symbol),
                (54, req.side),
                (38, qty_str),
                (60, ts),
            ]
        )
    elif req.action == "G":
        if not req.orig_cl_ord_id:
            raise HTTPException(status_code=400, detail="orig_cl_ord_id is required for Cancel/Replace (35=G)")
        body.extend(
            [
                (41, req.orig_cl_ord_id),
                (11, req.cl_ord_id),
                (21, "1"),
                (55, req.symbol),
                (54, req.side),
                (60, ts),
                (38, qty_str),
                (40, req.ord_type),
            ]
        )
        if req.price is not None and req.ord_type in ("2", "4"):
            body.append((44, str(req.price)))
        if req.asset_class == "FUTURES":
            body.append((167, "FUT"))
            if req.maturity_month_year:
                body.append((200, req.maturity_month_year))
            if req.security_exchange:
                body.append((207, req.security_exchange))

    return engine.send_client_message(session_id, req.action, body)


@app.post("/api/sessions/{session_id}/fill")
def session_fill(session_id: str, req: FillRequest) -> Dict[str, Any]:
    _ensure_session(session_id)
    try:
        return engine.trigger_venue_fill(session_id, req.cl_ord_id, req.fill_qty, req.fill_px)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/sessions/{session_id}/raw")
def session_raw(session_id: str, req: RawMessageRequest) -> Dict[str, Any]:
    _ensure_session(session_id)
    return engine.process_inbound_raw(session_id, req.raw_fix)


@app.post("/api/validate")
def validate_raw_message(req: ValidateMessageRequest) -> Dict[str, Any]:
    return validator.validate(req.raw_fix, strict_quickfix=req.strict_quickfix).to_dict()


@app.post("/api/quickfix/tcp-roundtrip")
def quickfix_tcp(req: QuickFixTcpRequest) -> Dict[str, Any]:
    sid = f"QF_LIVE_{'50' if req.begin_string == 'FIXT.1.1' else '44'}"
    tags = [
        (11, f"QF-LIVE-{int(utc_timestamp()[-3:])}"),
        (55, req.symbol),
        (54, "1"),
        (38, str(int(req.order_qty)) if float(req.order_qty).is_integer() else str(req.order_qty)),
        (40, "2"),
        (44, str(req.price)),
        (59, "0"),
        (167, "FUT" if req.asset_class == "FUTURES" else "CS"),
    ]
    if req.asset_class == "FUTURES":
        tags.extend([(200, "202612"), (207, "CME"), (461, "FXXXXS")])
    return run_quickfix_tcp_roundtrip(
        cert_engine=engine,
        session_id=sid,
        begin_string=req.begin_string,
        order_tags=tags,
    )


@app.get("/api/suites")
def list_suites() -> Dict[str, Any]:
    cases = get_all_cases()
    return {
        "total_cases": len(cases),
        "cases": [
            {
                "case_id": c.case_id,
                "suite_name": c.suite_name,
                "counterparty": c.counterparty,
                "protocol": c.protocol,
                "asset_class": c.asset_class,
                "title": c.title,
            }
            for c in cases
        ],
    }


@app.post("/api/suites/run")
def execute_suites(req: RunSuitesRequest) -> Dict[str, Any]:
    return run_certification_suites(
        repo=repo,
        suite_filter=req.suite_filter,
        counterparty_filter=req.counterparty_filter,
        protocol_filter=req.protocol_filter,
        triggered_by="WEB_WORKBENCH",
    )


@app.get("/api/audit/summary")
def audit_summary() -> Dict[str, Any]:
    return repo.get_audit_summary()


@app.get("/api/audit/messages")
def audit_messages(session_id: Optional[str] = None, msg_type: Optional[str] = None, limit: int = 80) -> List[Dict[str, Any]]:
    return repo.list_messages(session_id=session_id, msg_type=msg_type, limit=limit)


@app.get("/api/audit/orders")
def audit_orders(session_id: Optional[str] = None, asset_class: Optional[str] = None, limit: int = 80) -> List[Dict[str, Any]]:
    return repo.list_orders(session_id=session_id, asset_class=asset_class, limit=limit)


@app.get("/api/audit/executions")
def audit_executions(session_id: Optional[str] = None, limit: int = 80) -> List[Dict[str, Any]]:
    return repo.list_executions(session_id=session_id, limit=limit)


@app.get("/api/audit/sequence-events")
def audit_sequence_events(session_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
    return repo.list_sequence_events(session_id=session_id, limit=limit)


@app.get("/api/audit/runs")
def audit_runs(limit: int = 20) -> List[Dict[str, Any]]:
    return repo.list_certification_runs(limit=limit)


@app.get("/api/audit/runs/{run_id}")
def audit_run_detail(run_id: str) -> List[Dict[str, Any]]:
    return repo.get_certification_run_cases(run_id)


if WEB_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web_root")
