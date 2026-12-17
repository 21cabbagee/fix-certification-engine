"""Low-level FIX 4.4 & FIX 5.0 SP2 (FIXT.1.1) wire codec and tag dictionaries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Dict, List, Optional, Tuple

SOH = "\x01"

FIX_TIMESTAMP_RE = re.compile(
    r"^\d{4}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])-([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d{3,9})?$"
)
FIX_MATURITY_MONTH_RE = re.compile(r"^\d{6}(\d{2}|w[1-5])?$")

TAG_NAMES: Dict[int, str] = {
    1: "Account",
    6: "AvgPx",
    7: "BeginSeqNo",
    8: "BeginString",
    9: "BodyLength",
    10: "CheckSum",
    11: "ClOrdID",
    14: "CumQty",
    15: "Currency",
    16: "EndSeqNo",
    17: "ExecID",
    18: "ExecInst",
    20: "ExecTransType",
    21: "HandlInst",
    22: "SecurityIDSource",
    31: "LastPx",
    32: "LastQty",
    34: "MsgSeqNum",
    35: "MsgType",
    36: "NewSeqNo",
    37: "OrderID",
    38: "OrderQty",
    39: "OrdStatus",
    40: "OrdType",
    41: "OrigClOrdID",
    43: "PossDupFlag",
    44: "Price",
    45: "RefSeqNum",
    48: "SecurityID",
    49: "SenderCompID",
    52: "SendingTime",
    54: "Side",
    55: "Symbol",
    56: "TargetCompID",
    58: "Text",
    59: "TimeInForce",
    60: "TransactTime",
    97: "PossResend",
    98: "EncryptMethod",
    99: "StopPx",
    100: "ExDestination",
    102: "CxlRejReason",
    103: "OrdRejReason",
    108: "HeartBtInt",
    112: "TestReqID",
    114: "LocateReqd",
    122: "OrigSendingTime",
    123: "GapFillFlag",
    141: "ResetSeqNumFlag",
    150: "ExecType",
    151: "LeavesQty",
    167: "SecurityType",
    200: "MaturityMonthYear",
    207: "SecurityExchange",
    231: "ContractMultiplier",
    371: "RefTagID",
    372: "RefMsgType",
    373: "SessionRejectReason",
    379: "BusinessRejectRefID",
    380: "BusinessRejectReason",
    434: "CxlRejResponseTo",
    461: "CFICode",
    584: "MassStatusReqID",
    789: "NextExpectedMsgSeqNum",
    1128: "ApplVerID",
    1137: "DefaultApplVerID",
}

MSG_TYPE_NAMES: Dict[str, str] = {
    "0": "Heartbeat",
    "1": "TestRequest",
    "2": "ResendRequest",
    "3": "Reject",
    "4": "SequenceReset",
    "5": "Logout",
    "8": "ExecutionReport",
    "9": "OrderCancelReject",
    "A": "Logon",
    "D": "NewOrderSingle",
    "F": "OrderCancelRequest",
    "G": "OrderCancelReplaceRequest",
    "j": "BusinessMessageReject",
}

ENUM_LABELS: Dict[int, Dict[str, str]] = {
    35: MSG_TYPE_NAMES,
    39: {
        "0": "New",
        "1": "Partially filled",
        "2": "Filled",
        "4": "Canceled",
        "5": "Replaced",
        "6": "Pending Cancel",
        "8": "Rejected",
        "A": "Pending New",
        "E": "Pending Replace",
    },
    40: {
        "1": "Market",
        "2": "Limit",
        "3": "Stop",
        "4": "Stop Limit",
    },
    43: {"Y": "Possible duplicate", "N": "Original transmission"},
    54: {
        "1": "Buy",
        "2": "Sell",
        "5": "Sell short",
        "6": "Sell short exempt",
    },
    59: {
        "0": "Day",
        "1": "Good Till Cancel (GTC)",
        "2": "At the Opening (OPG)",
        "3": "Immediate or Cancel (IOC)",
        "4": "Fill or Kill (FOK)",
        "6": "Good Till Date (GTD)",
    },
    98: {"0": "None / Other"},
    102: {
        "0": "Too late to cancel",
        "1": "Unknown order",
        "2": "Broker / Exchange Option",
        "3": "Order already in Pending Cancel or Pending Replace status",
        "6": "Duplicate ClOrdID",
    },
    103: {
        "0": "Broker / Exchange option",
        "1": "Unknown symbol",
        "2": "Exchange closed",
        "3": "Order exceeds limit",
        "5": "Unknown order",
        "6": "Duplicate Order (ClOrdID)",
        "11": "Unsupported order characteristic",
        "13": "Incorrect quantity",
    },
    123: {"Y": "Gap Fill message", "N": "Sequence Reset"},
    141: {"Y": "Yes, reset sequence numbers", "N": "No"},
    150: {
        "0": "New",
        "1": "Partial fill (4.4 legacy)",
        "2": "Fill (4.4 legacy)",
        "4": "Canceled",
        "5": "Replaced",
        "8": "Rejected",
        "F": "Trade (Partial fill or Fill)",
        "I": "Order Status",
    },
    167: {
        "CS": "Common Stock (Equity)",
        "FUT": "Future",
        "OPT": "Option",
        "MLEG": "Multileg",
    },
    434: {
        "1": "Order Cancel Request",
        "2": "Order Cancel/Replace Request",
    },
    1128: {
        "6": "FIX 4.4",
        "9": "FIX 5.0 SP2",
    },
    1137: {
        "6": "FIX 4.4",
        "9": "FIX 5.0 SP2",
    },
}

ADMIN_MSG_TYPES = {"0", "1", "2", "3", "4", "5", "A"}


def utc_timestamp(dt: Optional[datetime] = None) -> str:
    """Return FIX UTCTimestamp formatted as YYYYMMDD-HH:MM:SS.sss."""
    now = dt or datetime.now(timezone.utc)
    return now.strftime("%Y%m%d-%H:%M:%S.") + f"{now.microsecond // 1000:03d}"


def compute_checksum(payload: str) -> str:
    """Compute FIX 3-digit mod-256 checksum over bytes up to and including SOH before tag 10."""
    total = sum(payload.encode("ascii", errors="replace")) % 256
    return f"{total:03d}"


def normalize_wire(raw_fix: str) -> str:
    """Normalize pipe-delimited display strings into SOH-delimited FIX wire format."""
    if SOH in raw_fix:
        return raw_fix
    normalized = raw_fix.replace("|", SOH)
    if normalized and not normalized.endswith(SOH):
        normalized += SOH
    return normalized


def to_display_wire(raw_fix: str) -> str:
    """Convert SOH-delimited FIX wire format to readable pipe-delimited string."""
    return raw_fix.replace(SOH, "|")


def build_fix_message(
    begin_string: str,
    msg_type: str,
    sender_comp_id: str,
    target_comp_id: str,
    msg_seq_num: int,
    body_tags: List[Tuple[int, str]],
    sending_time: Optional[str] = None,
    poss_dup_flag: Optional[str] = None,
    orig_sending_time: Optional[str] = None,
    appl_ver_id: Optional[str] = None,
) -> str:
    """Assemble a spec-compliant FIX message with exact BodyLength (9) and CheckSum (10)."""
    ts = sending_time or utc_timestamp()
    header_tags: List[Tuple[int, str]] = [
        (35, msg_type),
        (49, sender_comp_id),
        (56, target_comp_id),
        (34, str(msg_seq_num)),
        (52, ts),
    ]
    if poss_dup_flag is not None:
        header_tags.append((43, poss_dup_flag))
    if orig_sending_time is not None:
        header_tags.append((122, orig_sending_time))
    if begin_string == "FIXT.1.1" and appl_ver_id and msg_type not in ADMIN_MSG_TYPES:
        header_tags.append((1128, appl_ver_id))

    all_body_fields = header_tags + body_tags
    body_str = "".join(f"{tag}={val}{SOH}" for tag, val in all_body_fields)
    body_len = len(body_str.encode("ascii", errors="replace"))
    head_and_body = f"8={begin_string}{SOH}9={body_len}{SOH}{body_str}"
    checksum = compute_checksum(head_and_body)
    return f"{head_and_body}10={checksum}{SOH}"


@dataclass
class ParsedField:
    tag: int
    name: str
    value: str
    enum_label: Optional[str] = None


@dataclass
class ParsedFixMessage:
    raw_soh: str
    raw_pipe: str
    fields: List[ParsedField]
    tag_map: Dict[int, str]
    begin_string: str
    msg_type: str
    msg_type_name: str
    msg_seq_num: Optional[int]


def parse_fix_message(raw_fix: str) -> ParsedFixMessage:
    """Parse a raw SOH- or pipe-delimited FIX message into structured fields."""
    raw_soh = normalize_wire(raw_fix)
    raw_pipe = to_display_wire(raw_soh)
    fields: List[ParsedField] = []
    tag_map: Dict[int, str] = {}

    for part in raw_soh.split(SOH):
        if not part:
            continue
        if "=" not in part:
            continue
        tag_str, val = part.split("=", 1)
        try:
            tag = int(tag_str)
        except ValueError:
            continue
        name = TAG_NAMES.get(tag, f"Tag{tag}")
        enum_label = ENUM_LABELS.get(tag, {}).get(val)
        fields.append(ParsedField(tag=tag, name=name, value=val, enum_label=enum_label))
        if tag not in tag_map:
            tag_map[tag] = val

    begin_string = tag_map.get(8, "")
    msg_type = tag_map.get(35, "")
    msg_type_name = MSG_TYPE_NAMES.get(msg_type, f"Unknown({msg_type})")
    seq_val: Optional[int] = None
    if 34 in tag_map:
        try:
            seq_val = int(tag_map[34])
        except ValueError:
            seq_val = None

    return ParsedFixMessage(
        raw_soh=raw_soh,
        raw_pipe=raw_pipe,
        fields=fields,
        tag_map=tag_map,
        begin_string=begin_string,
        msg_type=msg_type,
        msg_type_name=msg_type_name,
        msg_seq_num=seq_val,
    )
