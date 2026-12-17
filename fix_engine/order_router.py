"""Institutional Equity & Futures Order-Routing & Execution Simulator (35=D/F/G -> 35=8/9)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
import uuid

from .db import AuditRepository
from .protocol import ParsedFixMessage, build_fix_message, utc_timestamp

REFERENCE_PRICES: Dict[str, float] = {
    # Equities
    "AAPL": 192.50,
    "MSFT": 428.00,
    "NVDA": 136.25,
    "SPY": 598.40,
    "TSLA": 345.00,
    "JPM": 242.10,
    "GS": 574.80,
    # Futures
    "ESZ6": 6050.25,
    "NQZ6": 21420.50,
    "CLF7": 71.40,
    "GCZ6": 2685.50,
    "ZBZ6": 118.25,
    "6EZ6": 1.0845,
}


@dataclass
class OrderState:
    session_id: str
    order_id: str
    cl_ord_id: str
    orig_cl_ord_id: Optional[str]
    asset_class: str  # 'EQUITY' or 'FUTURES'
    symbol: str
    security_type: str
    maturity_month_year: Optional[str]
    cfi_code: Optional[str]
    security_exchange: Optional[str]
    contract_multiplier: float
    account: Optional[str]
    side: str
    ord_type: str
    time_in_force: str
    order_qty: float
    cum_qty: float
    leaves_qty: float
    price: Optional[float]
    stop_px: Optional[float]
    avg_px: float
    ord_status: str  # '0','1','2','4','5','8'
    text_msg: Optional[str] = None

    def to_db_dict(self) -> Dict:
        return {
            "cl_ord_id": self.cl_ord_id,
            "session_id": self.session_id,
            "order_id": self.order_id,
            "orig_cl_ord_id": self.orig_cl_ord_id,
            "asset_class": self.asset_class,
            "symbol": self.symbol,
            "security_type": self.security_type,
            "maturity_month_year": self.maturity_month_year,
            "cfi_code": self.cfi_code,
            "security_exchange": self.security_exchange,
            "contract_multiplier": self.contract_multiplier,
            "account": self.account,
            "side": self.side,
            "ord_type": self.ord_type,
            "time_in_force": self.time_in_force,
            "order_qty": self.order_qty,
            "cum_qty": self.cum_qty,
            "leaves_qty": self.leaves_qty,
            "price": self.price,
            "stop_px": self.stop_px,
            "avg_px": self.avg_px,
            "ord_status": self.ord_status,
            "text_msg": self.text_msg,
        }


class OrderRoutingEngine:
    """Stateful Equity & Futures order book and ExecutionReport (35=8) / OrderCancelReject (35=9) generator."""

    def __init__(self, repo: Optional[AuditRepository] = None) -> None:
        self.repo = repo
        # (session_id, cl_ord_id) -> OrderState
        self.orders_by_cl_ord_id: Dict[Tuple[str, str], OrderState] = {}
        self.orders_by_order_id: Dict[Tuple[str, str], OrderState] = {}
        self._exec_counter = 0
        self._order_counter = 0

    def reset_session(self, session_id: str) -> None:
        keys_cl = [k for k in self.orders_by_cl_ord_id if k[0] == session_id]
        for k in keys_cl:
            del self.orders_by_cl_ord_id[k]
        keys_ord = [k for k in self.orders_by_order_id if k[0] == session_id]
        for k in keys_ord:
            del self.orders_by_order_id[k]

    def _next_order_id(self) -> str:
        self._order_counter += 1
        return f"EXCH-{self._order_counter:06d}-{uuid.uuid4().hex[:4].upper()}"

    def _next_exec_id(self) -> str:
        self._exec_counter += 1
        return f"EXEC-{self._exec_counter:06d}-{uuid.uuid4().hex[:4].upper()}"

    @staticmethod
    def _format_num(val: float) -> str:
        if float(val).is_integer():
            return str(int(val))
        return f"{val:.4f}".rstrip("0").rstrip(".")

    def _exec_type_trade(self, begin_string: str, ord_status: str) -> str:
        # FIX 5.0 SP2 uses 'F' (Trade); FIX 4.4 also uses 'F' (Trade) in spec (150=F)
        return "F"

    def _build_exec_report_body(
        self,
        order: OrderState,
        exec_id: str,
        exec_type: str,
        last_qty: float,
        last_px: float,
        transact_time: str,
        text: Optional[str] = None,
        ord_rej_reason: Optional[int] = None,
    ) -> List[Tuple[int, str]]:
        body: List[Tuple[int, str]] = [
            (37, order.order_id),
            (17, exec_id),
            (150, exec_type),
            (39, order.ord_status),
            (11, order.cl_ord_id),
        ]
        if order.orig_cl_ord_id:
            body.append((41, order.orig_cl_ord_id))
        if order.account:
            body.append((1, order.account))
        body.extend(
            [
                (55, order.symbol),
                (167, order.security_type),
            ]
        )
        if order.maturity_month_year:
            body.append((200, order.maturity_month_year))
        if order.security_exchange:
            body.append((207, order.security_exchange))
        body.extend(
            [
                (54, order.side),
                (38, self._format_num(order.order_qty)),
                (40, order.ord_type),
                (59, order.time_in_force),
            ]
        )
        if order.price is not None:
            body.append((44, self._format_num(order.price)))
        body.extend(
            [
                (32, self._format_num(last_qty)),
                (31, self._format_num(last_px)),
                (151, self._format_num(order.leaves_qty)),
                (14, self._format_num(order.cum_qty)),
                (6, self._format_num(order.avg_px)),
                (60, transact_time),
            ]
        )
        if ord_rej_reason is not None:
            body.append((103, str(ord_rej_reason)))
        if text:
            body.append((58, text))
        return body

    def _persist_order_and_exec(
        self,
        order: OrderState,
        exec_id: str,
        exec_type: str,
        last_qty: float,
        last_px: float,
        transact_time: str,
        text: Optional[str],
        raw_exec_report: str,
    ) -> None:
        if self.repo is None:
            return
        self.repo.upsert_order(order.to_db_dict())
        self.repo.log_execution(
            {
                "exec_id": exec_id,
                "session_id": order.session_id,
                "order_id": order.order_id,
                "cl_ord_id": order.cl_ord_id,
                "orig_cl_ord_id": order.orig_cl_ord_id,
                "asset_class": order.asset_class,
                "symbol": order.symbol,
                "side": order.side,
                "exec_type": exec_type,
                "ord_status": order.ord_status,
                "last_qty": last_qty,
                "last_px": last_px,
                "cum_qty": order.cum_qty,
                "leaves_qty": order.leaves_qty,
                "avg_px": order.avg_px,
                "transact_time": transact_time,
                "text_msg": text,
                "raw_exec_report": raw_exec_report,
            }
        )

    def handle_new_order_single(
        self,
        session_id: str,
        parsed: ParsedFixMessage,
        out_seq_allocator,
        venue_sender: str,
        client_target: str,
        appl_ver_id: Optional[str] = None,
    ) -> List[Tuple[str, List[Tuple[int, str]], str]]:
        """Process 35=D and return list of (msg_type, body_tags, raw_soh) responses."""
        tags = parsed.tag_map
        cl_ord_id = tags.get(11, "")
        symbol = tags.get(55, "")
        sec_type = tags.get(167, "CS")
        asset_class = "FUTURES" if sec_type == "FUT" else "EQUITY"
        side = tags.get(54, "1")
        ord_type = tags.get(40, "2")
        tif = tags.get(59, "0")
        qty = float(tags.get(38, "0") or 0)
        price = float(tags[44]) if 44 in tags else None
        stop_px = float(tags[99]) if 99 in tags else None
        maturity = tags.get(200)
        cfi_code = tags.get(461)
        exchange = tags.get(207) or tags.get(100) or ("CME" if asset_class == "FUTURES" else "XNAS")
        multiplier = float(tags[231]) if 231 in tags else (50.0 if asset_class == "FUTURES" else 1.0)
        account = tags.get(1)
        begin_string = parsed.begin_string or "FIX.4.4"
        ts = utc_timestamp()

        def make_reject(reason_code: int, reason_text: str) -> List[Tuple[str, List[Tuple[int, str]], str]]:
            rej_order = OrderState(
                session_id=session_id,
                order_id="NONE",
                cl_ord_id=cl_ord_id or f"UNK-{uuid.uuid4().hex[:6]}",
                orig_cl_ord_id=None,
                asset_class=asset_class,
                symbol=symbol or "UNKNOWN",
                security_type=sec_type,
                maturity_month_year=maturity,
                cfi_code=cfi_code,
                security_exchange=exchange,
                contract_multiplier=multiplier,
                account=account,
                side=side,
                ord_type=ord_type,
                time_in_force=tif,
                order_qty=max(qty, 0.0),
                cum_qty=0.0,
                leaves_qty=0.0,
                price=price,
                stop_px=stop_px,
                avg_px=0.0,
                ord_status="8",
                text_msg=reason_text,
            )
            exec_id = self._next_exec_id()
            body = self._build_exec_report_body(
                rej_order, exec_id, "8", 0.0, 0.0, ts, text=reason_text, ord_rej_reason=reason_code
            )
            seq = out_seq_allocator()
            raw = build_fix_message(
                begin_string, "8", venue_sender, client_target, seq, body, appl_ver_id=appl_ver_id
            )
            self._persist_order_and_exec(rej_order, exec_id, "8", 0.0, 0.0, ts, reason_text, raw)
            return [("8", body, raw)]

        if (session_id, cl_ord_id) in self.orders_by_cl_ord_id:
            return make_reject(6, f"Duplicate ClOrdID '{cl_ord_id}'")
        if qty <= 0:
            return make_reject(13, f"Invalid OrderQty ({qty}); must be > 0")
        if ord_type in ("2", "4") and (price is None or price <= 0):
            return make_reject(11, "Limit/StopLimit order requires positive Price (44)")
        if symbol == "INVALID_SYM":
            return make_reject(1, f"Unknown symbol '{symbol}'")
        if asset_class == "FUTURES" and not maturity:
            return make_reject(11, "Futures order (167=FUT) requires MaturityMonthYear (200)")

        order = OrderState(
            session_id=session_id,
            order_id=self._next_order_id(),
            cl_ord_id=cl_ord_id,
            orig_cl_ord_id=None,
            asset_class=asset_class,
            symbol=symbol,
            security_type=sec_type,
            maturity_month_year=maturity,
            cfi_code=cfi_code,
            security_exchange=exchange,
            contract_multiplier=multiplier,
            account=account,
            side=side,
            ord_type=ord_type,
            time_in_force=tif,
            order_qty=qty,
            cum_qty=0.0,
            leaves_qty=qty,
            price=price,
            stop_px=stop_px,
            avg_px=0.0,
            ord_status="0",
            text_msg="Accepted",
        )
        self.orders_by_cl_ord_id[(session_id, cl_ord_id)] = order
        self.orders_by_order_id[(session_id, order.order_id)] = order

        responses: List[Tuple[str, List[Tuple[int, str]], str]] = []

        # 1. Always emit New (ExecType=0, OrdStatus=0)
        new_exec_id = self._next_exec_id()
        new_body = self._build_exec_report_body(order, new_exec_id, "0", 0.0, 0.0, ts, text="Order accepted")
        new_seq = out_seq_allocator()
        new_raw = build_fix_message(
            begin_string, "8", venue_sender, client_target, new_seq, new_body, appl_ver_id=appl_ver_id
        )
        self._persist_order_and_exec(order, new_exec_id, "0", 0.0, 0.0, ts, "Order accepted", new_raw)
        responses.append(("8", new_body, new_raw))

        ref_px = REFERENCE_PRICES.get(symbol, price or 100.0)
        is_marketable = (
            ord_type == "1"
            or (
                ord_type == "2"
                and price is not None
                and ((side == "1" and price >= ref_px) or (side in ("2", "5", "6") and price <= ref_px))
            )
        )

        # 2. Execution logic for Market, marketable Limit, IOC, FOK
        if tif == "4":  # FOK
            if is_marketable:
                fill_px = ref_px if ord_type == "1" else price or ref_px
                order.cum_qty = qty
                order.leaves_qty = 0.0
                order.avg_px = fill_px
                order.ord_status = "2"
                order.text_msg = "FOK filled in full"
                eid = self._next_exec_id()
                body = self._build_exec_report_body(order, eid, "F", qty, fill_px, ts, text=order.text_msg)
                raw = build_fix_message(
                    begin_string, "8", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
                )
                self._persist_order_and_exec(order, eid, "F", qty, fill_px, ts, order.text_msg, raw)
                responses.append(("8", body, raw))
            else:
                order.leaves_qty = 0.0
                order.ord_status = "4"
                order.text_msg = "FOK killed (not marketable)"
                eid = self._next_exec_id()
                body = self._build_exec_report_body(order, eid, "4", 0.0, 0.0, ts, text=order.text_msg)
                raw = build_fix_message(
                    begin_string, "8", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
                )
                self._persist_order_and_exec(order, eid, "4", 0.0, 0.0, ts, order.text_msg, raw)
                responses.append(("8", body, raw))
        elif tif == "3":  # IOC -> partial fill 60% then cancel remainder
            fill_qty = max(1.0, round(qty * 0.6, 2)) if qty >= 2 else qty
            fill_px = price if (price is not None and not is_marketable) else ref_px
            if is_marketable:
                order.cum_qty = fill_qty
                order.leaves_qty = max(0.0, qty - fill_qty)
                order.avg_px = fill_px
                order.ord_status = "2" if order.leaves_qty == 0 else "1"
                eid = self._next_exec_id()
                body = self._build_exec_report_body(order, eid, "F", fill_qty, fill_px, ts, text="IOC partial fill")
                raw = build_fix_message(
                    begin_string, "8", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
                )
                self._persist_order_and_exec(order, eid, "F", fill_qty, fill_px, ts, "IOC partial fill", raw)
                responses.append(("8", body, raw))
            if order.leaves_qty > 0:
                order.leaves_qty = 0.0
                order.ord_status = "4"
                order.text_msg = "IOC remainder canceled"
                eid2 = self._next_exec_id()
                body2 = self._build_exec_report_body(order, eid2, "4", 0.0, 0.0, ts, text=order.text_msg)
                raw2 = build_fix_message(
                    begin_string, "8", venue_sender, client_target, out_seq_allocator(), body2, appl_ver_id=appl_ver_id
                )
                self._persist_order_and_exec(order, eid2, "4", 0.0, 0.0, ts, order.text_msg, raw2)
                responses.append(("8", body2, raw2))
        elif is_marketable and ord_type == "1":
            fill_px = ref_px
            order.cum_qty = qty
            order.leaves_qty = 0.0
            order.avg_px = fill_px
            order.ord_status = "2"
            order.text_msg = "Market fill"
            eid = self._next_exec_id()
            body = self._build_exec_report_body(order, eid, "F", qty, fill_px, ts, text="Market fill")
            raw = build_fix_message(
                begin_string, "8", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
            )
            self._persist_order_and_exec(order, eid, "F", qty, fill_px, ts, "Market fill", raw)
            responses.append(("8", body, raw))

        return responses

    def handle_cancel_request(
        self,
        session_id: str,
        parsed: ParsedFixMessage,
        out_seq_allocator,
        venue_sender: str,
        client_target: str,
        appl_ver_id: Optional[str] = None,
    ) -> List[Tuple[str, List[Tuple[int, str]], str]]:
        """Process 35=F OrderCancelRequest -> 35=8 (Canceled) or 35=9 (OrderCancelReject)."""
        tags = parsed.tag_map
        cl_ord_id = tags.get(11, "")
        orig_cl_ord_id = tags.get(41, "")
        begin_string = parsed.begin_string or "FIX.4.4"
        ts = utc_timestamp()

        order = self.orders_by_cl_ord_id.get((session_id, orig_cl_ord_id))
        if order is None:
            body = [
                (37, "NONE"),
                (11, cl_ord_id),
                (41, orig_cl_ord_id),
                (39, "8"),
                (434, "1"),
                (102, "1"),
                (58, f"Unknown OrigClOrdID '{orig_cl_ord_id}'"),
            ]
            raw = build_fix_message(
                begin_string, "9", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
            )
            return [("9", body, raw)]

        if order.ord_status in ("2", "4", "8"):
            body = [
                (37, order.order_id),
                (11, cl_ord_id),
                (41, orig_cl_ord_id),
                (39, order.ord_status),
                (434, "1"),
                (102, "0"),
                (58, f"Too late to cancel; order already in status {order.ord_status}"),
            ]
            raw = build_fix_message(
                begin_string, "9", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
            )
            return [("9", body, raw)]

        order.orig_cl_ord_id = orig_cl_ord_id
        order.cl_ord_id = cl_ord_id
        order.leaves_qty = 0.0
        order.ord_status = "4"
        order.text_msg = "Canceled"
        self.orders_by_cl_ord_id[(session_id, cl_ord_id)] = order

        exec_id = self._next_exec_id()
        body = self._build_exec_report_body(order, exec_id, "4", 0.0, 0.0, ts, text="Canceled")
        raw = build_fix_message(
            begin_string, "8", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
        )
        self._persist_order_and_exec(order, exec_id, "4", 0.0, 0.0, ts, "Canceled", raw)
        return [("8", body, raw)]

    def handle_cancel_replace_request(
        self,
        session_id: str,
        parsed: ParsedFixMessage,
        out_seq_allocator,
        venue_sender: str,
        client_target: str,
        appl_ver_id: Optional[str] = None,
    ) -> List[Tuple[str, List[Tuple[int, str]], str]]:
        """Process 35=G OrderCancelReplaceRequest -> 35=8 (Replaced) or 35=9 (OrderCancelReject)."""
        tags = parsed.tag_map
        cl_ord_id = tags.get(11, "")
        orig_cl_ord_id = tags.get(41, "")
        new_qty = float(tags.get(38, "0") or 0)
        new_price = float(tags[44]) if 44 in tags else None
        begin_string = parsed.begin_string or "FIX.4.4"
        ts = utc_timestamp()

        order = self.orders_by_cl_ord_id.get((session_id, orig_cl_ord_id))
        if order is None:
            body = [
                (37, "NONE"),
                (11, cl_ord_id),
                (41, orig_cl_ord_id),
                (39, "8"),
                (434, "2"),
                (102, "1"),
                (58, f"Unknown OrigClOrdID '{orig_cl_ord_id}'"),
            ]
            raw = build_fix_message(
                begin_string, "9", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
            )
            return [("9", body, raw)]

        if order.ord_status in ("2", "4", "8"):
            body = [
                (37, order.order_id),
                (11, cl_ord_id),
                (41, orig_cl_ord_id),
                (39, order.ord_status),
                (434, "2"),
                (102, "0"),
                (58, f"Too late to replace; order in terminal status {order.ord_status}"),
            ]
            raw = build_fix_message(
                begin_string, "9", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
            )
            return [("9", body, raw)]

        if new_qty <= 0 or new_qty < order.cum_qty:
            body = [
                (37, order.order_id),
                (11, cl_ord_id),
                (41, orig_cl_ord_id),
                (39, order.ord_status),
                (434, "2"),
                (102, "2"),
                (58, f"Replace OrderQty ({new_qty}) cannot be < CumQty ({order.cum_qty})"),
            ]
            raw = build_fix_message(
                begin_string, "9", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
            )
            return [("9", body, raw)]

        order.orig_cl_ord_id = orig_cl_ord_id
        order.cl_ord_id = cl_ord_id
        order.order_qty = new_qty
        order.leaves_qty = new_qty - order.cum_qty
        if new_price is not None:
            order.price = new_price
        order.ord_status = "2" if order.leaves_qty == 0 else "5"
        order.text_msg = "Replaced"
        self.orders_by_cl_ord_id[(session_id, cl_ord_id)] = order

        exec_id = self._next_exec_id()
        body = self._build_exec_report_body(order, exec_id, "5", 0.0, 0.0, ts, text="Replaced")
        raw = build_fix_message(
            begin_string, "8", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
        )
        self._persist_order_and_exec(order, exec_id, "5", 0.0, 0.0, ts, "Replaced", raw)
        return [("8", body, raw)]

    def simulate_fill(
        self,
        session_id: str,
        cl_ord_id: str,
        fill_qty: float,
        fill_px: float,
        begin_string: str,
        out_seq_allocator,
        venue_sender: str,
        client_target: str,
        appl_ver_id: Optional[str] = None,
    ) -> Tuple[str, List[Tuple[int, str]], str]:
        """Manually execute a partial or full fill on a resting order and emit ExecutionReport (35=8)."""
        order = self.orders_by_cl_ord_id.get((session_id, cl_ord_id))
        if order is None:
            raise KeyError(f"Order '{cl_ord_id}' not found in session '{session_id}'")
        if order.leaves_qty <= 0 or order.ord_status in ("2", "4", "8"):
            raise ValueError(f"Order '{cl_ord_id}' has no remaining LeavesQty (status={order.ord_status})")

        actual_qty = min(fill_qty, order.leaves_qty)
        total_notional = (order.cum_qty * order.avg_px) + (actual_qty * fill_px)
        order.cum_qty += actual_qty
        order.leaves_qty = max(0.0, order.order_qty - order.cum_qty)
        order.avg_px = total_notional / order.cum_qty if order.cum_qty > 0 else 0.0
        order.ord_status = "2" if order.leaves_qty == 0 else "1"
        order.text_msg = "Filled" if order.ord_status == "2" else "Partially filled"

        ts = utc_timestamp()
        exec_id = self._next_exec_id()
        body = self._build_exec_report_body(order, exec_id, "F", actual_qty, fill_px, ts, text=order.text_msg)
        raw = build_fix_message(
            begin_string, "8", venue_sender, client_target, out_seq_allocator(), body, appl_ver_id=appl_ver_id
        )
        self._persist_order_and_exec(order, exec_id, "F", actual_qty, fill_px, ts, order.text_msg, raw)
        return ("8", body, raw)
