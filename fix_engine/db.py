"""PostgreSQL trade-audit & certification persistence layer."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
import psycopg2
from psycopg2.extras import Json, RealDictCursor

DEFAULT_DSN = os.environ.get(
    "FIX_CERT_PG_DSN",
    "dbname=fix_cert_engine host=localhost port=5432",
)


class AuditRepository:
    """Thread-safe PostgreSQL repository for FIX sessions, wire logs, orders, executions, and cert runs."""

    def __init__(self, dsn: Optional[str] = None) -> None:
        self.dsn = dsn or DEFAULT_DSN

    @contextmanager
    def connect(self) -> Iterator[psycopg2.extensions.connection]:
        conn = psycopg2.connect(self.dsn)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def ensure_schema(self) -> None:
        schema_path = Path(__file__).resolve().parent.parent / "sql" / "schema.sql"
        sql = schema_path.read_text(encoding="utf-8")
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)

    def upsert_session(
        self,
        session_id: str,
        begin_string: str,
        sender_comp_id: str,
        target_comp_id: str,
        counterparty_name: str,
        default_appl_ver_id: Optional[str] = None,
        asset_scope: str = "EQUITIES_FUTURES",
        in_seq_num: int = 1,
        out_seq_num: int = 1,
        heartbeat_int: int = 30,
        status: str = "DISCONNECTED",
    ) -> None:
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fix_sessions (
                        session_id, begin_string, default_appl_ver_id, sender_comp_id,
                        target_comp_id, counterparty_name, asset_scope,
                        in_seq_num, out_seq_num, heartbeat_int, status, updated_at
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                    ON CONFLICT (session_id) DO UPDATE SET
                        begin_string = EXCLUDED.begin_string,
                        default_appl_ver_id = EXCLUDED.default_appl_ver_id,
                        sender_comp_id = EXCLUDED.sender_comp_id,
                        target_comp_id = EXCLUDED.target_comp_id,
                        counterparty_name = EXCLUDED.counterparty_name,
                        in_seq_num = EXCLUDED.in_seq_num,
                        out_seq_num = EXCLUDED.out_seq_num,
                        heartbeat_int = EXCLUDED.heartbeat_int,
                        status = EXCLUDED.status,
                        updated_at = NOW()
                    """,
                    (
                        session_id,
                        begin_string,
                        default_appl_ver_id,
                        sender_comp_id,
                        target_comp_id,
                        counterparty_name,
                        asset_scope,
                        in_seq_num,
                        out_seq_num,
                        heartbeat_int,
                        status,
                    ),
                )

    def update_session_state(
        self,
        session_id: str,
        in_seq_num: Optional[int] = None,
        out_seq_num: Optional[int] = None,
        status: Optional[str] = None,
        mark_logon: bool = False,
        mark_heartbeat: bool = False,
    ) -> None:
        updates = ["updated_at = NOW()"]
        params: List[Any] = []
        if in_seq_num is not None:
            updates.append("in_seq_num = %s")
            params.append(in_seq_num)
        if out_seq_num is not None:
            updates.append("out_seq_num = %s")
            params.append(out_seq_num)
        if status is not None:
            updates.append("status = %s")
            params.append(status)
        if mark_logon:
            updates.append("last_logon_at = NOW()")
        if mark_heartbeat:
            updates.append("last_heartbeat_at = NOW()")
        params.append(session_id)
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"UPDATE fix_sessions SET {', '.join(updates)} WHERE session_id = %s",
                    params,
                )

    def log_fix_message(
        self,
        session_id: str,
        direction: str,
        begin_string: str,
        msg_type: str,
        msg_type_name: str,
        msg_seq_num: int,
        poss_dup_flag: bool,
        sender_comp_id: str,
        target_comp_id: str,
        sending_time: Optional[str],
        raw_fix: str,
        wire_hex: str,
        parsed_tags: Dict[str, Any],
        validation_valid: bool,
        validation_errors: List[Dict[str, Any]],
        latency_us: int = 0,
    ) -> int:
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fix_messages (
                        session_id, direction, begin_string, msg_type, msg_type_name,
                        msg_seq_num, poss_dup_flag, sender_comp_id, target_comp_id,
                        sending_time, raw_fix, wire_hex, parsed_tags,
                        validation_valid, validation_errors, latency_us
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        session_id,
                        direction,
                        begin_string,
                        msg_type,
                        msg_type_name,
                        msg_seq_num,
                        poss_dup_flag,
                        sender_comp_id,
                        target_comp_id,
                        sending_time,
                        raw_fix,
                        wire_hex,
                        Json(parsed_tags),
                        validation_valid,
                        Json(validation_errors),
                        latency_us,
                    ),
                )
                return int(cur.fetchone()[0])

    def upsert_order(self, order: Dict[str, Any]) -> None:
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fix_orders (
                        cl_ord_id, session_id, order_id, orig_cl_ord_id, asset_class,
                        symbol, security_type, maturity_month_year, cfi_code,
                        security_exchange, contract_multiplier, account, side, ord_type,
                        time_in_force, order_qty, cum_qty, leaves_qty, price, stop_px,
                        avg_px, ord_status, text_msg, updated_at
                    )
                    VALUES (
                        %(cl_ord_id)s, %(session_id)s, %(order_id)s, %(orig_cl_ord_id)s, %(asset_class)s,
                        %(symbol)s, %(security_type)s, %(maturity_month_year)s, %(cfi_code)s,
                        %(security_exchange)s, %(contract_multiplier)s, %(account)s, %(side)s, %(ord_type)s,
                        %(time_in_force)s, %(order_qty)s, %(cum_qty)s, %(leaves_qty)s, %(price)s, %(stop_px)s,
                        %(avg_px)s, %(ord_status)s, %(text_msg)s, NOW()
                    )
                    ON CONFLICT (session_id, cl_ord_id) DO UPDATE SET
                        order_id = EXCLUDED.order_id,
                        cum_qty = EXCLUDED.cum_qty,
                        leaves_qty = EXCLUDED.leaves_qty,
                        order_qty = EXCLUDED.order_qty,
                        price = EXCLUDED.price,
                        avg_px = EXCLUDED.avg_px,
                        ord_status = EXCLUDED.ord_status,
                        text_msg = EXCLUDED.text_msg,
                        updated_at = NOW()
                    """,
                    order,
                )

    def log_execution(self, exec_rec: Dict[str, Any]) -> None:
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO fix_executions (
                        exec_id, session_id, order_id, cl_ord_id, orig_cl_ord_id,
                        asset_class, symbol, side, exec_type, ord_status,
                        last_qty, last_px, cum_qty, leaves_qty, avg_px,
                        transact_time, text_msg, raw_exec_report
                    )
                    VALUES (
                        %(exec_id)s, %(session_id)s, %(order_id)s, %(cl_ord_id)s, %(orig_cl_ord_id)s,
                        %(asset_class)s, %(symbol)s, %(side)s, %(exec_type)s, %(ord_status)s,
                        %(last_qty)s, %(last_px)s, %(cum_qty)s, %(leaves_qty)s, %(avg_px)s,
                        %(transact_time)s, %(text_msg)s, %(raw_exec_report)s
                    )
                    ON CONFLICT (exec_id) DO NOTHING
                    """,
                    exec_rec,
                )

    def log_sequence_event(
        self,
        session_id: str,
        event_type: str,
        expected_seq: int,
        received_seq: int,
        begin_seq_no: Optional[int] = None,
        end_seq_no: Optional[int] = None,
        details: Optional[str] = None,
    ) -> None:
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO sequence_recovery_events (
                        session_id, event_type, expected_seq, received_seq,
                        begin_seq_no, end_seq_no, details
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        session_id,
                        event_type,
                        expected_seq,
                        received_seq,
                        begin_seq_no,
                        end_seq_no,
                        details,
                    ),
                )

    def save_certification_run(
        self,
        run_id: str,
        counterparty_filter: Optional[str],
        protocol_filter: Optional[str],
        total_cases: int,
        passed_cases: int,
        failed_cases: int,
        duration_ms: int,
        case_results: List[Dict[str, Any]],
        triggered_by: str = "API",
    ) -> None:
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO certification_runs (
                        run_id, counterparty_filter, protocol_filter,
                        total_cases, passed_cases, failed_cases, duration_ms, triggered_by
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        run_id,
                        counterparty_filter,
                        protocol_filter,
                        total_cases,
                        passed_cases,
                        failed_cases,
                        duration_ms,
                        triggered_by,
                    ),
                )
                for c in case_results:
                    cur.execute(
                        """
                        INSERT INTO certification_case_results (
                            run_id, case_id, suite_name, counterparty, protocol,
                            asset_class, title, passed, duration_ms,
                            assertions, wire_trace, error_message
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            run_id,
                            c["case_id"],
                            c["suite_name"],
                            c["counterparty"],
                            c["protocol"],
                            c["asset_class"],
                            c["title"],
                            c["passed"],
                            c["duration_ms"],
                            Json(c["assertions"]),
                            Json(c["wire_trace"]),
                            c.get("error_message"),
                        ),
                    )

    def list_sessions(self) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SELECT * FROM fix_sessions ORDER BY updated_at DESC")
                return [dict(r) for r in cur.fetchall()]

    def list_messages(
        self,
        session_id: Optional[str] = None,
        msg_type: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if session_id:
            clauses.append("session_id = %s")
            params.append(session_id)
        if msg_type:
            clauses.append("msg_type = %s")
            params.append(msg_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.connect() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    f"SELECT * FROM fix_messages {where} ORDER BY id DESC LIMIT %s",
                    params,
                )
                return [dict(r) for r in cur.fetchall()]

    def list_orders(
        self,
        session_id: Optional[str] = None,
        asset_class: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if session_id:
            clauses.append("session_id = %s")
            params.append(session_id)
        if asset_class:
            clauses.append("asset_class = %s")
            params.append(asset_class)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        with self.connect() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    f"SELECT * FROM fix_orders {where} ORDER BY updated_at DESC LIMIT %s",
                    params,
                )
                rows = []
                for r in cur.fetchall():
                    d = dict(r)
                    for k in ("order_qty", "cum_qty", "leaves_qty", "price", "stop_px", "avg_px", "contract_multiplier"):
                        if d.get(k) is not None:
                            d[k] = float(d[k])
                    rows.append(d)
                return rows

    def list_executions(self, session_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        where = "WHERE session_id = %s" if session_id else ""
        params: List[Any] = [session_id, limit] if session_id else [limit]
        with self.connect() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    f"SELECT * FROM fix_executions {where} ORDER BY created_at DESC LIMIT %s",
                    params,
                )
                rows = []
                for r in cur.fetchall():
                    d = dict(r)
                    for k in ("last_qty", "last_px", "cum_qty", "leaves_qty", "avg_px"):
                        if d.get(k) is not None:
                            d[k] = float(d[k])
                    rows.append(d)
                return rows

    def list_sequence_events(self, session_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        where = "WHERE session_id = %s" if session_id else ""
        params: List[Any] = [session_id, limit] if session_id else [limit]
        with self.connect() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    f"SELECT * FROM sequence_recovery_events {where} ORDER BY id DESC LIMIT %s",
                    params,
                )
                return [dict(r) for r in cur.fetchall()]

    def list_certification_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    "SELECT * FROM certification_runs ORDER BY started_at DESC LIMIT %s",
                    (limit,),
                )
                return [dict(r) for r in cur.fetchall()]

    def get_certification_run_cases(self, run_id: str) -> List[Dict[str, Any]]:
        with self.connect() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    "SELECT * FROM certification_case_results WHERE run_id = %s ORDER BY id ASC",
                    (run_id,),
                )
                return [dict(r) for r in cur.fetchall()]

    def get_audit_summary(self) -> Dict[str, Any]:
        with self.connect() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM fix_sessions) AS sessions_count,
                        (SELECT COUNT(*) FROM fix_messages) AS messages_count,
                        (SELECT COUNT(*) FROM fix_messages WHERE NOT validation_valid) AS invalid_messages_count,
                        (SELECT COUNT(*) FROM fix_orders) AS orders_count,
                        (SELECT COUNT(*) FROM fix_executions) AS executions_count,
                        (SELECT COUNT(*) FROM sequence_recovery_events) AS seq_events_count,
                        (SELECT COUNT(*) FROM certification_runs) AS cert_runs_count
                    """
                )
                return dict(cur.fetchone())

    def reset_session_data(self, session_id: str) -> None:
        with self.connect() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM fix_executions WHERE session_id = %s", (session_id,))
                cur.execute("DELETE FROM fix_orders WHERE session_id = %s", (session_id,))
                cur.execute("DELETE FROM fix_messages WHERE session_id = %s", (session_id,))
                cur.execute("DELETE FROM sequence_recovery_events WHERE session_id = %s", (session_id,))
                cur.execute(
                    "UPDATE fix_sessions SET in_seq_num = 1, out_seq_num = 1, status = 'DISCONNECTED', updated_at = NOW() WHERE session_id = %s",
                    (session_id,),
                )
