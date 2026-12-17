"""FIX 4.4 / 5.0 SP2 (FIXT.1.1) Tag-Value Schema & QuickFIX DataDictionary Validator."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
import quickfix as fix

from .protocol import (
    ADMIN_MSG_TYPES,
    ENUM_LABELS,
    FIX_MATURITY_MONTH_RE,
    FIX_TIMESTAMP_RE,
    SOH,
    TAG_NAMES,
    compute_checksum,
    parse_fix_message,
)

SPEC_DIR = Path(__file__).resolve().parent.parent / "spec"

REQUIRED_HEADER_TAGS = [8, 9, 35, 49, 56, 34, 52]

REQUIRED_BODY_TAGS: Dict[str, List[int]] = {
    "A": [98, 108],                  # Logon: EncryptMethod, HeartBtInt
    "0": [],                         # Heartbeat
    "1": [112],                      # TestRequest: TestReqID
    "2": [7, 16],                    # ResendRequest: BeginSeqNo, EndSeqNo
    "3": [45],                       # Reject: RefSeqNum
    "4": [36],                       # SequenceReset: NewSeqNo
    "5": [],                         # Logout
    "D": [11, 55, 54, 60, 40],       # NewOrderSingle: ClOrdID, Symbol, Side, TransactTime, OrdType (+38/152)
    "F": [41, 11, 55, 54, 60],       # OrderCancelRequest: OrigClOrdID, ClOrdID, Symbol, Side, TransactTime
    "G": [41, 11, 55, 54, 60, 40],   # OrderCancelReplaceRequest
    "8": [37, 17, 150, 39, 55, 54, 151, 14, 6],  # ExecutionReport
    "9": [37, 11, 41, 39, 434],      # OrderCancelReject
    "j": [372, 380],                 # BusinessMessageReject
}

POSITIVE_FLOAT_TAGS = {38, 44, 99, 231}
NON_NEGATIVE_FLOAT_TAGS = {6, 14, 31, 32, 151}
INT_TAGS = {7, 9, 16, 34, 36, 45, 98, 102, 103, 108, 371, 373, 380, 789}
TIMESTAMP_TAGS = {52, 60, 122}


@dataclass
class ValidationIssue:
    code: str
    tag: Optional[int]
    tag_name: str
    severity: str  # 'ERROR' or 'WARNING'
    message: str
    reject_reason: Optional[int] = None  # FIX SessionRejectReason (373)


@dataclass
class FieldDiagnostic:
    tag: int
    name: str
    value: str
    enum_label: Optional[str]
    status: str  # 'OK', 'ERROR', 'WARNING'
    note: Optional[str] = None


@dataclass
class ValidationResult:
    valid: bool
    begin_string: str
    msg_type: str
    msg_type_name: str
    errors: List[ValidationIssue] = field(default_factory=list)
    warnings: List[ValidationIssue] = field(default_factory=list)
    fields: List[FieldDiagnostic] = field(default_factory=list)
    quickfix_dd_checked: bool = False

    def to_dict(self) -> Dict:
        return {
            "valid": self.valid,
            "begin_string": self.begin_string,
            "msg_type": self.msg_type,
            "msg_type_name": self.msg_type_name,
            "quickfix_dd_checked": self.quickfix_dd_checked,
            "errors": [vars(e) for e in self.errors],
            "warnings": [vars(w) for w in self.warnings],
            "fields": [vars(f) for f in self.fields],
        }


class FixSchemaValidator:
    """Validates FIX 4.4 and FIX 5.0 SP2 (FIXT.1.1) messages against wire framing,
    institutional order-routing schema rules, and QuickFIX DataDictionary XML specs.
    """

    def __init__(self, spec_dir: Optional[Path] = None) -> None:
        self.spec_dir = spec_dir or SPEC_DIR
        self._dd44 = self._load_dd("FIX44.xml")
        self._ddt11 = self._load_dd("FIXT11.xml")
        self._dd50 = self._load_dd("FIX50SP2.xml")

    @staticmethod
    def _load_dd(filename: str) -> Optional[fix.DataDictionary]:
        path = SPEC_DIR / filename
        if path.exists():
            dd = fix.DataDictionary(str(path))
            dd.checkFieldsOutOfOrder(False)
            return dd
        return None

    def get_field_name(self, tag: int, begin_string: str = "FIX.4.4") -> str:
        if tag in TAG_NAMES:
            return TAG_NAMES[tag]
        dd = self._dd50 if begin_string == "FIXT.1.1" else self._dd44
        if dd is not None:
            try:
                res = dd.getFieldName(tag, "")
                if isinstance(res, dict) and res.get(0):
                    return str(res[0])
                if isinstance(res, tuple) and res[0]:
                    return str(res[0])
            except Exception:
                pass
        return f"Tag{tag}"

    def validate(self, raw_fix: str, strict_quickfix: bool = True) -> ValidationResult:
        parsed = parse_fix_message(raw_fix)
        errors: List[ValidationIssue] = []
        warnings: List[ValidationIssue] = []
        tag_issues: Dict[int, str] = {}

        def add_error(
            code: str,
            tag: Optional[int],
            message: str,
            reject_reason: Optional[int] = None,
        ) -> None:
            tname = self.get_field_name(tag, parsed.begin_string) if tag else "Message"
            errors.append(
                ValidationIssue(
                    code=code,
                    tag=tag,
                    tag_name=tname,
                    severity="ERROR",
                    message=message,
                    reject_reason=reject_reason,
                )
            )
            if tag is not None and tag not in tag_issues:
                tag_issues[tag] = message

        raw_soh = parsed.raw_soh
        fields = parsed.fields
        tag_map = parsed.tag_map

        # 1. Wire framing checks: 8 first, 9 second, 10 last
        if not fields:
            add_error("EMPTY_MESSAGE", None, "Message contains no valid tag=value pairs", 5)
            return ValidationResult(
                valid=False,
                begin_string=parsed.begin_string,
                msg_type=parsed.msg_type,
                msg_type_name=parsed.msg_type_name,
                errors=errors,
            )

        if fields[0].tag != 8:
            add_error("FIRST_TAG_NOT_8", fields[0].tag, "BeginString (8) must be the first tag", 5)
        if len(fields) < 2 or fields[1].tag != 9:
            add_error("SECOND_TAG_NOT_9", 9, "BodyLength (9) must be the second tag", 5)
        if fields[-1].tag != 10:
            add_error("LAST_TAG_NOT_10", 10, "CheckSum (10) must be the final tag", 5)

        begin_string = parsed.begin_string
        if begin_string not in ("FIX.4.4", "FIXT.1.1"):
            add_error(
                "UNSUPPORTED_BEGIN_STRING",
                8,
                f"Unsupported BeginString '{begin_string}'; expected 'FIX.4.4' or 'FIXT.1.1'",
                5,
            )

        # 2. Exact BodyLength (9) byte calculation
        if 9 in tag_map and 10 in tag_map:
            try:
                declared_len = int(tag_map[9])
                nine_marker = f"9={tag_map[9]}{SOH}"
                idx_after_9 = raw_soh.find(nine_marker)
                idx_10 = raw_soh.rfind(f"{SOH}10=")
                if idx_after_9 != -1 and idx_10 != -1:
                    body_slice = raw_soh[idx_after_9 + len(nine_marker) : idx_10 + 1]
                    actual_len = len(body_slice.encode("ascii", errors="replace"))
                    if declared_len != actual_len:
                        add_error(
                            "BODY_LENGTH_MISMATCH",
                            9,
                            f"BodyLength (9) mismatch: declared {declared_len}, actual {actual_len} bytes",
                            5,
                        )
            except ValueError:
                add_error("INVALID_BODY_LENGTH", 9, f"BodyLength (9) '{tag_map[9]}' is not an integer", 6)

        # 3. Exact CheckSum (10) mod-256 verification
        if 10 in tag_map:
            idx_10 = raw_soh.rfind(f"{SOH}10=")
            if idx_10 != -1:
                payload_before_10 = raw_soh[: idx_10 + 1]
                expected_cs = compute_checksum(payload_before_10)
                if tag_map[10] != expected_cs:
                    add_error(
                        "CHECKSUM_MISMATCH",
                        10,
                        f"CheckSum (10) mismatch: declared '{tag_map[10]}', expected '{expected_cs}'",
                        5,
                    )

        # 4. Required Header tags
        for req_tag in REQUIRED_HEADER_TAGS:
            if req_tag not in tag_map or not tag_map[req_tag].strip():
                add_error(
                    "MISSING_REQUIRED_HEADER_TAG",
                    req_tag,
                    f"Missing required header tag {req_tag} ({self.get_field_name(req_tag, begin_string)})",
                    1,
                )

        # 5. FIXT.1.1 / FIX 5.0 SP2 transport rules
        msg_type = parsed.msg_type
        if begin_string == "FIXT.1.1":
            if msg_type == "A" and 1137 not in tag_map:
                add_error(
                    "MISSING_DEFAULT_APPL_VER_ID",
                    1137,
                    "FIXT.1.1 Logon (35=A) requires DefaultApplVerID (1137, e.g. '9' for FIX 5.0 SP2)",
                    1,
                )
            if msg_type not in ADMIN_MSG_TYPES:
                appl_ver = tag_map.get(1128)
                if appl_ver and appl_ver not in ("6", "7", "8", "9"):
                    add_error("INVALID_APPL_VER_ID", 1128, f"Unsupported ApplVerID (1128)='{appl_ver}'", 5)

        # 6. Required Body tags per MsgType
        if msg_type in REQUIRED_BODY_TAGS:
            for req_tag in REQUIRED_BODY_TAGS[msg_type]:
                if req_tag not in tag_map or not tag_map[req_tag].strip():
                    add_error(
                        "MISSING_REQUIRED_TAG",
                        req_tag,
                        f"MsgType={msg_type} ({parsed.msg_type_name}) missing required tag {req_tag} ({self.get_field_name(req_tag, begin_string)})",
                        1,
                    )
            if msg_type in ("D", "G") and 38 not in tag_map:
                add_error(
                    "MISSING_ORDER_QTY",
                    38,
                    f"MsgType={msg_type} requires OrderQty (38)",
                    1,
                )
        elif msg_type:
            add_error("UNSUPPORTED_MSG_TYPE", 35, f"Unsupported MsgType '{msg_type}'", 11)

        # 7. Conditional & Asset-Class Order-Routing Rules
        if msg_type in ("D", "G"):
            ord_type = tag_map.get(40)
            if ord_type in ("2", "4") and 44 not in tag_map:
                add_error(
                    "MISSING_PRICE_FOR_LIMIT",
                    44,
                    f"OrdType={ord_type} (Limit/StopLimit) requires Price (44)",
                    1,
                )
            if ord_type in ("3", "4") and 99 not in tag_map:
                add_error(
                    "MISSING_STOP_PX",
                    99,
                    f"OrdType={ord_type} (Stop/StopLimit) requires StopPx (99)",
                    1,
                )
            if tag_map.get(54) == "5" and 114 not in tag_map:
                warnings.append(
                    ValidationIssue(
                        code="SHORT_SALE_LOCATE_MISSING",
                        tag=114,
                        tag_name="LocateReqd",
                        severity="WARNING",
                        message="Sell Short (54=5) institutional equity orders typically include LocateReqd (114=N/Y)",
                    )
                )
            # Futures contract validation
            if tag_map.get(167) == "FUT":
                if 200 not in tag_map:
                    add_error(
                        "FUTURES_MISSING_MATURITY",
                        200,
                        "Futures order (167=FUT) requires MaturityMonthYear (200, e.g. 202612)",
                        1,
                    )
                elif not FIX_MATURITY_MONTH_RE.match(tag_map[200]):
                    add_error(
                        "FUTURES_INVALID_MATURITY",
                        200,
                        f"Invalid MaturityMonthYear (200)='{tag_map[200]}'; expected YYYYMM",
                        5,
                    )
                if 207 not in tag_map:
                    warnings.append(
                        ValidationIssue(
                            code="FUTURES_EXCHANGE_RECOMMENDED",
                            tag=207,
                            tag_name="SecurityExchange",
                            severity="WARNING",
                            message="Futures orders should specify SecurityExchange (207, e.g. CME, NYMEX, ICE)",
                        )
                    )

        # 8. PossDupFlag (43=Y) requires OrigSendingTime (122)
        if tag_map.get(43) == "Y" and 122 not in tag_map:
            add_error(
                "MISSING_ORIG_SENDING_TIME",
                122,
                "PossDupFlag (43=Y) requires OrigSendingTime (122)",
                1,
            )

        # 8b. ExecutionReport trade fills require LastQty > 0 and LastPx > 0
        if msg_type == "8" and tag_map.get(150) in ("F", "1", "2"):
            try:
                if float(tag_map.get(32, "0")) <= 0:
                    add_error("NON_POSITIVE_LAST_QTY", 32, "Trade ExecutionReport (150=F/1/2) requires LastQty (32) > 0", 5)
                if float(tag_map.get(31, "0")) <= 0:
                    add_error("NON_POSITIVE_LAST_PX", 31, "Trade ExecutionReport (150=F/1/2) requires LastPx (31) > 0", 5)
            except ValueError:
                pass

        # 9. Domain / Enum / Type validation
        for f in fields:
            if f.tag in ENUM_LABELS and f.value not in ENUM_LABELS[f.tag]:
                add_error(
                    "INVALID_ENUM_VALUE",
                    f.tag,
                    f"Tag {f.tag} ({f.name}) value '{f.value}' is outside valid domain {sorted(ENUM_LABELS[f.tag].keys())}",
                    5,
                )
            if f.tag in INT_TAGS:
                try:
                    val_int = int(f.value)
                    if f.tag == 34 and val_int <= 0:
                        add_error("INVALID_SEQ_NUM", 34, "MsgSeqNum (34) must be >= 1", 5)
                    if f.tag == 108 and val_int <= 0:
                        add_error("INVALID_HEARTBT_INT", 108, "HeartBtInt (108) must be > 0", 5)
                except ValueError:
                    add_error("INVALID_INT_FORMAT", f.tag, f"Tag {f.tag} ({f.name})='{f.value}' is not a valid integer", 6)
            if f.tag in POSITIVE_FLOAT_TAGS:
                try:
                    if float(f.value) <= 0:
                        add_error("NON_POSITIVE_NUMERIC", f.tag, f"Tag {f.tag} ({f.name}) must be > 0 (got {f.value})", 5)
                except ValueError:
                    add_error("INVALID_FLOAT_FORMAT", f.tag, f"Tag {f.tag} ({f.name})='{f.value}' is not numeric", 6)
            if f.tag in NON_NEGATIVE_FLOAT_TAGS:
                try:
                    if float(f.value) < 0:
                        add_error("NEGATIVE_NUMERIC", f.tag, f"Tag {f.tag} ({f.name}) must be >= 0 (got {f.value})", 5)
                except ValueError:
                    add_error("INVALID_FLOAT_FORMAT", f.tag, f"Tag {f.tag} ({f.name})='{f.value}' is not numeric", 6)
            if f.tag in TIMESTAMP_TAGS and not FIX_TIMESTAMP_RE.match(f.value):
                add_error(
                    "INVALID_TIMESTAMP",
                    f.tag,
                    f"Tag {f.tag} ({f.name})='{f.value}' must match YYYYMMDD-HH:MM:SS(.sss)",
                    6,
                )

        # 10. QuickFIX DataDictionary XML validation
        dd_checked = False
        if strict_quickfix and not errors:
            try:
                if begin_string == "FIX.4.4" and self._dd44 is not None:
                    qf_msg = fix.Message(raw_soh, self._dd44, True)
                    self._dd44.validate(qf_msg)
                    dd_checked = True
                elif begin_string == "FIXT.1.1" and self._ddt11 is not None and self._dd50 is not None:
                    qf_msg = fix.Message()
                    qf_msg.setString(raw_soh, True, self._ddt11, self._dd50)
                    if msg_type in ADMIN_MSG_TYPES:
                        self._ddt11.validate(qf_msg)
                    else:
                        if not self._dd50.isMsgType(msg_type):
                            raise ValueError(f"MsgType '{msg_type}' not defined in FIX50SP2.xml")
                        for f in fields:
                            is_known = (
                                self._ddt11.isHeaderField(f.tag)
                                or self._ddt11.isTrailerField(f.tag)
                                or self._dd50.isMsgField(msg_type, f.tag)
                                or self._dd50.isField(f.tag)
                            )
                            if not is_known:
                                raise ValueError(f"Tag {f.tag} not recognized in FIXT11/FIX50SP2")
                            if self._dd50.hasFieldValue(f.tag) and not self._dd50.isFieldValue(f.tag, f.value):
                                raise ValueError(f"Tag {f.tag} value '{f.value}' invalid per FIX50SP2.xml")
                    dd_checked = True
            except Exception as exc:
                add_error("QUICKFIX_DD_VALIDATION_ERROR", None, f"QuickFIX DataDictionary rejected message: {exc}", 5)

        diagnostics: List[FieldDiagnostic] = []
        for f in fields:
            status = "ERROR" if f.tag in tag_issues else "OK"
            note = tag_issues.get(f.tag)
            if status == "OK":
                for w in warnings:
                    if w.tag == f.tag:
                        status = "WARNING"
                        note = w.message
                        break
            diagnostics.append(
                FieldDiagnostic(
                    tag=f.tag,
                    name=self.get_field_name(f.tag, begin_string),
                    value=f.value,
                    enum_label=f.enum_label,
                    status=status,
                    note=note,
                )
            )

        return ValidationResult(
            valid=len(errors) == 0,
            begin_string=begin_string,
            msg_type=msg_type,
            msg_type_name=parsed.msg_type_name,
            errors=errors,
            warnings=warnings,
            fields=diagnostics,
            quickfix_dd_checked=dd_checked,
        )
