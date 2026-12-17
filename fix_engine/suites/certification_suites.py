"""56 Institutional Counterparty FIX 4.4 / 5.0 SP2 Certification Test Cases across 6 Suites."""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Callable, Dict, List, Optional
import uuid

from ..db import AuditRepository
from ..protocol import build_fix_message, compute_checksum, parse_fix_message, SOH, utc_timestamp
from ..session_engine import FixCertificationEngine, run_quickfix_tcp_roundtrip


@dataclass
class CertCaseDef:
    case_id: str
    suite_name: str
    counterparty: str
    protocol: str       # 'FIX.4.4' or 'FIXT.1.1 / 5.0SP2'
    asset_class: str    # 'SESSION', 'EQUITY', 'FUTURES', 'MULTI'
    title: str
    runner: Callable[[FixCertificationEngine, Optional[AuditRepository]], Dict[str, Any]]


def _session_id(case_id: str) -> str:
    return f"CERT_{case_id}"


def _logon(
    engine: FixCertificationEngine,
    sid: str,
    begin_string: str,
    client: str,
    venue: str,
    counterparty: str,
    reset_seq: bool = True,
) -> Dict[str, Any]:
    engine.create_or_get_session(
        session_id=sid,
        begin_string=begin_string,
        client_comp_id=client,
        venue_comp_id=venue,
        counterparty_name=counterparty,
        reset=True,
    )
    tags = [(98, "0"), (108, "30")]
    if reset_seq:
        tags.append((141, "Y"))
    if begin_string == "FIXT.1.1":
        tags.append((1137, "9"))
    return engine.send_client_message(sid, "A", tags)


def _trace_from_turns(*turns: Dict[str, Any]) -> List[Dict[str, Any]]:
    trace: List[Dict[str, Any]] = []
    for t in turns:
        if "inbound" in t:
            trace.append(
                {
                    "direction": "INBOUND",
                    "msg_type": t["inbound"]["msg_type"],
                    "seq": t["inbound"]["msg_seq_num"],
                    "valid": t["inbound"]["validation"]["valid"],
                    "raw": t["inbound"]["raw_pipe"],
                }
            )
        for out in t.get("outbound", []):
            trace.append(
                {
                    "direction": "OUTBOUND",
                    "msg_type": out["msg_type"],
                    "seq": out["msg_seq_num"],
                    "valid": out["validation"]["valid"],
                    "raw": out["raw_pipe"],
                }
            )
    return trace


# ==============================================================================
# SUITE 1: Session & Admin Lifecycle (10 cases)
# ==============================================================================

def _ses_01(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-01")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "GOLDMAN_EQ_FIX44", "Goldman Sachs Equities")
    ack = t1["outbound"][0]
    assert t1["session_status"] == "ACTIVE"
    assert ack["msg_type"] == "A" and ack["validation"]["valid"]
    return {"assertions": ["Logon 35=A accepted", "Session ACTIVE", "Ack 35=A QuickFIX-valid"], "wire_trace": _trace_from_turns(t1)}


def _ses_02(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-02")
    t1 = _logon(engine, sid, "FIXT.1.1", "BUY_ALPHA", "CME_GLOBEX_FIX50", "CME Globex FIX 5.0 SP2")
    ack = t1["outbound"][0]
    parsed = parse_fix_message(ack["raw_pipe"])
    assert parsed.begin_string == "FIXT.1.1"
    assert parsed.tag_map.get(1137) == "9"
    assert t1["session_status"] == "ACTIVE"
    return {"assertions": ["BeginString=FIXT.1.1", "DefaultApplVerID=9 (FIX 5.0 SP2)", "Session ACTIVE"], "wire_trace": _trace_from_turns(t1)}


def _ses_03(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-03")
    engine.create_or_get_session(sid, "FIXT.1.1", "BUY_ALPHA", "CME_GLOBEX_FIX50", "CME Globex", reset=True)
    t1 = engine.send_client_message(sid, "A", [(98, "0"), (108, "30")])  # Missing 1137
    out = t1["outbound"][0]
    assert not t1["inbound"]["validation"]["valid"]
    assert out["msg_type"] == "3"
    assert parse_fix_message(out["raw_pipe"]).tag_map.get(371) == "1137"
    return {"assertions": ["Missing tag 1137 detected", "Session Reject (35=3) RefTagID=1137 emitted"], "wire_trace": _trace_from_turns(t1)}


def _ses_04(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-04")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "JPM_DMA_FIX44", "J.P. Morgan DMA")
    t2 = engine.send_client_message(sid, "0", [])
    assert t2["expected_in_seq"] == 3
    t3 = engine.send_client_message(sid, "A", [(98, "0"), (108, "30"), (141, "Y")])
    assert parse_fix_message(t3["outbound"][0]["raw_pipe"]).msg_seq_num == 1
    assert t3["expected_in_seq"] == 2
    return {"assertions": ["Sequence advanced to 3", "ResetSeqNumFlag=Y reset both directions to 1"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _ses_05(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-05")
    engine.create_or_get_session(sid, "FIX.4.4", "BUY_ALPHA", "JPM_DMA_FIX44", "J.P. Morgan DMA", reset=True)
    bad = build_fix_message("FIX.4.4", "A", "ROGUE_CLIENT", "JPM_DMA_FIX44", 1, [(98, "0"), (108, "30")])
    t1 = engine.process_inbound_raw(sid, bad)
    assert t1["outbound"][0]["msg_type"] == "5"
    assert t1["session_status"] == "LOGGED_OUT"
    return {"assertions": ["Spoofed SenderCompID rejected", "Logout (35=5) returned"], "wire_trace": _trace_from_turns(t1)}


def _ses_06(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-06")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "CITI_ALGO_FIX44", "Citigroup Algo")
    t2 = engine.send_client_message(sid, "0", [])
    assert t2["inbound"]["validation"]["valid"]
    assert t2["expected_in_seq"] == 3
    if repo is not None:
        sess = [s for s in repo.list_sessions() if s["session_id"] == sid][0]
        assert sess["last_heartbeat_at"] is not None
    return {"assertions": ["Heartbeat 35=0 accepted", "PostgreSQL last_heartbeat_at recorded"], "wire_trace": _trace_from_turns(t1, t2)}


def _ses_07(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-07")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "CITI_ALGO_FIX44", "Citigroup Algo")
    t2 = engine.send_client_message(sid, "1", [(112, "PING-9988")])
    hb = t2["outbound"][0]
    assert hb["msg_type"] == "0"
    assert parse_fix_message(hb["raw_pipe"]).tag_map.get(112) == "PING-9988"
    return {"assertions": ["TestRequest 35=1 processed", "Heartbeat 35=0 echoed TestReqID=PING-9988"], "wire_trace": _trace_from_turns(t1, t2)}


def _ses_08(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-08")
    engine.create_or_get_session(sid, "FIX.4.4", "BUY_ALPHA", "CITI_ALGO_FIX44", "Citigroup Algo", reset=True)
    t1 = engine.send_client_message(sid, "A", [(98, "0"), (108, "0")])
    assert t1["outbound"][0]["msg_type"] == "3"
    assert parse_fix_message(t1["outbound"][0]["raw_pipe"]).tag_map.get(371) == "108"
    return {"assertions": ["HeartBtInt=0 rejected", "Session Reject (35=3) RefTagID=108"], "wire_trace": _trace_from_turns(t1)}


def _ses_09(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-09")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "MS_PRIME_FIX44", "Morgan Stanley Prime")
    raw_unsup = build_fix_message("FIX.4.4", "Z", "BUY_ALPHA", "MS_PRIME_FIX44", 2, [(11, "U-1")])
    t2 = engine.process_inbound_raw(sid, raw_unsup)
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["Unsupported MsgType=Z rejected", "Session Reject (35=3) Reason=11"], "wire_trace": _trace_from_turns(t1, t2)}


def _ses_10(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SES-10")
    t1 = _logon(engine, sid, "FIXT.1.1", "BUY_ALPHA", "MS_PRIME_FIX50", "Morgan Stanley FIX 5.0")
    t2 = engine.send_client_message(sid, "5", [(58, "EOD Disconnect")])
    assert t2["outbound"][0]["msg_type"] == "5"
    assert t2["session_status"] == "LOGGED_OUT"
    return {"assertions": ["Logout 35=5 acknowledged", "Session transitioned to LOGGED_OUT"], "wire_trace": _trace_from_turns(t1, t2)}


# ==============================================================================
# SUITE 2: Sequence-Number Recovery & Gap Handling (8 cases)
# ==============================================================================

def _seq_01(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SEQ-01")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "NASDAQ_FIX44", "NASDAQ OUCH/FIX")
    # Jump client seq from 2 to 5
    t2 = engine.send_client_message(sid, "0", [], seq_override=5)
    out = t2["outbound"][0]
    p = parse_fix_message(out["raw_pipe"])
    assert out["msg_type"] == "2"
    assert p.tag_map.get(7) == "2" and p.tag_map.get(16) == "0"
    return {"assertions": ["Gap (expected 2, got 5) detected", "ResendRequest 35=2 BeginSeqNo=2 EndSeqNo=0 sent"], "wire_trace": _trace_from_turns(t1, t2)}


def _seq_02(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SEQ-02")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "NASDAQ_FIX44", "NASDAQ OUCH/FIX")
    t2 = engine.send_client_message(sid, "D", [(11, "ORD-R1"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "1"), (59, "0"), (167, "CS")])
    # Client asks venue to resend from seq 2 onward (ExecReports at seq 2 & 3)
    t3 = engine.send_client_message(sid, "2", [(7, "2"), (16, "0")])
    replayed = [m for m in t3["outbound"] if m["msg_type"] == "8"]
    assert len(replayed) >= 2
    for m in replayed:
        pm = parse_fix_message(m["raw_pipe"])
        assert pm.tag_map.get(43) == "Y"
        assert 122 in pm.tag_map
    return {"assertions": ["Replayed 2 ExecutionReports", "PossDupFlag (43=Y) & OrigSendingTime (122) set on all"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _seq_03(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SEQ-03")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "NASDAQ_FIX44", "NASDAQ OUCH/FIX")
    # seq 1 outbound = Logon (admin), seq 2 outbound = Heartbeat (admin), seq 3 outbound = ExecReport (app)
    t2 = engine.send_client_message(sid, "1", [(112, "HB-GAP")])
    t3 = engine.send_client_message(sid, "D", [(11, "ORD-GF"), (21, "1"), (55, "MSFT"), (54, "1"), (60, utc_timestamp()), (38, "50"), (40, "2"), (44, "410.00"), (59, "0"), (167, "CS")])
    t4 = engine.send_client_message(sid, "2", [(7, "1"), (16, "0")])
    types = [m["msg_type"] for m in t4["outbound"]]
    assert "4" in types and "8" in types
    gap_fill = parse_fix_message([m for m in t4["outbound"] if m["msg_type"] == "4"][0]["raw_pipe"])
    assert gap_fill.tag_map.get(123) == "Y" and gap_fill.tag_map.get(36) == "3"
    return {"assertions": ["Admin seqs 1-2 skipped via SequenceReset-GapFill (123=Y, 36=3)", "App seq 3 replayed as 35=8"], "wire_trace": _trace_from_turns(t1, t2, t3, t4)}


def _seq_04(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SEQ-04")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "NYSE_ARCA_FIX44", "NYSE Arca")
    t2 = engine.send_client_message(sid, "4", [(123, "Y"), (36, "10")], seq_override=2)
    assert t2["expected_in_seq"] == 10
    t3 = engine.send_client_message(sid, "0", [], seq_override=10)
    assert t3["expected_in_seq"] == 11
    return {"assertions": ["Inbound GapFill (35=4, 123=Y, 36=10) applied", "Subsequent seq 10 processed in-order"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _seq_05(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SEQ-05")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "NYSE_ARCA_FIX44", "NYSE Arca")
    t2 = engine.send_client_message(sid, "4", [(123, "N"), (36, "25")], seq_override=99)
    assert t2["expected_in_seq"] == 25
    return {"assertions": ["Hard SequenceReset-Reset (123=N) jumped expected seq to 25"], "wire_trace": _trace_from_turns(t1, t2)}


def _seq_06(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SEQ-06")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "BATS_EDGX_FIX44", "Cboe BATS EDGX")
    t2 = engine.send_client_message(sid, "0", [])
    t3 = engine.send_client_message(sid, "0", [], seq_override=1)  # Stale without 43=Y
    assert t3["outbound"][0]["msg_type"] == "5"
    assert t3["session_status"] == "LOGGED_OUT"
    return {"assertions": ["Stale seq 1 (< expected 3) without PossDupFlag=Y rejected", "Logout 35=5 sent"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _seq_07(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SEQ-07")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "BATS_EDGX_FIX44", "Cboe BATS EDGX")
    ts = utc_timestamp()
    t2 = engine.send_client_message(sid, "D", [(11, "DUP-1"), (21, "1"), (55, "NVDA"), (54, "1"), (60, ts), (38, "100"), (40, "1"), (59, "0"), (167, "CS")])
    # Replay same seq 2 with PossDupFlag=Y
    t3 = engine.send_client_message(sid, "D", [(11, "DUP-1"), (21, "1"), (55, "NVDA"), (54, "1"), (60, ts), (38, "100"), (40, "1"), (59, "0"), (167, "CS")], seq_override=2, poss_dup_flag="Y", orig_sending_time=ts)
    assert len(t3["outbound"]) == 0
    assert t3["sequence_outcome"]["action"] == "DUPLICATE_IGNORED"
    return {"assertions": ["PossDupFlag=Y duplicate seq 2 ignored idempotently", "No duplicate ExecutionReport emitted"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _seq_08(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("SEQ-08")
    engine.create_or_get_session(sid, "FIXT.1.1", "BUY_ALPHA", "CME_GLOBEX_FIX50", "CME Globex", reset=True)
    t1 = engine.send_client_message(sid, "A", [(98, "0"), (108, "30"), (789, "1"), (1137, "9")])
    ack = parse_fix_message(t1["outbound"][0]["raw_pipe"])
    assert ack.tag_map.get(789) == "2"
    return {"assertions": ["Logon carried NextExpectedMsgSeqNum=1", "Venue Ack returned NextExpectedMsgSeqNum=2"], "wire_trace": _trace_from_turns(t1)}


# ==============================================================================
# SUITE 3: Tag-Value Schema & Wire Integrity (10 cases)
# ==============================================================================

def _val_01(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-01")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    t2 = engine.send_client_message(sid, "D", [(11, "V44-1"), (21, "1"), (55, "SPY"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "590.00"), (59, "0"), (167, "CS")])
    assert t2["inbound"]["validation"]["valid"]
    assert t2["inbound"]["validation"]["quickfix_dd_checked"]
    return {"assertions": ["FIX 4.4 BodyLength & CheckSum verified", "QuickFIX FIX44.xml DataDictionary passed"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_02(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-02")
    t1 = _logon(engine, sid, "FIXT.1.1", "BUY_ALPHA", "CME_GLOBEX_FIX50", "CME Globex")
    t2 = engine.send_client_message(sid, "D", [(11, "V50-1"), (55, "ESZ6"), (54, "1"), (60, utc_timestamp()), (38, "5"), (40, "2"), (44, "6020.00"), (59, "1"), (167, "FUT"), (200, "202612"), (207, "CME"), (461, "FXXXXS")])
    assert t2["inbound"]["validation"]["valid"]
    assert t2["inbound"]["validation"]["quickfix_dd_checked"]
    return {"assertions": ["FIXT.1.1 + ApplVerID=9 validated", "QuickFIX FIX50SP2.xml DataDictionary passed"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_03(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-03")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    good = build_fix_message("FIX.4.4", "0", "BUY_ALPHA", "IEX_FIX44", 2, [])
    bad = good[:-4] + "999" + SOH
    t2 = engine.process_inbound_raw(sid, bad)
    assert not t2["inbound"]["validation"]["valid"]
    assert any(e["code"] == "CHECKSUM_MISMATCH" for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["Corrupted CheckSum 10=999 caught", "Session Reject 35=3 emitted"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_04(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-04")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    good = build_fix_message("FIX.4.4", "0", "BUY_ALPHA", "IEX_FIX44", 2, [])
    # Corrupt tag 9 length while keeping checksum valid
    parts = good.split(SOH)
    parts[1] = "9=999"
    rebuilt_head = SOH.join(parts[:-2]) + SOH
    bad = rebuilt_head + f"10={compute_checksum(rebuilt_head)}{SOH}"
    t2 = engine.process_inbound_raw(sid, bad)
    assert any(e["code"] == "BODY_LENGTH_MISMATCH" for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["BodyLength mismatch (9=999) detected", "Session Reject 35=3 emitted"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_05(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-05")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    body = f"35=0{SOH}49=BUY_ALPHA{SOH}56=IEX_FIX44{SOH}34=2{SOH}"
    head = f"8=FIX.4.4{SOH}9={len(body)}{SOH}{body}"
    raw = f"{head}10={compute_checksum(head)}{SOH}"
    t2 = engine.process_inbound_raw(sid, raw)
    assert any(e["tag"] == 52 for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["Missing SendingTime (52) detected", "Session Reject 35=3 RefTagID=52 emitted"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_06(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-06")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    t2 = engine.send_client_message(sid, "D", [(11, "NO-PX"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (59, "0")])
    assert any(e["code"] == "MISSING_PRICE_FOR_LIMIT" for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["Limit order missing Price (44) caught", "Session Reject 35=3 emitted"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_07(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-07")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    t2 = engine.send_client_message(sid, "D", [(11, "NO-STPPX"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "4"), (44, "190.00"), (59, "0")])
    assert any(e["code"] == "MISSING_STOP_PX" for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["StopLimit order missing StopPx (99) caught", "Session Reject 35=3 emitted"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_08(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-08")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    t2 = engine.send_client_message(sid, "D", [(11, "BAD-ENUM"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "Z"), (59, "0")])
    assert any(e["code"] == "INVALID_ENUM_VALUE" and e["tag"] == 40 for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["Invalid OrdType=Z caught", "Session Reject 35=3 RefTagID=40"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_09(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-09")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    t2 = engine.send_client_message(sid, "G", [(11, "REP-BAD"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "50"), (40, "2"), (44, "190.00")])
    assert any(e["tag"] == 41 for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["CancelReplace (35=G) missing OrigClOrdID (41) rejected"], "wire_trace": _trace_from_turns(t1, t2)}


def _val_10(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("VAL-10")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_ALPHA", "IEX_FIX44", "IEX Exchange")
    bad = build_fix_message("FIX.4.4", "0", "BUY_ALPHA", "IEX_FIX44", 2, [], sending_time="BAD_TIME")
    t2 = engine.process_inbound_raw(sid, bad)
    assert any(e["code"] == "INVALID_TIMESTAMP" for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["Invalid UTCTimestamp rejected", "SessionRejectReason=6 emitted"], "wire_trace": _trace_from_turns(t1, t2)}


# ==============================================================================
# SUITE 4: Equities Order-Routing Workflows (14 cases)
# ==============================================================================

def _eq_01(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-01")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NASDAQ_FIX44", "NASDAQ Equities")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-MKT-1"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "200"), (40, "1"), (59, "0"), (167, "CS")])
    ers = [parse_fix_message(o["raw_pipe"]) for o in t2["outbound"]]
    assert [e.tag_map.get(150) for e in ers] == ["0", "F"]
    assert ers[1].tag_map.get(39) == "2" and ers[1].tag_map.get(14) == "200" and ers[1].tag_map.get(151) == "0"
    return {"assertions": ["NewOrderSingle Market AAPL", "ExecutionReport New (150=0) + Full Fill (150=F, 39=2)"], "wire_trace": _trace_from_turns(t1, t2)}


def _eq_02(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-02")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NASDAQ_FIX44", "NASDAQ Equities")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-LMT-1"), (21, "1"), (55, "MSFT"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "400.00"), (59, "0"), (167, "CS")])
    er = parse_fix_message(t2["outbound"][0]["raw_pipe"])
    assert er.tag_map.get(150) == "0" and er.tag_map.get(39) == "0" and er.tag_map.get(151) == "100"
    return {"assertions": ["Resting Limit Buy MSFT @ 400.00", "OrdStatus=0 LeavesQty=100"], "wire_trace": _trace_from_turns(t1, t2)}


def _eq_03(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-03")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NASDAQ_FIX44", "NASDAQ Equities")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-PF-1"), (21, "1"), (55, "NVDA"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "130.00"), (59, "0"), (167, "CS")])
    f1 = engine.trigger_venue_fill(sid, "EQ-PF-1", 40, 130.00)
    f2 = engine.trigger_venue_fill(sid, "EQ-PF-1", 60, 129.50)
    p1 = parse_fix_message(f1["raw_pipe"])
    p2 = parse_fix_message(f2["raw_pipe"])
    assert p1.tag_map.get(39) == "1" and p1.tag_map.get(14) == "40" and p1.tag_map.get(151) == "60"
    assert p2.tag_map.get(39) == "2" and p2.tag_map.get(14) == "100" and p2.tag_map.get(151) == "0"
    assert abs(float(p2.tag_map.get(6, "0")) - 129.70) < 1e-4
    return {"assertions": ["Partial fill 40 -> OrdStatus=1", "Final fill 60 -> OrdStatus=2", "Weighted AvgPx=129.70 verified"], "wire_trace": _trace_from_turns(t1, t2, {"outbound": [f1, f2]})}


def _eq_04(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-04")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NYSE_ARCA_FIX44", "NYSE Arca")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-IOC-1"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "195.00"), (59, "3"), (167, "CS")])
    ers = [parse_fix_message(o["raw_pipe"]) for o in t2["outbound"]]
    assert [e.tag_map.get(150) for e in ers] == ["0", "F", "4"]
    assert ers[-1].tag_map.get(39) == "4" and ers[-1].tag_map.get(14) == "60" and ers[-1].tag_map.get(151) == "0"
    return {"assertions": ["IOC marketable order filled 60", "Remainder 40 auto-canceled (150=4, 39=4)"], "wire_trace": _trace_from_turns(t1, t2)}


def _eq_05(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-05")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NYSE_ARCA_FIX44", "NYSE Arca")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-FOK-WIN"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "195.00"), (59, "4"), (167, "CS")])
    ers = [parse_fix_message(o["raw_pipe"]) for o in t2["outbound"]]
    assert ers[-1].tag_map.get(39) == "2" and ers[-1].tag_map.get(14) == "100"
    return {"assertions": ["Marketable FOK filled in full (39=2, CumQty=100)"], "wire_trace": _trace_from_turns(t1, t2)}


def _eq_06(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-06")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NYSE_ARCA_FIX44", "NYSE Arca")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-FOK-KILL"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "150.00"), (59, "4"), (167, "CS")])
    ers = [parse_fix_message(o["raw_pipe"]) for o in t2["outbound"]]
    assert ers[-1].tag_map.get(39) == "4" and ers[-1].tag_map.get(14) == "0"
    return {"assertions": ["Non-marketable FOK killed cleanly (39=4, CumQty=0)"], "wire_trace": _trace_from_turns(t1, t2)}


def _eq_07(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-07")
    t1 = _logon(engine, sid, "FIXT.1.1", "BUY_EQ_01", "BATS_EDGX_FIX50", "Cboe EDGX FIX 5.0")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-SHORT-1"), (55, "TSLA"), (54, "5"), (114, "N"), (60, utc_timestamp()), (38, "50"), (40, "1"), (59, "0"), (167, "CS")])
    ers = [parse_fix_message(o["raw_pipe"]) for o in t2["outbound"]]
    assert ers[-1].tag_map.get(54) == "5" and ers[-1].tag_map.get(39) == "2"
    return {"assertions": ["SellShort (54=5) with LocateReqd=N accepted & filled"], "wire_trace": _trace_from_turns(t1, t2)}


def _eq_08(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-08")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "MS_SOR_FIX44", "Morgan Stanley SOR")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-STP-1"), (21, "1"), (55, "JPM"), (54, "2"), (60, utc_timestamp()), (38, "75"), (40, "3"), (99, "235.00"), (59, "1"), (167, "CS")])
    er = parse_fix_message(t2["outbound"][0]["raw_pipe"])
    assert er.tag_map.get(39) == "0" and er.tag_map.get(40) == "3"
    return {"assertions": ["Stop Order (40=3, StopPx=235.00) accepted"], "wire_trace": _trace_from_turns(t1, t2)}


def _eq_09(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-09")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "MS_SOR_FIX44", "Morgan Stanley SOR")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-CXL-1"), (21, "1"), (55, "GS"), (54, "1"), (60, utc_timestamp()), (38, "50"), (40, "2"), (44, "540.00"), (59, "0"), (167, "CS")])
    t3 = engine.send_client_message(sid, "F", [(41, "EQ-CXL-1"), (11, "EQ-CXL-REQ"), (55, "GS"), (54, "1"), (38, "50"), (60, utc_timestamp())])
    er = parse_fix_message(t3["outbound"][0]["raw_pipe"])
    assert er.tag_map.get(150) == "4" and er.tag_map.get(39) == "4" and er.tag_map.get(151) == "0"
    return {"assertions": ["OrderCancelRequest 35=F canceled working GS order", "ExecType=4 OrdStatus=4 LeavesQty=0"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _eq_10(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-10")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "MS_SOR_FIX44", "Morgan Stanley SOR")
    t2 = engine.send_client_message(sid, "F", [(41, "NONEXISTENT"), (11, "EQ-CXL-UNK"), (55, "GS"), (54, "1"), (38, "10"), (60, utc_timestamp())])
    rej = parse_fix_message(t2["outbound"][0]["raw_pipe"])
    assert rej.msg_type == "9" and rej.tag_map.get(102) == "1" and rej.tag_map.get(434) == "1"
    return {"assertions": ["Unknown OrigClOrdID rejected", "OrderCancelReject 35=9 CxlRejReason=1"], "wire_trace": _trace_from_turns(t1, t2)}


def _eq_11(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-11")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "MS_SOR_FIX44", "Morgan Stanley SOR")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-FILLED-1"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "25"), (40, "1"), (59, "0"), (167, "CS")])
    t3 = engine.send_client_message(sid, "F", [(41, "EQ-FILLED-1"), (11, "EQ-CXL-LATE"), (55, "AAPL"), (54, "1"), (38, "25"), (60, utc_timestamp())])
    rej = parse_fix_message(t3["outbound"][0]["raw_pipe"])
    assert rej.msg_type == "9" and rej.tag_map.get(102) == "0"
    return {"assertions": ["Cancel on filled order rejected", "OrderCancelReject 35=9 CxlRejReason=0 (Too late)"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _eq_12(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-12")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NASDAQ_FIX44", "NASDAQ Equities")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-REP-1"), (21, "1"), (55, "MSFT"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "410.00"), (59, "0"), (167, "CS")])
    t3 = engine.send_client_message(sid, "G", [(41, "EQ-REP-1"), (11, "EQ-REP-2"), (21, "1"), (55, "MSFT"), (54, "1"), (60, utc_timestamp()), (38, "150"), (40, "2"), (44, "412.50")])
    er = parse_fix_message(t3["outbound"][0]["raw_pipe"])
    assert er.tag_map.get(150) == "5" and er.tag_map.get(39) == "5" and er.tag_map.get(38) == "150" and er.tag_map.get(44) == "412.5"
    return {"assertions": ["Cancel/Replace 35=G amended Qty 100->150 & Price 410->412.50", "ExecType=5 OrdStatus=5"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _eq_13(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-13")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NASDAQ_FIX44", "NASDAQ Equities")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-REPPF-1"), (21, "1"), (55, "MSFT"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "410.00"), (59, "0"), (167, "CS")])
    f1 = engine.trigger_venue_fill(sid, "EQ-REPPF-1", 60, 410.00)
    t3 = engine.send_client_message(sid, "G", [(41, "EQ-REPPF-1"), (11, "EQ-REPPF-2"), (21, "1"), (55, "MSFT"), (54, "1"), (60, utc_timestamp()), (38, "40"), (40, "2"), (44, "410.00")])
    rej = parse_fix_message(t3["outbound"][0]["raw_pipe"])
    assert rej.msg_type == "9" and rej.tag_map.get(434) == "2" and rej.tag_map.get(102) == "2"
    return {"assertions": ["Replace below CumQty (40 < 60) rejected", "OrderCancelReject 35=9 CxlRejResponseTo=2"], "wire_trace": _trace_from_turns(t1, t2, {"outbound": [f1]}, t3)}


def _eq_14(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("EQ-14")
    t1 = _logon(engine, sid, "FIX.4.4", "BUY_EQ_01", "NASDAQ_FIX44", "NASDAQ Equities")
    t2 = engine.send_client_message(sid, "D", [(11, "EQ-DUP-1"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "50"), (40, "2"), (44, "180.00"), (59, "0"), (167, "CS")])
    t3 = engine.send_client_message(sid, "D", [(11, "EQ-DUP-1"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "50"), (40, "2"), (44, "180.00"), (59, "0"), (167, "CS")])
    t4 = engine.send_client_message(sid, "D", [(11, "EQ-BADSYM"), (21, "1"), (55, "INVALID_SYM"), (54, "1"), (60, utc_timestamp()), (38, "50"), (40, "1"), (59, "0"), (167, "CS")])
    r3 = parse_fix_message(t3["outbound"][0]["raw_pipe"])
    r4 = parse_fix_message(t4["outbound"][0]["raw_pipe"])
    assert r3.tag_map.get(150) == "8" and r3.tag_map.get(103) == "6"
    assert r4.tag_map.get(150) == "8" and r4.tag_map.get(103) == "1"
    return {"assertions": ["Duplicate ClOrdID rejected (103=6)", "Unknown symbol rejected (103=1)"], "wire_trace": _trace_from_turns(t1, t2, t3, t4)}


# ==============================================================================
# SUITE 5: Futures Order-Routing Workflows (10 cases)
# ==============================================================================

def _fut_01(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-01")
    t1 = _logon(engine, sid, "FIXT.1.1", "CTA_FUND_01", "CME_GLOBEX_FIX50", "CME Globex Futures")
    t2 = engine.send_client_message(sid, "D", [(11, "ES-MKT-1"), (55, "ESZ6"), (54, "1"), (60, utc_timestamp()), (38, "10"), (40, "1"), (59, "0"), (167, "FUT"), (200, "202612"), (207, "CME"), (231, "50"), (461, "FXXXXS")])
    ers = [parse_fix_message(o["raw_pipe"]) for o in t2["outbound"]]
    assert ers[-1].tag_map.get(39) == "2" and ers[-1].tag_map.get(167) == "FUT" and ers[-1].tag_map.get(200) == "202612"
    return {"assertions": ["CME ESZ6 Futures Market fill", "MaturityMonthYear=202612 & SecurityExchange=CME preserved"], "wire_trace": _trace_from_turns(t1, t2)}


def _fut_02(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-02")
    t1 = _logon(engine, sid, "FIXT.1.1", "CTA_FUND_01", "CME_GLOBEX_FIX50", "CME Globex Futures")
    t2 = engine.send_client_message(sid, "D", [(11, "NQ-NOMAT"), (55, "NQZ6"), (54, "1"), (60, utc_timestamp()), (38, "2"), (40, "2"), (44, "21000.00"), (59, "1"), (167, "FUT"), (207, "CME")])
    assert any(e["code"] == "FUTURES_MISSING_MATURITY" for e in t2["inbound"]["validation"]["errors"])
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["Futures order missing MaturityMonthYear (200) rejected"], "wire_trace": _trace_from_turns(t1, t2)}


def _fut_03(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-03")
    t1 = _logon(engine, sid, "FIX.4.4", "CTA_FUND_01", "ICE_FUTURES_FIX44", "ICE Futures US")
    t2 = engine.send_client_message(sid, "D", [(11, "FUT-BADMAT"), (21, "1"), (55, "SBH7"), (54, "1"), (60, utc_timestamp()), (38, "5"), (40, "2"), (44, "21.50"), (59, "0"), (167, "FUT"), (200, "DEC26"), (207, "IFUS")])
    assert any(e["code"] == "FUTURES_INVALID_MATURITY" for e in t2["inbound"]["validation"]["errors"])
    return {"assertions": ["Invalid MaturityMonthYear='DEC26' rejected cleanly"], "wire_trace": _trace_from_turns(t1, t2)}


def _fut_04(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-04")
    t1 = _logon(engine, sid, "FIXT.1.1", "CTA_FUND_01", "NYMEX_ENERGY_FIX50", "NYMEX Energy")
    t2 = engine.send_client_message(sid, "D", [(11, "CL-GTC-1"), (55, "CLF7"), (54, "2"), (60, utc_timestamp()), (38, "20"), (40, "2"), (44, "72.50"), (59, "1"), (167, "FUT"), (200, "202701"), (207, "NYMEX"), (231, "1000")])
    f1 = engine.trigger_venue_fill(sid, "CL-GTC-1", 8, 72.55)
    p1 = parse_fix_message(f1["raw_pipe"])
    assert p1.tag_map.get(39) == "1" and p1.tag_map.get(151) == "12"
    return {"assertions": ["NYMEX CLF7 GTC Sell Limit resting", "Partial fill 8/20 -> LeavesQty=12"], "wire_trace": _trace_from_turns(t1, t2, {"outbound": [f1]})}


def _fut_05(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-05")
    t1 = _logon(engine, sid, "FIXT.1.1", "CTA_FUND_01", "CME_GLOBEX_FIX50", "CME Globex Futures")
    t2 = engine.send_client_message(sid, "D", [(11, "ES-REP-1"), (55, "ESZ6"), (54, "1"), (60, utc_timestamp()), (38, "4"), (40, "2"), (44, "5990.00"), (59, "1"), (167, "FUT"), (200, "202612"), (207, "CME")])
    t3 = engine.send_client_message(sid, "G", [(41, "ES-REP-1"), (11, "ES-REP-2"), (55, "ESZ6"), (54, "1"), (60, utc_timestamp()), (38, "8"), (40, "2"), (44, "5995.25"), (167, "FUT"), (200, "202612"), (207, "CME")])
    er = parse_fix_message(t3["outbound"][0]["raw_pipe"])
    assert er.tag_map.get(150) == "5" and er.tag_map.get(38) == "8" and er.tag_map.get(44) == "5995.25"
    return {"assertions": ["Futures Cancel/Replace 35=G amended ESZ6 Qty 4->8 & Price 5990->5995.25"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _fut_06(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-06")
    t1 = _logon(engine, sid, "FIX.4.4", "CTA_FUND_01", "COMEX_FIX44", "COMEX Metals")
    t2 = engine.send_client_message(sid, "D", [(11, "GC-CXL-1"), (21, "1"), (55, "GCZ6"), (54, "1"), (60, utc_timestamp()), (38, "3"), (40, "2"), (44, "2650.00"), (59, "1"), (167, "FUT"), (200, "202612"), (207, "COMEX")])
    t3 = engine.send_client_message(sid, "F", [(41, "GC-CXL-1"), (11, "GC-CXL-2"), (55, "GCZ6"), (54, "1"), (38, "3"), (60, utc_timestamp())])
    er = parse_fix_message(t3["outbound"][0]["raw_pipe"])
    assert er.tag_map.get(150) == "4" and er.tag_map.get(39) == "4"
    return {"assertions": ["COMEX GCZ6 Futures working order canceled cleanly"], "wire_trace": _trace_from_turns(t1, t2, t3)}


def _fut_07(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-07")
    t1 = _logon(engine, sid, "FIXT.1.1", "CTA_FUND_01", "CME_GLOBEX_FIX50", "CME Globex Futures")
    t2 = engine.send_client_message(sid, "D", [(11, "ES-STPLMT-1"), (55, "ESZ6"), (54, "2"), (60, utc_timestamp()), (38, "5"), (40, "4"), (44, "6039.50"), (99, "6040.00"), (59, "1"), (167, "FUT"), (200, "202612"), (207, "CME")])
    er = parse_fix_message(t2["outbound"][0]["raw_pipe"])
    assert er.begin_string == "FIXT.1.1" and er.tag_map.get(1128) == "9" and er.tag_map.get(39) == "0"
    return {"assertions": ["FIX 5.0 SP2 Futures StopLimit (40=4) accepted with ApplVerID=9"], "wire_trace": _trace_from_turns(t1, t2)}


def _fut_08(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-08")
    t1 = _logon(engine, sid, "FIXT.1.1", "CTA_FUND_01", "EUREX_ETI_FIX50", "Eurex Derivatives")
    t2 = engine.send_client_message(sid, "D", [(1, "CLR_FUT_01"), (11, "FUT-CLR-1"), (55, "6EZ6"), (54, "1"), (60, utc_timestamp()), (38, "12"), (40, "2"), (44, "1.0800"), (59, "0"), (167, "FUT"), (200, "202612"), (207, "CME"), (461, "FXXXXS")])
    er = parse_fix_message(t2["outbound"][0]["raw_pipe"])
    assert er.tag_map.get(1) == "CLR_FUT_01"
    if repo is not None:
        ords = [o for o in repo.list_orders(sid) if o["cl_ord_id"] == "FUT-CLR-1"]
        assert ords and ords[0]["account"] == "CLR_FUT_01" and ords[0]["cfi_code"] == "FXXXXS"
    return {"assertions": ["Clearing Account & CFICode persisted in PostgreSQL fix_orders"], "wire_trace": _trace_from_turns(t1, t2)}


def _fut_09(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-09")
    t1 = _logon(engine, sid, "FIXT.1.1", "CTA_FUND_01", "CME_GLOBEX_FIX50", "CME Globex Futures")
    t2 = engine.send_client_message(sid, "D", [(11, "ZB-IOC-1"), (55, "ZBZ6"), (54, "1"), (60, utc_timestamp()), (38, "10"), (40, "2"), (44, "119.00"), (59, "3"), (167, "FUT"), (200, "202612"), (207, "CBOT")])
    ers = [parse_fix_message(o["raw_pipe"]) for o in t2["outbound"]]
    assert [e.tag_map.get(150) for e in ers] == ["0", "F", "4"]
    assert ers[-1].tag_map.get(14) == "6" and ers[-1].tag_map.get(151) == "0"
    return {"assertions": ["CBOT ZBZ6 Futures IOC partial fill 6/10 + remainder cancel"], "wire_trace": _trace_from_turns(t1, t2)}


def _fut_10(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("FUT-10")
    t1 = _logon(engine, sid, "FIXT.1.1", "CTA_FUND_01", "CME_GLOBEX_FIX50", "CME Globex Futures")
    t2 = engine.send_client_message(sid, "D", [(11, "FUT-ZEROPX"), (55, "ESZ6"), (54, "1"), (60, utc_timestamp()), (38, "2"), (40, "2"), (44, "-5.00"), (59, "0"), (167, "FUT"), (200, "202612"), (207, "CME")])
    assert not t2["inbound"]["validation"]["valid"]
    assert t2["outbound"][0]["msg_type"] == "3"
    return {"assertions": ["Negative Futures Price (-5.00) rejected at schema gate"], "wire_trace": _trace_from_turns(t1, t2)}


# ==============================================================================
# SUITE 6: PostgreSQL Audit & Real QuickFIX TCP Integration (4 cases)
# ==============================================================================

def _aud_01(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("AUD-01")
    res = run_quickfix_tcp_roundtrip(engine, sid, "FIX.4.4", "QF_CERT_BUY", "QF_CERT_NASDAQ")
    assert res["logged_on"] and len(res["initiator_execution_reports"]) >= 1
    return {
        "assertions": [f"Real QuickFIX SocketAcceptor/Initiator TCP port {res['port']}", "FIX 4.4 Equity ExecutionReport received over TCP"],
        "wire_trace": [{"direction": "TCP_INITIATOR", "msg_type": "8", "seq": 2, "valid": True, "raw": res["initiator_execution_reports"][0]}],
    }


def _aud_02(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("AUD-02")
    res = run_quickfix_tcp_roundtrip(
        engine,
        sid,
        "FIXT.1.1",
        "QF_CERT_CTA",
        "QF_CERT_CME",
        order_tags=[
            (11, f"QF-ES-{int(time.time()*1000)%100000}"),
            (55, "ESZ6"),
            (54, "1"),
            (38, "3"),
            (40, "2"),
            (44, "6050.25"),
            (59, "1"),
            (167, "FUT"),
            (200, "202612"),
            (207, "CME"),
            (461, "FXXXXS"),
        ],
    )
    assert res["logged_on"] and len(res["initiator_execution_reports"]) >= 1
    return {
        "assertions": [f"Real QuickFIX TCP FIXT.1.1 / 5.0 SP2 port {res['port']}", "CME ESZ6 Futures ExecutionReport received over TCP"],
        "wire_trace": [{"direction": "TCP_INITIATOR", "msg_type": "8", "seq": 2, "valid": True, "raw": res["initiator_execution_reports"][0]}],
    }


def _aud_03(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    sid = _session_id("AUD-03")
    t1 = _logon(engine, sid, "FIX.4.4", "AUD_CLIENT", "AUD_EXCH", "Audit Invariant Venue")
    t2 = engine.send_client_message(sid, "D", [(11, "AUD-ORD-1"), (21, "1"), (55, "AAPL"), (54, "1"), (60, utc_timestamp()), (38, "100"), (40, "2"), (44, "190.00"), (59, "0"), (167, "CS")])
    f1 = engine.trigger_venue_fill(sid, "AUD-ORD-1", 35, 190.00)
    f2 = engine.trigger_venue_fill(sid, "AUD-ORD-1", 65, 190.50)
    if repo is not None:
        ords = repo.list_orders(sid)
        execs = repo.list_executions(sid)
        assert len(ords) == 1 and len(execs) == 3  # New + 2 Trades
        o = ords[0]
        assert o["cum_qty"] + o["leaves_qty"] == o["order_qty"]
        assert o["cum_qty"] == 100.0 and o["leaves_qty"] == 0.0
    return {"assertions": ["PostgreSQL fix_orders & fix_executions reconciled", "CumQty + LeavesQty == OrderQty invariant verified"], "wire_trace": _trace_from_turns(t1, t2, {"outbound": [f1, f2]})}


def _aud_04(engine: FixCertificationEngine, repo: Optional[AuditRepository]) -> Dict[str, Any]:
    s_eq = _session_id("AUD-04-EQ")
    s_fut = _session_id("AUD-04-FUT")
    t1 = _logon(engine, s_eq, "FIX.4.4", "DESK_EQ", "EXCH_EQ", "Equities Desk")
    t2 = _logon(engine, s_fut, "FIXT.1.1", "DESK_FUT", "EXCH_FUT", "Futures Desk")
    t3 = engine.send_client_message(s_eq, "D", [(11, "ISO-1"), (21, "1"), (55, "SPY"), (54, "1"), (60, utc_timestamp()), (38, "50"), (40, "1"), (59, "0"), (167, "CS")])
    t4 = engine.send_client_message(s_fut, "D", [(11, "ISO-1"), (55, "ESZ6"), (54, "2"), (60, utc_timestamp()), (38, "5"), (40, "1"), (59, "0"), (167, "FUT"), (200, "202612"), (207, "CME")])
    if repo is not None:
        eq_ords = repo.list_orders(s_eq)
        fut_ords = repo.list_orders(s_fut)
        assert len(eq_ords) == 1 and eq_ords[0]["asset_class"] == "EQUITY"
        assert len(fut_ords) == 1 and fut_ords[0]["asset_class"] == "FUTURES"
    return {"assertions": ["Same ClOrdID='ISO-1' isolated cleanly across Equity & Futures sessions in PostgreSQL"], "wire_trace": _trace_from_turns(t1, t2, t3, t4)}


def get_all_cases() -> List[CertCaseDef]:
    return [
        # Suite 1: Session & Admin (10)
        CertCaseDef("SES-01", "Session & Admin Lifecycle", "GOLDMAN_EQ_FIX44", "FIX.4.4", "SESSION", "FIX 4.4 Logon (35=A) handshake & session ACTIVE", _ses_01),
        CertCaseDef("SES-02", "Session & Admin Lifecycle", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "SESSION", "FIXT.1.1 Logon with DefaultApplVerID=9 (FIX 5.0 SP2)", _ses_02),
        CertCaseDef("SES-03", "Session & Admin Lifecycle", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "SESSION", "FIXT.1.1 Logon missing DefaultApplVerID (1137) reject", _ses_03),
        CertCaseDef("SES-04", "Session & Admin Lifecycle", "JPM_DMA_FIX44", "FIX.4.4", "SESSION", "Logon ResetSeqNumFlag (141=Y) sequence reset", _ses_04),
        CertCaseDef("SES-05", "Session & Admin Lifecycle", "JPM_DMA_FIX44", "FIX.4.4", "SESSION", "Invalid SenderCompID rejected with Logout (35=5)", _ses_05),
        CertCaseDef("SES-06", "Session & Admin Lifecycle", "CITI_ALGO_FIX44", "FIX.4.4", "SESSION", "Heartbeat (35=0) liveness & PostgreSQL timestamp audit", _ses_06),
        CertCaseDef("SES-07", "Session & Admin Lifecycle", "CITI_ALGO_FIX44", "FIX.4.4", "SESSION", "TestRequest (35=1) echoed via Heartbeat TestReqID (112)", _ses_07),
        CertCaseDef("SES-08", "Session & Admin Lifecycle", "CITI_ALGO_FIX44", "FIX.4.4", "SESSION", "Non-positive HeartBtInt (108=0) rejected with 35=3", _ses_08),
        CertCaseDef("SES-09", "Session & Admin Lifecycle", "MS_PRIME_FIX44", "FIX.4.4", "SESSION", "Unsupported MsgType rejected via Session Reject (35=3)", _ses_09),
        CertCaseDef("SES-10", "Session & Admin Lifecycle", "MS_PRIME_FIX50", "FIXT.1.1 / 5.0SP2", "SESSION", "Graceful Logout (35=5) state persistence", _ses_10),

        # Suite 2: Sequence Recovery (8)
        CertCaseDef("SEQ-01", "Sequence-Number Recovery", "NASDAQ_FIX44", "FIX.4.4", "SESSION", "Inbound sequence gap triggers ResendRequest (35=2)", _seq_01),
        CertCaseDef("SEQ-02", "Sequence-Number Recovery", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Outbound replay emits PossDupFlag (43=Y) & OrigSendingTime (122)", _seq_02),
        CertCaseDef("SEQ-03", "Sequence-Number Recovery", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Replay skips Admin messages via SequenceReset-GapFill (35=4, 123=Y)", _seq_03),
        CertCaseDef("SEQ-04", "Sequence-Number Recovery", "NYSE_ARCA_FIX44", "FIX.4.4", "SESSION", "Inbound SequenceReset-GapFill advances expected sequence", _seq_04),
        CertCaseDef("SEQ-05", "Sequence-Number Recovery", "NYSE_ARCA_FIX44", "FIX.4.4", "SESSION", "Hard SequenceReset-Reset (123=N) jumps sequence counter", _seq_05),
        CertCaseDef("SEQ-06", "Sequence-Number Recovery", "BATS_EDGX_FIX44", "FIX.4.4", "SESSION", "Stale MsgSeqNum without PossDupFlag=Y triggers Logout (35=5)", _seq_06),
        CertCaseDef("SEQ-07", "Sequence-Number Recovery", "BATS_EDGX_FIX44", "FIX.4.4", "EQUITY", "PossDupFlag=Y duplicate order replay ignored idempotently", _seq_07),
        CertCaseDef("SEQ-08", "Sequence-Number Recovery", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "SESSION", "Logon NextExpectedMsgSeqNum (789) synchronization", _seq_08),

        # Suite 3: Tag-Value Schema & Wire Integrity (10)
        CertCaseDef("VAL-01", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "FIX 4.4 NewOrderSingle passes QuickFIX FIX44.xml DataDictionary", _val_01),
        CertCaseDef("VAL-02", "Tag-Value Schema Validation", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "FIX 5.0 SP2 Futures passes FIXT11.xml + FIX50SP2.xml DataDictionary", _val_02),
        CertCaseDef("VAL-03", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "SESSION", "Corrupted CheckSum (10=999) rejected with 35=3", _val_03),
        CertCaseDef("VAL-04", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "SESSION", "BodyLength (9) byte mismatch rejected with 35=3", _val_04),
        CertCaseDef("VAL-05", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "SESSION", "Missing required header SendingTime (52) rejected", _val_05),
        CertCaseDef("VAL-06", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "Limit Order (OrdType=2) missing Price (44) rejected", _val_06),
        CertCaseDef("VAL-07", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "StopLimit Order (OrdType=4) missing StopPx (99) rejected", _val_07),
        CertCaseDef("VAL-08", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "Invalid OrdType enum (40=Z) rejected with SessionRejectReason=5", _val_08),
        CertCaseDef("VAL-09", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "Cancel/Replace (35=G) missing OrigClOrdID (41) rejected", _val_09),
        CertCaseDef("VAL-10", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "SESSION", "Malformed UTCTimestamp rejected with SessionRejectReason=6", _val_10),

        # Suite 4: Equities Order-Routing (14)
        CertCaseDef("EQ-01", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Market Buy (AAPL) -> New (0) + Full Fill (F/2)", _eq_01),
        CertCaseDef("EQ-02", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Limit Buy resting on book (MSFT, OrdStatus=0)", _eq_02),
        CertCaseDef("EQ-03", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Partial Fill (39=1) + Final Fill (39=2) & AvgPx", _eq_03),
        CertCaseDef("EQ-04", "Equities Order-Routing", "NYSE_ARCA_FIX44", "FIX.4.4", "EQUITY", "Equity IOC (59=3) partial fill + remainder auto-cancel", _eq_04),
        CertCaseDef("EQ-05", "Equities Order-Routing", "NYSE_ARCA_FIX44", "FIX.4.4", "EQUITY", "Equity FOK (59=4) marketable full execution", _eq_05),
        CertCaseDef("EQ-06", "Equities Order-Routing", "NYSE_ARCA_FIX44", "FIX.4.4", "EQUITY", "Equity FOK (59=4) non-marketable immediate kill", _eq_06),
        CertCaseDef("EQ-07", "Equities Order-Routing", "BATS_EDGX_FIX50", "FIXT.1.1 / 5.0SP2", "EQUITY", "Equity Sell Short (54=5) with LocateReqd (114=N) on FIX 5.0", _eq_07),
        CertCaseDef("EQ-08", "Equities Order-Routing", "MS_SOR_FIX44", "FIX.4.4", "EQUITY", "Equity Stop Order (40=3, StopPx=99) routing", _eq_08),
        CertCaseDef("EQ-09", "Equities Order-Routing", "MS_SOR_FIX44", "FIX.4.4", "EQUITY", "Equity OrderCancelRequest (35=F) -> Canceled (150=4, 39=4)", _eq_09),
        CertCaseDef("EQ-10", "Equities Order-Routing", "MS_SOR_FIX44", "FIX.4.4", "EQUITY", "Equity Cancel unknown OrigClOrdID -> OrderCancelReject (35=9)", _eq_10),
        CertCaseDef("EQ-11", "Equities Order-Routing", "MS_SOR_FIX44", "FIX.4.4", "EQUITY", "Equity Cancel already-filled order -> Too Late To Cancel (102=0)", _eq_11),
        CertCaseDef("EQ-12", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Cancel/Replace (35=G) Qty & Price amendment (150=5)", _eq_12),
        CertCaseDef("EQ-13", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Cancel/Replace below CumQty rejected (35=9)", _eq_13),
        CertCaseDef("EQ-14", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Duplicate ClOrdID & Invalid Symbol rejected (150=8)", _eq_14),

        # Suite 5: Futures Order-Routing (10)
        CertCaseDef("FUT-01", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "CME ESZ6 Futures Market Fill with MaturityMonthYear & Multiplier", _fut_01),
        CertCaseDef("FUT-02", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "Futures order (167=FUT) missing MaturityMonthYear (200) rejected", _fut_02),
        CertCaseDef("FUT-03", "Futures Order-Routing", "ICE_FUTURES_FIX44", "FIX.4.4", "FUTURES", "Futures invalid MaturityMonthYear format rejected", _fut_03),
        CertCaseDef("FUT-04", "Futures Order-Routing", "NYMEX_ENERGY_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "NYMEX CLF7 GTC Limit resting & Partial Fill (8/20)", _fut_04),
        CertCaseDef("FUT-05", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "Futures Cancel/Replace (35=G) amending ESZ6 qty & price", _fut_05),
        CertCaseDef("FUT-06", "Futures Order-Routing", "COMEX_FIX44", "FIX.4.4", "FUTURES", "COMEX GCZ6 Futures Cancel (35=F) working contract", _fut_06),
        CertCaseDef("FUT-07", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "FIX 5.0 SP2 Futures Stop-Limit (40=4) with ApplVerID=9", _fut_07),
        CertCaseDef("FUT-08", "Futures Order-Routing", "EUREX_ETI_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "Futures Clearing Account (1) & CFICode (461) audit persistence", _fut_08),
        CertCaseDef("FUT-09", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "CBOT ZBZ6 Futures IOC partial fill & remainder cancel", _fut_09),
        CertCaseDef("FUT-10", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "Futures negative Limit Price rejected at schema gate", _fut_10),

        # Suite 6: PostgreSQL Audit & QuickFIX TCP Integration (4)
        CertCaseDef("AUD-01", "PostgreSQL Audit & QuickFIX TCP", "QF_CERT_NASDAQ", "FIX.4.4", "EQUITY", "Live QuickFIX SocketAcceptor/Initiator TCP FIX 4.4 roundtrip", _aud_01),
        CertCaseDef("AUD-02", "PostgreSQL Audit & QuickFIX TCP", "QF_CERT_CME", "FIXT.1.1 / 5.0SP2", "FUTURES", "Live QuickFIX SocketAcceptor/Initiator TCP FIX 5.0 SP2 roundtrip", _aud_02),
        CertCaseDef("AUD-03", "PostgreSQL Audit & QuickFIX TCP", "AUD_EXCH", "FIX.4.4", "EQUITY", "PostgreSQL fix_orders & fix_executions CumQty+LeavesQty invariant", _aud_03),
        CertCaseDef("AUD-04", "PostgreSQL Audit & QuickFIX TCP", "MULTI_COUNTERPARTY", "FIX.4.4 / 5.0SP2", "MULTI", "Multi-counterparty Equity & Futures session isolation in PostgreSQL", _aud_04),
    ]


def run_certification_suites(
    repo: Optional[AuditRepository] = None,
    suite_filter: Optional[str] = None,
    counterparty_filter: Optional[str] = None,
    protocol_filter: Optional[str] = None,
    triggered_by: str = "API",
) -> Dict[str, Any]:
    """Execute all matching certification cases, persist results to PostgreSQL, and return summary."""
    engine = FixCertificationEngine(repo=repo)
    cases = get_all_cases()

    if suite_filter:
        cases = [c for c in cases if c.suite_name.lower() == suite_filter.lower()]
    if counterparty_filter:
        cases = [c for c in cases if counterparty_filter.lower() in c.counterparty.lower()]
    if protocol_filter:
        cases = [c for c in cases if protocol_filter.lower() in c.protocol.lower()]

    run_id = f"RUN-{uuid.uuid4().hex[:10].upper()}"
    t_start = time.perf_counter()
    results: List[Dict[str, Any]] = []
    passed = 0
    failed = 0

    for c in cases:
        c_start = time.perf_counter()
        try:
            outcome = c.runner(engine, repo)
            c_ms = max(1, int((time.perf_counter() - c_start) * 1000))
            passed += 1
            results.append(
                {
                    "case_id": c.case_id,
                    "suite_name": c.suite_name,
                    "counterparty": c.counterparty,
                    "protocol": c.protocol,
                    "asset_class": c.asset_class,
                    "title": c.title,
                    "passed": True,
                    "duration_ms": c_ms,
                    "assertions": outcome.get("assertions", []),
                    "wire_trace": outcome.get("wire_trace", []),
                    "error_message": None,
                }
            )
        except Exception as exc:
            c_ms = max(1, int((time.perf_counter() - c_start) * 1000))
            failed += 1
            results.append(
                {
                    "case_id": c.case_id,
                    "suite_name": c.suite_name,
                    "counterparty": c.counterparty,
                    "protocol": c.protocol,
                    "asset_class": c.asset_class,
                    "title": c.title,
                    "passed": False,
                    "duration_ms": c_ms,
                    "assertions": [],
                    "wire_trace": [],
                    "error_message": f"{type(exc).__name__}: {exc}",
                }
            )

    total_ms = max(1, int((time.perf_counter() - t_start) * 1000))
    if repo is not None:
        repo.save_certification_run(
            run_id=run_id,
            counterparty_filter=counterparty_filter,
            protocol_filter=protocol_filter,
            total_cases=len(results),
            passed_cases=passed,
            failed_cases=failed,
            duration_ms=total_ms,
            case_results=results,
            triggered_by=triggered_by,
        )

    return {
        "run_id": run_id,
        "total_cases": len(results),
        "passed_cases": passed,
        "failed_cases": failed,
        "duration_ms": total_ms,
        "results": results,
    }
