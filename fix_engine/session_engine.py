"""Unified FIX 4.4 / 5.0 Session Simulator & Real QuickFIX TCP Acceptor/Initiator Runtime."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import socket
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import quickfix as fix

from .db import AuditRepository
from .order_router import OrderRoutingEngine
from .protocol import ADMIN_MSG_TYPES, build_fix_message, parse_fix_message, to_display_wire, utc_timestamp
from .schema_validator import FixSchemaValidator
from .sequence_recovery import SequenceRecoveryManager

SPEC_DIR = Path(__file__).resolve().parent.parent / "spec"


@dataclass
class SessionContext:
    session_id: str
    begin_string: str  # 'FIX.4.4' or 'FIXT.1.1'
    default_appl_ver_id: Optional[str]  # None or '9'
    client_comp_id: str  # SenderCompID from client perspective
    venue_comp_id: str   # TargetCompID (exchange/venue simulator)
    counterparty_name: str
    heartbeat_int: int = 30
    status: str = "DISCONNECTED"
    seq_mgr: SequenceRecoveryManager = field(default_factory=SequenceRecoveryManager)
    client_out_seq: int = 1
    client_outbound_store: Dict[int, Tuple[str, str, List[Tuple[int, str]], Optional[str]]] = field(default_factory=dict)


class FixCertificationEngine:
    """Orchestrates FIX 4.4 / 5.0 sessions, wire validation, sequence recovery, order routing, and PostgreSQL audit."""

    def __init__(self, repo: Optional[AuditRepository] = None) -> None:
        self.repo = repo
        self.validator = FixSchemaValidator()
        self.router = OrderRoutingEngine(repo=repo)
        self.sessions: Dict[str, SessionContext] = {}

    def create_or_get_session(
        self,
        session_id: str,
        begin_string: str = "FIX.4.4",
        client_comp_id: str = "BUY_SIDE_SIM",
        venue_comp_id: str = "INST_EXCH_SIM",
        counterparty_name: str = "Institutional Equity & Futures Venue",
        default_appl_ver_id: Optional[str] = None,
        heartbeat_int: int = 30,
        reset: bool = False,
    ) -> SessionContext:
        if reset:
            self.sessions.pop(session_id, None)
            self.router.reset_session(session_id)
            if self.repo is not None:
                self.repo.reset_session_data(session_id)

        if session_id not in self.sessions:
            appl_ver = default_appl_ver_id if default_appl_ver_id is not None else ("9" if begin_string == "FIXT.1.1" else None)
            ctx = SessionContext(
                session_id=session_id,
                begin_string=begin_string,
                default_appl_ver_id=appl_ver,
                client_comp_id=client_comp_id,
                venue_comp_id=venue_comp_id,
                counterparty_name=counterparty_name,
                heartbeat_int=heartbeat_int,
            )
            self.sessions[session_id] = ctx
            if self.repo is not None:
                self.repo.upsert_session(
                    session_id=session_id,
                    begin_string=begin_string,
                    sender_comp_id=client_comp_id,
                    target_comp_id=venue_comp_id,
                    counterparty_name=counterparty_name,
                    default_appl_ver_id=appl_ver,
                    in_seq_num=ctx.seq_mgr.expected_in_seq,
                    out_seq_num=ctx.seq_mgr.next_out_seq,
                    heartbeat_int=heartbeat_int,
                    status=ctx.status,
                )
        return self.sessions[session_id]

    def _log_wire(
        self,
        ctx: SessionContext,
        direction: str,
        raw_soh: str,
        latency_us: int = 0,
        strict_quickfix: bool = True,
    ) -> Dict[str, Any]:
        parsed = parse_fix_message(raw_soh)
        val = self.validator.validate(raw_soh, strict_quickfix=strict_quickfix)
        parsed_tags_dict = {f"{f.tag} ({f.name})": f.value for f in val.fields}
        if self.repo is not None:
            self.repo.log_fix_message(
                session_id=ctx.session_id,
                direction=direction,
                begin_string=parsed.begin_string or ctx.begin_string,
                msg_type=parsed.msg_type or "?",
                msg_type_name=parsed.msg_type_name,
                msg_seq_num=parsed.msg_seq_num or 0,
                poss_dup_flag=(parsed.tag_map.get(43) == "Y"),
                sender_comp_id=parsed.tag_map.get(49, ""),
                target_comp_id=parsed.tag_map.get(56, ""),
                sending_time=parsed.tag_map.get(52),
                raw_fix=to_display_wire(parsed.raw_soh),
                wire_hex=parsed.raw_soh.encode("ascii", errors="replace").hex(),
                parsed_tags=parsed_tags_dict,
                validation_valid=val.valid,
                validation_errors=[vars(e) for e in val.errors],
                latency_us=latency_us,
            )
        return {
            "direction": direction,
            "msg_type": parsed.msg_type,
            "msg_type_name": parsed.msg_type_name,
            "msg_seq_num": parsed.msg_seq_num,
            "raw_pipe": parsed.raw_pipe,
            "validation": val.to_dict(),
        }

    def _emit_venue_message(
        self,
        ctx: SessionContext,
        msg_type: str,
        body_tags: List[Tuple[int, str]],
        seq_override: Optional[int] = None,
        poss_dup_flag: Optional[str] = None,
        orig_sending_time: Optional[str] = None,
    ) -> Dict[str, Any]:
        seq = seq_override if seq_override is not None else ctx.seq_mgr.allocate_out_seq()
        ts = utc_timestamp()
        raw = build_fix_message(
            begin_string=ctx.begin_string,
            msg_type=msg_type,
            sender_comp_id=ctx.venue_comp_id,
            target_comp_id=ctx.client_comp_id,
            msg_seq_num=seq,
            body_tags=body_tags,
            sending_time=ts,
            poss_dup_flag=poss_dup_flag,
            orig_sending_time=orig_sending_time,
            appl_ver_id=ctx.default_appl_ver_id,
        )
        if seq_override is None:
            ctx.seq_mgr.store_outbound(
                seq_num=seq,
                msg_type=msg_type,
                sending_time=ts,
                raw_soh=raw,
                body_tags=body_tags,
                begin_string=ctx.begin_string,
                sender_comp_id=ctx.venue_comp_id,
                target_comp_id=ctx.client_comp_id,
                appl_ver_id=ctx.default_appl_ver_id,
            )
        if self.repo is not None:
            self.repo.update_session_state(
                ctx.session_id,
                in_seq_num=ctx.seq_mgr.expected_in_seq,
                out_seq_num=ctx.seq_mgr.next_out_seq,
                status=ctx.status,
                mark_logon=(msg_type == "A"),
                mark_heartbeat=(msg_type == "0"),
            )
        return self._log_wire(ctx, "OUTBOUND", raw)

    def send_client_message(
        self,
        session_id: str,
        msg_type: str,
        body_tags: List[Tuple[int, str]],
        seq_override: Optional[int] = None,
        poss_dup_flag: Optional[str] = None,
        orig_sending_time: Optional[str] = None,
        raw_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Build a client message (or accept raw malformed wire) and process it through the Venue Simulator."""
        ctx = self.sessions[session_id]
        if raw_override is not None:
            raw_in = raw_override
        else:
            if msg_type == "A" and any(t == 141 and v == "Y" for t, v in body_tags):
                ctx.client_out_seq = 1
            seq = seq_override if seq_override is not None else ctx.client_out_seq
            if seq_override is None:
                ctx.client_out_seq += 1
            ts = utc_timestamp()
            raw_in = build_fix_message(
                begin_string=ctx.begin_string,
                msg_type=msg_type,
                sender_comp_id=ctx.client_comp_id,
                target_comp_id=ctx.venue_comp_id,
                msg_seq_num=seq,
                body_tags=body_tags,
                sending_time=ts,
                poss_dup_flag=poss_dup_flag,
                orig_sending_time=orig_sending_time,
                appl_ver_id=ctx.default_appl_ver_id,
            )
            if seq_override is None:
                ctx.client_outbound_store[seq] = (msg_type, ts, body_tags, ctx.default_appl_ver_id)

        return self.process_inbound_raw(session_id, raw_in)

    def process_inbound_raw(self, session_id: str, raw_fix: str) -> Dict[str, Any]:
        """Validate wire/schema, verify session identity & sequences, route orders, and log to PostgreSQL."""
        start_ns = time.perf_counter_ns()
        ctx = self.sessions[session_id]
        parsed = parse_fix_message(raw_fix)
        inbound_log = self._log_wire(ctx, "INBOUND", parsed.raw_soh)
        outbound_logs: List[Dict[str, Any]] = []

        # 1. Schema / wire validation reject (35=3)
        val_errors = inbound_log["validation"]["errors"]
        if not inbound_log["validation"]["valid"]:
            first_err = val_errors[0]
            ref_seq = str(parsed.msg_seq_num or 1)
            rej_body: List[Tuple[int, str]] = [
                (45, ref_seq),
                (372, parsed.msg_type or "?"),
                (373, str(first_err.get("reject_reason") or 5)),
                (58, first_err["message"][:180]),
            ]
            if first_err.get("tag"):
                rej_body.append((371, str(first_err["tag"])))
            # Advance expected seq if sequence matched (so session stays synchronized on 35=3)
            if parsed.msg_seq_num == ctx.seq_mgr.expected_in_seq:
                ctx.seq_mgr.expected_in_seq += 1
            outbound_logs.append(self._emit_venue_message(ctx, "3", rej_body))
            elapsed_us = (time.perf_counter_ns() - start_ns) // 1000
            return {
                "inbound": inbound_log,
                "outbound": outbound_logs,
                "session_status": ctx.status,
                "expected_in_seq": ctx.seq_mgr.expected_in_seq,
                "next_out_seq": ctx.seq_mgr.next_out_seq,
                "latency_us": elapsed_us,
            }

        # 2. CompID check
        if (
            parsed.tag_map.get(49) != ctx.client_comp_id
            or parsed.tag_map.get(56) != ctx.venue_comp_id
        ):
            ctx.status = "LOGGED_OUT"
            outbound_logs.append(
                self._emit_venue_message(
                    ctx,
                    "5",
                    [(58, f"Invalid Sender/Target CompID ({parsed.tag_map.get(49)}->{parsed.tag_map.get(56)})")],
                )
            )
            return {
                "inbound": inbound_log,
                "outbound": outbound_logs,
                "session_status": ctx.status,
                "expected_in_seq": ctx.seq_mgr.expected_in_seq,
                "next_out_seq": ctx.seq_mgr.next_out_seq,
                "latency_us": (time.perf_counter_ns() - start_ns) // 1000,
            }

        # 3. Sequence number state machine
        seq_outcome = ctx.seq_mgr.evaluate_inbound(parsed)
        if seq_outcome.action == "GAP_DETECTED":
            if self.repo is not None:
                self.repo.log_sequence_event(
                    ctx.session_id,
                    "GAP_DETECTED",
                    seq_outcome.expected_seq,
                    seq_outcome.received_seq,
                    seq_outcome.resend_begin,
                    seq_outcome.resend_end,
                    seq_outcome.details,
                )
            outbound_logs.append(
                self._emit_venue_message(
                    ctx,
                    "2",
                    [(7, str(seq_outcome.resend_begin)), (16, str(seq_outcome.resend_end))],
                )
            )
            return {
                "inbound": inbound_log,
                "outbound": outbound_logs,
                "sequence_outcome": vars(seq_outcome),
                "session_status": ctx.status,
                "expected_in_seq": ctx.seq_mgr.expected_in_seq,
                "next_out_seq": ctx.seq_mgr.next_out_seq,
                "latency_us": (time.perf_counter_ns() - start_ns) // 1000,
            }

        if seq_outcome.action == "STALE_REJECT_LOGOUT":
            if self.repo is not None:
                self.repo.log_sequence_event(
                    ctx.session_id,
                    "STALE_SEQ_REJECTED",
                    seq_outcome.expected_seq,
                    seq_outcome.received_seq,
                    details=seq_outcome.details,
                )
            ctx.status = "LOGGED_OUT"
            outbound_logs.append(self._emit_venue_message(ctx, "5", [(58, seq_outcome.details)]))
            return {
                "inbound": inbound_log,
                "outbound": outbound_logs,
                "sequence_outcome": vars(seq_outcome),
                "session_status": ctx.status,
                "expected_in_seq": ctx.seq_mgr.expected_in_seq,
                "next_out_seq": ctx.seq_mgr.next_out_seq,
                "latency_us": (time.perf_counter_ns() - start_ns) // 1000,
            }

        if seq_outcome.action == "DUPLICATE_IGNORED":
            if self.repo is not None:
                self.repo.log_sequence_event(
                    ctx.session_id,
                    "POSS_DUP_REPLAYED",
                    seq_outcome.expected_seq,
                    seq_outcome.received_seq,
                    details=seq_outcome.details,
                )
            return {
                "inbound": inbound_log,
                "outbound": outbound_logs,
                "sequence_outcome": vars(seq_outcome),
                "session_status": ctx.status,
                "expected_in_seq": ctx.seq_mgr.expected_in_seq,
                "next_out_seq": ctx.seq_mgr.next_out_seq,
                "latency_us": (time.perf_counter_ns() - start_ns) // 1000,
            }

        if seq_outcome.action in ("GAP_FILL_APPLIED", "RESET_APPLIED"):
            if self.repo is not None:
                self.repo.log_sequence_event(
                    ctx.session_id,
                    seq_outcome.action,
                    seq_outcome.expected_seq,
                    seq_outcome.received_seq,
                    details=seq_outcome.details,
                )
            if self.repo is not None:
                self.repo.update_session_state(
                    ctx.session_id,
                    in_seq_num=ctx.seq_mgr.expected_in_seq,
                    out_seq_num=ctx.seq_mgr.next_out_seq,
                )
            return {
                "inbound": inbound_log,
                "outbound": outbound_logs,
                "sequence_outcome": vars(seq_outcome),
                "session_status": ctx.status,
                "expected_in_seq": ctx.seq_mgr.expected_in_seq,
                "next_out_seq": ctx.seq_mgr.next_out_seq,
                "latency_us": (time.perf_counter_ns() - start_ns) // 1000,
            }

        # 4. Dispatch in-sequence Admin / Application messages
        msg_type = parsed.msg_type

        if msg_type == "A":  # Logon
            if parsed.tag_map.get(141) == "Y":
                ctx.seq_mgr.next_out_seq = 1
                ctx.seq_mgr.outbound_store.clear()
            ctx.heartbeat_int = int(parsed.tag_map.get(108, "30"))
            ctx.status = "ACTIVE"
            ack_tags: List[Tuple[int, str]] = [
                (98, parsed.tag_map.get(98, "0")),
                (108, str(ctx.heartbeat_int)),
            ]
            if parsed.tag_map.get(141) == "Y":
                ack_tags.append((141, "Y"))
            if ctx.begin_string == "FIXT.1.1":
                ack_tags.append((1137, ctx.default_appl_ver_id or "9"))
            if 789 in parsed.tag_map:
                ack_tags.append((789, str(ctx.seq_mgr.expected_in_seq)))
            outbound_logs.append(self._emit_venue_message(ctx, "A", ack_tags))

        elif msg_type == "0":  # Heartbeat
            if self.repo is not None:
                self.repo.update_session_state(
                    ctx.session_id,
                    in_seq_num=ctx.seq_mgr.expected_in_seq,
                    mark_heartbeat=True,
                )

        elif msg_type == "1":  # TestRequest -> reply with Heartbeat carrying TestReqID (112)
            req_id = parsed.tag_map.get(112, "")
            outbound_logs.append(self._emit_venue_message(ctx, "0", [(112, req_id)]))

        elif msg_type == "2":  # ResendRequest -> replay stored outbound messages
            begin_no = int(parsed.tag_map.get(7, "1"))
            end_no = int(parsed.tag_map.get(16, "0"))
            replayed_raws = ctx.seq_mgr.build_resend_replay(
                begin_no,
                end_no,
                ctx.begin_string,
                ctx.venue_comp_id,
                ctx.client_comp_id,
                ctx.default_appl_ver_id,
            )
            if self.repo is not None:
                self.repo.log_sequence_event(
                    ctx.session_id,
                    "RESEND_REPLAY_SENT",
                    ctx.seq_mgr.expected_in_seq,
                    parsed.msg_seq_num or 0,
                    begin_no,
                    end_no,
                    f"Replayed {len(replayed_raws)} messages with PossDupFlag=Y / GapFill",
                )
            for raw_r in replayed_raws:
                outbound_logs.append(self._log_wire(ctx, "OUTBOUND", raw_r))

        elif msg_type == "5":  # Logout
            ctx.status = "LOGGED_OUT"
            outbound_logs.append(self._emit_venue_message(ctx, "5", [(58, "Logout acknowledged")]))

        elif msg_type in ("D", "F", "G"):
            if ctx.status != "ACTIVE":
                outbound_logs.append(
                    self._emit_venue_message(
                        ctx,
                        "j",
                        [
                            (45, str(parsed.msg_seq_num or 1)),
                            (372, msg_type),
                            (379, parsed.tag_map.get(11, "")),
                            (380, "4"),
                            (58, "Session not logged on (send Logon 35=A first)"),
                        ],
                    )
                )
            else:
                def alloc_and_store():
                    return ctx.seq_mgr.allocate_out_seq()

                if msg_type == "D":
                    resps = self.router.handle_new_order_single(
                        ctx.session_id,
                        parsed,
                        alloc_and_store,
                        ctx.venue_comp_id,
                        ctx.client_comp_id,
                        ctx.default_appl_ver_id,
                    )
                elif msg_type == "F":
                    resps = self.router.handle_cancel_request(
                        ctx.session_id,
                        parsed,
                        alloc_and_store,
                        ctx.venue_comp_id,
                        ctx.client_comp_id,
                        ctx.default_appl_ver_id,
                    )
                else:
                    resps = self.router.handle_cancel_replace_request(
                        ctx.session_id,
                        parsed,
                        alloc_and_store,
                        ctx.venue_comp_id,
                        ctx.client_comp_id,
                        ctx.default_appl_ver_id,
                    )

                for r_type, r_body, r_raw in resps:
                    r_parsed = parse_fix_message(r_raw)
                    ctx.seq_mgr.store_outbound(
                        seq_num=r_parsed.msg_seq_num or 0,
                        msg_type=r_type,
                        sending_time=r_parsed.tag_map.get(52, utc_timestamp()),
                        raw_soh=r_raw,
                        body_tags=r_body,
                        begin_string=ctx.begin_string,
                        sender_comp_id=ctx.venue_comp_id,
                        target_comp_id=ctx.client_comp_id,
                        appl_ver_id=ctx.default_appl_ver_id,
                    )
                    outbound_logs.append(self._log_wire(ctx, "OUTBOUND", r_raw))

                if self.repo is not None:
                    self.repo.update_session_state(
                        ctx.session_id,
                        in_seq_num=ctx.seq_mgr.expected_in_seq,
                        out_seq_num=ctx.seq_mgr.next_out_seq,
                    )
        else:
            outbound_logs.append(
                self._emit_venue_message(
                    ctx,
                    "j",
                    [
                        (45, str(parsed.msg_seq_num or 1)),
                        (372, msg_type),
                        (380, "3"),
                        (58, f"Unsupported application MsgType={msg_type}"),
                    ],
                )
            )

        elapsed_us = (time.perf_counter_ns() - start_ns) // 1000
        return {
            "inbound": inbound_log,
            "outbound": outbound_logs,
            "sequence_outcome": vars(seq_outcome),
            "session_status": ctx.status,
            "expected_in_seq": ctx.seq_mgr.expected_in_seq,
            "next_out_seq": ctx.seq_mgr.next_out_seq,
            "latency_us": elapsed_us,
        }

    def trigger_venue_fill(self, session_id: str, cl_ord_id: str, fill_qty: float, fill_px: float) -> Dict[str, Any]:
        ctx = self.sessions[session_id]
        r_type, r_body, r_raw = self.router.simulate_fill(
            session_id=session_id,
            cl_ord_id=cl_ord_id,
            fill_qty=fill_qty,
            fill_px=fill_px,
            begin_string=ctx.begin_string,
            out_seq_allocator=ctx.seq_mgr.allocate_out_seq,
            venue_sender=ctx.venue_comp_id,
            client_target=ctx.client_comp_id,
            appl_ver_id=ctx.default_appl_ver_id,
        )
        r_parsed = parse_fix_message(r_raw)
        ctx.seq_mgr.store_outbound(
            seq_num=r_parsed.msg_seq_num or 0,
            msg_type=r_type,
            sending_time=r_parsed.tag_map.get(52, utc_timestamp()),
            raw_soh=r_raw,
            body_tags=r_body,
            begin_string=ctx.begin_string,
            sender_comp_id=ctx.venue_comp_id,
            target_comp_id=ctx.client_comp_id,
            appl_ver_id=ctx.default_appl_ver_id,
        )
        if self.repo is not None:
            self.repo.update_session_state(
                ctx.session_id,
                out_seq_num=ctx.seq_mgr.next_out_seq,
            )
        return self._log_wire(ctx, "OUTBOUND", r_raw)


# ==============================================================================
# Real QuickFIX TCP SocketAcceptor & SocketInitiator Runtime (FIX 4.4 & 5.0 SP2)
# ==============================================================================

class _QuickFixAcceptorApp(fix.Application):
    """Real QuickFIX SocketAcceptor application acting as institutional matching venue."""

    def __init__(self, cert_engine: FixCertificationEngine, session_id: str) -> None:
        super().__init__()
        self.cert_engine = cert_engine
        self.cert_session_id = session_id
        self.logged_on = threading.Event()
        self.received_app_messages: List[str] = []

    def onCreate(self, sessionID) -> None:
        pass

    def onLogon(self, sessionID) -> None:
        self.logged_on.set()

    def onLogout(self, sessionID) -> None:
        pass

    def toAdmin(self, message, sessionID) -> None:
        pass

    def fromAdmin(self, message, sessionID) -> None:
        try:
            raw = message.toString()
            parsed = parse_fix_message(raw)
            if parsed.msg_type == "A":
                self.cert_engine.process_inbound_raw(self.cert_session_id, raw)
        except Exception as exc:
            print(f"[QuickFIX Acceptor fromAdmin error]: {exc}")

    def toApp(self, message, sessionID) -> None:
        pass

    def fromApp(self, message, sessionID) -> None:
        try:
            raw = message.toString()
            self.received_app_messages.append(raw)
            parsed = parse_fix_message(raw)
            if parsed.msg_type in ("D", "F", "G"):
                res = self.cert_engine.process_inbound_raw(self.cert_session_id, raw)
                for out_msg in res["outbound"]:
                    out_parsed = parse_fix_message(out_msg["raw_pipe"])
                    qf_reply = fix.Message()
                    qf_reply.getHeader().setField(fix.BeginString(out_parsed.begin_string))
                    qf_reply.getHeader().setField(fix.MsgType(out_parsed.msg_type))
                    header_only = {8, 9, 10, 34, 35, 49, 52, 56, 1128}
                    for f in out_parsed.fields:
                        if f.tag not in header_only:
                            qf_reply.setField(f.tag, f.value)
                    fix.Session.sendToTarget(qf_reply, sessionID)
        except Exception as exc:
            print(f"[QuickFIX Acceptor fromApp error]: {exc}")


class _QuickFixInitiatorApp(fix.Application):
    """Real QuickFIX SocketInitiator application acting as buy-side order router."""

    def __init__(self) -> None:
        super().__init__()
        self.session_id = None
        self.logged_on = threading.Event()
        self.execution_reports: List[str] = []
        self.report_event = threading.Event()

    def onCreate(self, sessionID) -> None:
        self.session_id = sessionID

    def onLogon(self, sessionID) -> None:
        self.logged_on.set()

    def onLogout(self, sessionID) -> None:
        pass

    def toAdmin(self, message, sessionID) -> None:
        pass

    def fromAdmin(self, message, sessionID) -> None:
        pass

    def toApp(self, message, sessionID) -> None:
        pass

    def fromApp(self, message, sessionID) -> None:
        self.execution_reports.append(message.toString())
        self.report_event.set()


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run_quickfix_tcp_roundtrip(
    cert_engine: FixCertificationEngine,
    session_id: str,
    begin_string: str = "FIX.4.4",
    client_comp_id: str = "QF_BUY_SIDE",
    venue_comp_id: str = "QF_EXCH_SIM",
    order_tags: Optional[List[Tuple[int, str]]] = None,
) -> Dict[str, Any]:
    """Spin up a real QuickFIX SocketAcceptor & SocketInitiator over TCP, logon, route an order, and receive 35=8."""
    port = _free_tcp_port()
    cert_engine.create_or_get_session(
        session_id=session_id,
        begin_string=begin_string,
        client_comp_id=client_comp_id,
        venue_comp_id=venue_comp_id,
        counterparty_name=f"QuickFIX Live TCP ({begin_string})",
        reset=True,
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        dd_section = (
            f"UseDataDictionary=Y\nDataDictionary={SPEC_DIR / 'FIX44.xml'}\n"
            if begin_string == "FIX.4.4"
            else (
                f"UseDataDictionary=Y\nDefaultApplVerID=FIX.5.0SP2\n"
                f"TransportDataDictionary={SPEC_DIR / 'FIXT11.xml'}\n"
                f"AppDataDictionary={SPEC_DIR / 'FIX50SP2.xml'}\n"
            )
        )
        acceptor_cfg = f"""[DEFAULT]
ConnectionType=acceptor
SocketAcceptPort={port}
StartTime=00:00:00
EndTime=23:59:59
ResetOnLogon=Y
FileStorePath={tmpdir}/acc_store
FileLogPath={tmpdir}/acc_log
{dd_section}
[SESSION]
BeginString={begin_string}
SenderCompID={venue_comp_id}
TargetCompID={client_comp_id}
"""
        initiator_cfg = f"""[DEFAULT]
ConnectionType=initiator
SocketConnectHost=127.0.0.1
SocketConnectPort={port}
StartTime=00:00:00
EndTime=23:59:59
HeartBtInt=30
ReconnectInterval=1
ResetOnLogon=Y
FileStorePath={tmpdir}/ini_store
FileLogPath={tmpdir}/ini_log
{dd_section}
[SESSION]
BeginString={begin_string}
SenderCompID={client_comp_id}
TargetCompID={venue_comp_id}
"""
        acc_path = Path(tmpdir) / "acceptor.cfg"
        ini_path = Path(tmpdir) / "initiator.cfg"
        acc_path.write_text(acceptor_cfg)
        ini_path.write_text(initiator_cfg)

        acc_settings = fix.SessionSettings(str(acc_path))
        ini_settings = fix.SessionSettings(str(ini_path))
        acc_app = _QuickFixAcceptorApp(cert_engine, session_id)
        ini_app = _QuickFixInitiatorApp()

        acc_store = fix.MemoryStoreFactory()
        ini_store = fix.MemoryStoreFactory()
        acc_log = fix.ScreenLogFactory(acc_settings) if False else fix.FileLogFactory(acc_settings)
        ini_log = fix.FileLogFactory(ini_settings)

        acceptor = fix.SocketAcceptor(acc_app, acc_store, acc_settings, acc_log)
        initiator = fix.SocketInitiator(ini_app, ini_store, ini_settings, ini_log)

        acceptor.start()
        initiator.start()
        try:
            if not ini_app.logged_on.wait(timeout=5.0):
                raise TimeoutError("QuickFIX SocketInitiator failed to complete TCP Logon within 5s")

            # Mark cert_engine session active for the live TCP Logon
            cert_engine.sessions[session_id].status = "ACTIVE"

            tags = order_tags or [
                (11, f"QF-{int(time.time()*1000)}"),
                (55, "AAPL"),
                (54, "1"),
                (38, "100"),
                (40, "2"),
                (44, "192.50"),
                (59, "0"),
                (167, "CS"),
            ]
            msg = fix.Message()
            msg.getHeader().setField(fix.BeginString(begin_string))
            msg.getHeader().setField(fix.MsgType("D"))
            for t, v in tags:
                msg.setField(t, v)
            msg.setField(60, utc_timestamp())
            if 21 not in dict(tags):
                msg.setField(21, "1")

            fix.Session.sendToTarget(msg, ini_app.session_id)
            if not ini_app.report_event.wait(timeout=5.0):
                raise TimeoutError("Did not receive ExecutionReport (35=8) over QuickFIX TCP socket")
            time.sleep(0.08)  # allow any additional fills to arrive

            return {
                "port": port,
                "begin_string": begin_string,
                "logged_on": True,
                "acceptor_received": [to_display_wire(m) for m in acc_app.received_app_messages],
                "initiator_execution_reports": [to_display_wire(m) for m in ini_app.execution_reports],
            }
        finally:
            initiator.stop()
            acceptor.stop()
