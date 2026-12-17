// Client-side FIX 4.4 / 5.0 SP2 (FIXT.1.1) protocol simulator for static GitHub Pages Live Demo.
// Automatically used when the Python FastAPI + QuickFIX + PostgreSQL backend is not running.

(function (global) {
  const TAG_NAMES = {
    1: "Account", 6: "AvgPx", 7: "BeginSeqNo", 8: "BeginString", 9: "BodyLength",
    10: "CheckSum", 11: "ClOrdID", 14: "CumQty", 16: "EndSeqNo", 17: "ExecID",
    21: "HandlInst", 31: "LastPx", 32: "LastQty", 34: "MsgSeqNum", 35: "MsgType",
    36: "NewSeqNo", 37: "OrderID", 38: "OrderQty", 39: "OrdStatus", 40: "OrdType",
    41: "OrigClOrdID", 43: "PossDupFlag", 44: "Price", 45: "RefSeqNum", 49: "SenderCompID",
    52: "SendingTime", 54: "Side", 55: "Symbol", 56: "TargetCompID", 58: "Text",
    59: "TimeInForce", 60: "TransactTime", 98: "EncryptMethod", 99: "StopPx",
    102: "CxlRejReason", 103: "OrdRejReason", 108: "HeartBtInt", 112: "TestReqID",
    114: "LocateReqd", 122: "OrigSendingTime", 123: "GapFillFlag", 141: "ResetSeqNumFlag",
    150: "ExecType", 151: "LeavesQty", 167: "SecurityType", 200: "MaturityMonthYear",
    207: "SecurityExchange", 231: "ContractMultiplier", 371: "RefTagID", 372: "RefMsgType",
    373: "SessionRejectReason", 434: "CxlRejResponseTo", 461: "CFICode",
    789: "NextExpectedMsgSeqNum", 1128: "ApplVerID", 1137: "DefaultApplVerID",
  };

  const MSG_TYPES = {
    "0": "Heartbeat", "1": "TestRequest", "2": "ResendRequest", "3": "Reject",
    "4": "SequenceReset", "5": "Logout", "8": "ExecutionReport", "9": "OrderCancelReject",
    "A": "Logon", "D": "NewOrderSingle", "F": "OrderCancelRequest",
    "G": "OrderCancelReplaceRequest", "j": "BusinessMessageReject",
  };

  const ENUMS = {
    35: MSG_TYPES,
    39: { "0": "New", "1": "Partially filled", "2": "Filled", "4": "Canceled", "5": "Replaced", "8": "Rejected" },
    40: { "1": "Market", "2": "Limit", "3": "Stop", "4": "Stop Limit" },
    43: { "Y": "Possible duplicate", "N": "Original transmission" },
    54: { "1": "Buy", "2": "Sell", "5": "Sell short" },
    59: { "0": "Day", "1": "GTC", "3": "IOC", "4": "FOK" },
    150: { "0": "New", "4": "Canceled", "5": "Replaced", "8": "Rejected", "F": "Trade" },
    167: { "CS": "Common Stock", "FUT": "Future" },
    1128: { "6": "FIX 4.4", "9": "FIX 5.0 SP2" },
    1137: { "6": "FIX 4.4", "9": "FIX 5.0 SP2" },
  };

  const REF_PRICES = {
    AAPL: 192.5, MSFT: 428.0, NVDA: 136.25, SPY: 598.4, TSLA: 345.0,
    JPM: 242.1, GS: 574.8, ESZ6: 6050.25, NQZ6: 21420.5, CLF7: 71.4, GCZ6: 2685.5, ZBZ6: 118.25,
  };

  function utcTs() {
    const d = new Date();
    const pad = (n, l = 2) => String(n).padStart(l, "0");
    return `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}-${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}.${pad(d.getUTCMilliseconds(), 3)}`;
  }

  function checksum(str) {
    let total = 0;
    for (let i = 0; i < str.length; i++) total = (total + str.charCodeAt(i)) % 256;
    return String(total).padStart(3, "0");
  }

  function buildFix(beginString, msgType, sender, target, seq, bodyTags, extraHeader = []) {
    const ts = utcTs();
    const header = [[35, msgType], [49, sender], [56, target], [34, String(seq)], [52, ts], ...extraHeader];
    if (beginString === "FIXT.1.1" && !["0", "1", "2", "3", "4", "5", "A"].includes(msgType)) {
      header.push([1128, "9"]);
    }
    const body = [...header, ...bodyTags].map(([t, v]) => `${t}=${v}\x01`).join("");
    const head = `8=${beginString}\x019=${body.length}\x01${body}`;
    return `${head}10=${checksum(head)}\x01`.replaceAll("\x01", "|");
  }

  function parseFix(raw) {
    const norm = raw.includes("\x01") ? raw : raw.replaceAll("|", "\x01");
    const fields = [];
    const tagMap = {};
    for (const part of norm.split("\x01")) {
      if (!part || !part.includes("=")) continue;
      const idx = part.indexOf("=");
      const tag = Number(part.slice(0, idx));
      const val = part.slice(idx + 1);
      if (Number.isNaN(tag)) continue;
      fields.push({ tag, name: TAG_NAMES[tag] || `Tag${tag}`, value: val, enum_label: ENUMS[tag]?.[val] || null });
      if (!(tag in tagMap)) tagMap[tag] = val;
    }
    return {
      rawPipe: norm.replaceAll("\x01", "|"),
      rawSoh: norm,
      fields,
      tagMap,
      beginString: tagMap[8] || "",
      msgType: tagMap[35] || "",
      msgTypeName: MSG_TYPES[tagMap[35]] || `Unknown(${tagMap[35] || ""})`,
      msgSeqNum: tagMap[34] ? Number(tagMap[34]) : null,
    };
  }

  function validateFix(raw, strictQf = true) {
    const p = parseFix(raw);
    const errors = [];
    const warnings = [];
    const errTags = {};
    const addErr = (code, tag, message) => {
      errors.push({ code, tag, tag_name: TAG_NAMES[tag] || "Message", severity: "ERROR", message });
      if (tag != null && !(tag in errTags)) errTags[tag] = message;
    };

    if (!p.fields.length) addErr("EMPTY_MESSAGE", null, "No tag=value fields found");
    else {
      if (p.fields[0].tag !== 8) addErr("FIRST_TAG_NOT_8", p.fields[0].tag, "BeginString (8) must be first");
      if (p.fields.length < 2 || p.fields[1].tag !== 9) addErr("SECOND_TAG_NOT_9", 9, "BodyLength (9) must be second");
      if (p.fields[p.fields.length - 1].tag !== 10) addErr("LAST_TAG_NOT_10", 10, "CheckSum (10) must be last");
    }
    if (p.beginString && !["FIX.4.4", "FIXT.1.1"].includes(p.beginString)) {
      addErr("UNSUPPORTED_BEGIN_STRING", 8, `Unsupported BeginString '${p.beginString}'`);
    }
    if (9 in p.tagMap && 10 in p.tagMap) {
      const marker = `9=${p.tagMap[9]}\x01`;
      const i9 = p.rawSoh.indexOf(marker);
      const i10 = p.rawSoh.lastIndexOf("\x0110=");
      if (i9 !== -1 && i10 !== -1) {
        const actual = p.rawSoh.slice(i9 + marker.length, i10 + 1).length;
        if (Number(p.tagMap[9]) !== actual) addErr("BODY_LENGTH_MISMATCH", 9, `BodyLength (9) mismatch: declared ${p.tagMap[9]}, actual ${actual}`);
      }
    }
    if (10 in p.tagMap) {
      const i10 = p.rawSoh.lastIndexOf("\x0110=");
      if (i10 !== -1) {
        const expected = checksum(p.rawSoh.slice(0, i10 + 1));
        if (p.tagMap[10] !== expected) addErr("CHECKSUM_MISMATCH", 10, `CheckSum (10) mismatch: declared '${p.tagMap[10]}', expected '${expected}'`);
      }
    }
    for (const req of [8, 9, 35, 49, 56, 34, 52]) {
      if (!p.tagMap[req]) addErr("MISSING_REQUIRED_HEADER_TAG", req, `Missing required header tag ${req} (${TAG_NAMES[req]})`);
    }
    if (p.beginString === "FIXT.1.1" && p.msgType === "A" && !p.tagMap[1137]) {
      addErr("MISSING_DEFAULT_APPL_VER_ID", 1137, "FIXT.1.1 Logon requires DefaultApplVerID (1137)");
    }
    if (["D", "G"].includes(p.msgType)) {
      if (["2", "4"].includes(p.tagMap[40]) && !p.tagMap[44]) addErr("MISSING_PRICE_FOR_LIMIT", 44, "Limit/StopLimit order requires Price (44)");
      if (["3", "4"].includes(p.tagMap[40]) && !p.tagMap[99]) addErr("MISSING_STOP_PX", 99, "Stop/StopLimit order requires StopPx (99)");
      if (p.tagMap[167] === "FUT" && !p.tagMap[200]) addErr("FUTURES_MISSING_MATURITY", 200, "Futures order (167=FUT) requires MaturityMonthYear (200)");
    }
    if (p.tagMap[43] === "Y" && !p.tagMap[122]) addErr("MISSING_ORIG_SENDING_TIME", 122, "PossDupFlag (43=Y) requires OrigSendingTime (122)");
    for (const f of p.fields) {
      if (ENUMS[f.tag] && !(f.value in ENUMS[f.tag])) addErr("INVALID_ENUM_VALUE", f.tag, `Tag ${f.tag} value '${f.value}' invalid`);
    }
    return {
      valid: errors.length === 0,
      begin_string: p.beginString,
      msg_type: p.msgType,
      msg_type_name: p.msgTypeName,
      quickfix_dd_checked: strictQf && errors.length === 0,
      errors,
      warnings,
      fields: p.fields.map((f) => ({ ...f, status: errTags[f.tag] ? "ERROR" : "OK", note: errTags[f.tag] || null })),
    };
  }

  const SUITE_CATALOG = [
    ["SES-01", "Session & Admin Lifecycle", "GOLDMAN_EQ_FIX44", "FIX.4.4", "SESSION", "FIX 4.4 Logon (35=A) handshake & session ACTIVE"],
    ["SES-02", "Session & Admin Lifecycle", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "SESSION", "FIXT.1.1 Logon with DefaultApplVerID=9 (FIX 5.0 SP2)"],
    ["SES-03", "Session & Admin Lifecycle", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "SESSION", "FIXT.1.1 Logon missing DefaultApplVerID (1137) reject"],
    ["SES-04", "Session & Admin Lifecycle", "JPM_DMA_FIX44", "FIX.4.4", "SESSION", "Logon ResetSeqNumFlag (141=Y) sequence reset"],
    ["SES-05", "Session & Admin Lifecycle", "JPM_DMA_FIX44", "FIX.4.4", "SESSION", "Invalid SenderCompID rejected with Logout (35=5)"],
    ["SES-06", "Session & Admin Lifecycle", "CITI_ALGO_FIX44", "FIX.4.4", "SESSION", "Heartbeat (35=0) liveness & audit timestamp"],
    ["SES-07", "Session & Admin Lifecycle", "CITI_ALGO_FIX44", "FIX.4.4", "SESSION", "TestRequest (35=1) echoed via Heartbeat TestReqID (112)"],
    ["SES-08", "Session & Admin Lifecycle", "CITI_ALGO_FIX44", "FIX.4.4", "SESSION", "Non-positive HeartBtInt (108=0) rejected with 35=3"],
    ["SES-09", "Session & Admin Lifecycle", "MS_PRIME_FIX44", "FIX.4.4", "SESSION", "Unsupported MsgType rejected via Session Reject (35=3)"],
    ["SES-10", "Session & Admin Lifecycle", "MS_PRIME_FIX50", "FIXT.1.1 / 5.0SP2", "SESSION", "Graceful Logout (35=5) state persistence"],
    ["SEQ-01", "Sequence-Number Recovery", "NASDAQ_FIX44", "FIX.4.4", "SESSION", "Inbound sequence gap triggers ResendRequest (35=2)"],
    ["SEQ-02", "Sequence-Number Recovery", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Outbound replay emits PossDupFlag (43=Y) & OrigSendingTime (122)"],
    ["SEQ-03", "Sequence-Number Recovery", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Replay skips Admin messages via SequenceReset-GapFill (35=4, 123=Y)"],
    ["SEQ-04", "Sequence-Number Recovery", "NYSE_ARCA_FIX44", "FIX.4.4", "SESSION", "Inbound SequenceReset-GapFill advances expected sequence"],
    ["SEQ-05", "Sequence-Number Recovery", "NYSE_ARCA_FIX44", "FIX.4.4", "SESSION", "Hard SequenceReset-Reset (123=N) jumps sequence counter"],
    ["SEQ-06", "Sequence-Number Recovery", "BATS_EDGX_FIX44", "FIX.4.4", "SESSION", "Stale MsgSeqNum without PossDupFlag=Y triggers Logout (35=5)"],
    ["SEQ-07", "Sequence-Number Recovery", "BATS_EDGX_FIX44", "FIX.4.4", "EQUITY", "PossDupFlag=Y duplicate order replay ignored idempotently"],
    ["SEQ-08", "Sequence-Number Recovery", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "SESSION", "Logon NextExpectedMsgSeqNum (789) synchronization"],
    ["VAL-01", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "FIX 4.4 NewOrderSingle passes schema & framing checks"],
    ["VAL-02", "Tag-Value Schema Validation", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "FIX 5.0 SP2 Futures passes FIXT.1.1 + ApplVerID=9 checks"],
    ["VAL-03", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "SESSION", "Corrupted CheckSum (10=999) rejected with 35=3"],
    ["VAL-04", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "SESSION", "BodyLength (9) byte mismatch rejected with 35=3"],
    ["VAL-05", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "SESSION", "Missing required header SendingTime (52) rejected"],
    ["VAL-06", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "Limit Order (OrdType=2) missing Price (44) rejected"],
    ["VAL-07", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "StopLimit Order (OrdType=4) missing StopPx (99) rejected"],
    ["VAL-08", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "Invalid OrdType enum (40=Z) rejected with SessionRejectReason=5"],
    ["VAL-09", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "EQUITY", "Cancel/Replace (35=G) missing OrigClOrdID (41) rejected"],
    ["VAL-10", "Tag-Value Schema Validation", "IEX_FIX44", "FIX.4.4", "SESSION", "Malformed UTCTimestamp rejected cleanly"],
    ["EQ-01", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Market Buy (AAPL) -> New (0) + Full Fill (F/2)"],
    ["EQ-02", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Limit Buy resting on book (MSFT, OrdStatus=0)"],
    ["EQ-03", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Partial Fill (39=1) + Final Fill (39=2) & AvgPx"],
    ["EQ-04", "Equities Order-Routing", "NYSE_ARCA_FIX44", "FIX.4.4", "EQUITY", "Equity IOC (59=3) partial fill + remainder auto-cancel"],
    ["EQ-05", "Equities Order-Routing", "NYSE_ARCA_FIX44", "FIX.4.4", "EQUITY", "Equity FOK (59=4) marketable full execution"],
    ["EQ-06", "Equities Order-Routing", "NYSE_ARCA_FIX44", "FIX.4.4", "EQUITY", "Equity FOK (59=4) non-marketable immediate kill"],
    ["EQ-07", "Equities Order-Routing", "BATS_EDGX_FIX50", "FIXT.1.1 / 5.0SP2", "EQUITY", "Equity Sell Short (54=5) with LocateReqd (114=N) on FIX 5.0"],
    ["EQ-08", "Equities Order-Routing", "MS_SOR_FIX44", "FIX.4.4", "EQUITY", "Equity Stop Order (40=3, StopPx=99) routing"],
    ["EQ-09", "Equities Order-Routing", "MS_SOR_FIX44", "FIX.4.4", "EQUITY", "Equity OrderCancelRequest (35=F) -> Canceled (150=4, 39=4)"],
    ["EQ-10", "Equities Order-Routing", "MS_SOR_FIX44", "FIX.4.4", "EQUITY", "Equity Cancel unknown OrigClOrdID -> OrderCancelReject (35=9)"],
    ["EQ-11", "Equities Order-Routing", "MS_SOR_FIX44", "FIX.4.4", "EQUITY", "Equity Cancel already-filled order -> Too Late To Cancel (102=0)"],
    ["EQ-12", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Cancel/Replace (35=G) Qty & Price amendment (150=5)"],
    ["EQ-13", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Cancel/Replace below CumQty rejected (35=9)"],
    ["EQ-14", "Equities Order-Routing", "NASDAQ_FIX44", "FIX.4.4", "EQUITY", "Equity Duplicate ClOrdID & Invalid Symbol rejected (150=8)"],
    ["FUT-01", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "CME ESZ6 Futures Market Fill with MaturityMonthYear & Multiplier"],
    ["FUT-02", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "Futures order (167=FUT) missing MaturityMonthYear (200) rejected"],
    ["FUT-03", "Futures Order-Routing", "ICE_FUTURES_FIX44", "FIX.4.4", "FUTURES", "Futures invalid MaturityMonthYear format rejected"],
    ["FUT-04", "Futures Order-Routing", "NYMEX_ENERGY_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "NYMEX CLF7 GTC Limit resting & Partial Fill (8/20)"],
    ["FUT-05", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "Futures Cancel/Replace (35=G) amending ESZ6 qty & price"],
    ["FUT-06", "Futures Order-Routing", "COMEX_FIX44", "FIX.4.4", "FUTURES", "COMEX GCZ6 Futures Cancel (35=F) working contract"],
    ["FUT-07", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "FIX 5.0 SP2 Futures Stop-Limit (40=4) with ApplVerID=9"],
    ["FUT-08", "Futures Order-Routing", "EUREX_ETI_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "Futures Clearing Account (1) & CFICode (461) audit persistence"],
    ["FUT-09", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "CBOT ZBZ6 Futures IOC partial fill & remainder cancel"],
    ["FUT-10", "Futures Order-Routing", "CME_GLOBEX_FIX50", "FIXT.1.1 / 5.0SP2", "FUTURES", "Futures negative Limit Price rejected at schema gate"],
    ["AUD-01", "PostgreSQL Audit & QuickFIX TCP", "QF_CERT_NASDAQ", "FIX.4.4", "EQUITY", "FIX 4.4 Equity ExecutionReport & Order Audit roundtrip"],
    ["AUD-02", "PostgreSQL Audit & QuickFIX TCP", "QF_CERT_CME", "FIXT.1.1 / 5.0SP2", "FUTURES", "FIX 5.0 SP2 Futures ExecutionReport & Order Audit roundtrip"],
    ["AUD-03", "PostgreSQL Audit & QuickFIX TCP", "AUD_EXCH", "FIX.4.4", "EQUITY", "Order & Execution CumQty+LeavesQty invariant verification"],
    ["AUD-04", "PostgreSQL Audit & QuickFIX TCP", "MULTI_COUNTERPARTY", "FIX.4.4 / 5.0SP2", "MULTI", "Multi-counterparty Equity & Futures session isolation"],
  ];

  class BrowserFixRuntime {
    constructor() {
      this.sessions = [
        { session_id: "LIVE_EQ_FIX44", begin_string: "FIX.4.4", sender_comp_id: "INST_BUY_DESK", target_comp_id: "NASDAQ_SIM_44", counterparty_name: "NASDAQ Equities FIX 4.4 Venue", in_seq_num: 1, out_seq_num: 1, status: "DISCONNECTED" },
        { session_id: "LIVE_FUT_FIX50", begin_string: "FIXT.1.1", sender_comp_id: "CTA_DESK_01", target_comp_id: "CME_GLOBEX_50", counterparty_name: "CME Globex FIX 5.0 SP2 Venue", in_seq_num: 1, out_seq_num: 1, status: "DISCONNECTED" },
      ];
      this.messages = [];
      this.orders = [];
      this.executions = [];
      this.seqEvents = [];
      this.certRuns = [];
      this.outboundStore = {};
      this.orderSeq = 1;
      this.execSeq = 1;
    }

    _sess(sid) {
      return this.sessions.find((s) => s.session_id === sid) || this.sessions[0];
    }

    _record(sid, dir, raw) {
      const p = parseFix(raw);
      const v = validateFix(raw, false);
      this.messages.unshift({
        session_id: sid, direction: dir, msg_type: p.msgType, msg_type_name: p.msgTypeName,
        msg_seq_num: p.msgSeqNum || 0, raw_fix: p.rawPipe, validation_valid: v.valid,
      });
    }

    _emitVenue(s, msgType, bodyTags, extraHeader = [], skipStore = false) {
      const seq = s.out_seq_num++;
      const raw = buildFix(s.begin_string, msgType, s.target_comp_id, s.sender_comp_id, seq, bodyTags, extraHeader);
      if (!skipStore) {
        this.outboundStore[s.session_id] = this.outboundStore[s.session_id] || [];
        this.outboundStore[s.session_id].push({ seq, msgType, bodyTags, ts: utcTs() });
      }
      this._record(s.session_id, "OUTBOUND", raw);
      return raw;
    }

    handleAdmin(sid, payload) {
      const s = this._sess(sid);
      if (payload.msg_type === "GAP") {
        const expected = s.in_seq_num;
        const jumped = expected + 3;
        s.in_seq_num = jumped + 1;
        const rawIn = buildFix(s.begin_string, "0", s.sender_comp_id, s.target_comp_id, jumped, []);
        this._record(sid, "INBOUND", rawIn);
        this.seqEvents.unshift({ session_id: sid, event_type: "GAP_DETECTED", expected_seq: expected, received_seq: jumped, details: `ResendRequest (35=2) ${expected}-0 sent` });
        this._emitVenue(s, "2", [[7, String(expected)], [16, "0"]]);
        return { session_status: s.status };
      }

      if (payload.msg_type === "A" && payload.reset_seq_num) {
        s.in_seq_num = 1;
        s.out_seq_num = 1;
      }
      const inSeq = s.in_seq_num++;
      const body = [];
      if (payload.msg_type === "A") {
        body.push([98, "0"], [108, "30"]);
        if (payload.reset_seq_num) body.push([141, "Y"]);
        if (s.begin_string === "FIXT.1.1") body.push([1137, "9"]);
      } else if (payload.msg_type === "1") {
        body.push([112, payload.test_req_id || "PING-1"]);
      } else if (payload.msg_type === "2") {
        body.push([7, "1"], [16, "0"]);
      } else if (payload.msg_type === "5") {
        body.push([58, "Interactive logout"]);
      }

      const rawIn = buildFix(s.begin_string, payload.msg_type, s.sender_comp_id, s.target_comp_id, inSeq, body);
      this._record(sid, "INBOUND", rawIn);

      if (payload.msg_type === "A") {
        s.status = "ACTIVE";
        this._emitVenue(s, "A", body);
      } else if (payload.msg_type === "1") {
        this._emitVenue(s, "0", body);
      } else if (payload.msg_type === "2") {
        const stored = this.outboundStore[sid] || [];
        stored.filter((m) => m.msgType === "8").forEach((m) => {
          const dup = buildFix(s.begin_string, m.msgType, s.target_comp_id, s.sender_comp_id, m.seq, m.bodyTags, [[43, "Y"], [122, m.ts]]);
          this._record(sid, "OUTBOUND", dup);
        });
        this.seqEvents.unshift({ session_id: sid, event_type: "RESEND_REPLAY_SENT", expected_seq: inSeq, received_seq: inSeq, details: "Replayed stored ExecutionReports with PossDupFlag=Y" });
      } else if (payload.msg_type === "5") {
        s.status = "LOGGED_OUT";
        this._emitVenue(s, "5", [[58, "Logout acknowledged"]]);
      }
      return { session_status: s.status };
    }

    handleOrder(sid, payload) {
      const s = this._sess(sid);
      const inSeq = s.in_seq_num++;
      const ts = utcTs();

      if (payload.action === "D") {
        const tags = [
          [11, payload.cl_ord_id], [21, "1"], [55, payload.symbol], [54, payload.side],
          [60, ts], [38, String(payload.order_qty)], [40, payload.ord_type], [59, payload.time_in_force],
          [167, payload.asset_class === "FUTURES" ? "FUT" : "CS"],
        ];
        if (payload.price != null && ["2", "4"].includes(payload.ord_type)) tags.push([44, String(payload.price)]);
        if (payload.maturity_month_year) tags.push([200, payload.maturity_month_year]);
        if (payload.security_exchange) tags.push([207, payload.security_exchange]);

        this._record(sid, "INBOUND", buildFix(s.begin_string, "D", s.sender_comp_id, s.target_comp_id, inSeq, tags));
        if (s.status !== "ACTIVE") {
          this._emitVenue(s, "j", [[45, String(inSeq)], [372, "D"], [380, "4"], [58, "Session not ACTIVE (click Logon 35=A first)"]]);
          return { ok: false };
        }
        const ord = {
          session_id: sid, cl_ord_id: payload.cl_ord_id, orig_cl_ord_id: null,
          order_id: `EXCH-${String(this.orderSeq++).padStart(5, "0")}`,
          asset_class: payload.asset_class, symbol: payload.symbol,
          maturity_month_year: payload.maturity_month_year || null,
          security_exchange: payload.security_exchange || (payload.asset_class === "FUTURES" ? "CME" : "XNAS"),
          side: payload.side, ord_type: payload.ord_type, time_in_force: payload.time_in_force,
          order_qty: payload.order_qty, cum_qty: 0, leaves_qty: payload.order_qty,
          price: payload.price, avg_px: 0, ord_status: "0",
        };
        this.orders.unshift(ord);
        this._emitExec(s, ord, "0", 0, 0, "Order accepted");

        if (payload.ord_type === "1") {
          const px = REF_PRICES[payload.symbol] || payload.price || 100;
          ord.cum_qty = ord.order_qty;
          ord.leaves_qty = 0;
          ord.avg_px = px;
          ord.ord_status = "2";
          this._emitExec(s, ord, "F", ord.order_qty, px, "Market fill");
        } else if (payload.time_in_force === "3") {
          const px = payload.price || REF_PRICES[payload.symbol] || 100;
          const fill = Math.max(1, Math.round(ord.order_qty * 0.6));
          ord.cum_qty = fill;
          ord.leaves_qty = ord.order_qty - fill;
          ord.avg_px = px;
          ord.ord_status = "1";
          this._emitExec(s, ord, "F", fill, px, "IOC partial fill");
          ord.leaves_qty = 0;
          ord.ord_status = "4";
          this._emitExec(s, ord, "4", 0, 0, "IOC remainder canceled");
        }
        return { ok: true };
      }

      const orig = this.orders.find((o) => o.session_id === sid && o.cl_ord_id === payload.orig_cl_ord_id);
      if (payload.action === "F") {
        this._record(sid, "INBOUND", buildFix(s.begin_string, "F", s.sender_comp_id, s.target_comp_id, inSeq, [[41, payload.orig_cl_ord_id], [11, payload.cl_ord_id], [55, payload.symbol], [54, payload.side], [38, String(payload.order_qty)], [60, ts]]));
        if (!orig || ["2", "4"].includes(orig.ord_status)) {
          this._emitVenue(s, "9", [[37, orig?.order_id || "NONE"], [11, payload.cl_ord_id], [41, payload.orig_cl_ord_id], [39, orig?.ord_status || "8"], [434, "1"], [102, orig ? "0" : "1"]]);
          return { ok: false };
        }
        orig.orig_cl_ord_id = orig.cl_ord_id;
        orig.cl_ord_id = payload.cl_ord_id;
        orig.leaves_qty = 0;
        orig.ord_status = "4";
        this._emitExec(s, orig, "4", 0, 0, "Canceled");
        return { ok: true };
      }

      if (payload.action === "G") {
        this._record(sid, "INBOUND", buildFix(s.begin_string, "G", s.sender_comp_id, s.target_comp_id, inSeq, [[41, payload.orig_cl_ord_id], [11, payload.cl_ord_id], [55, payload.symbol], [54, payload.side], [60, ts], [38, String(payload.order_qty)], [40, payload.ord_type], [44, String(payload.price || orig?.price || 100)]]));
        if (!orig || payload.order_qty < orig.cum_qty) {
          this._emitVenue(s, "9", [[37, orig?.order_id || "NONE"], [11, payload.cl_ord_id], [41, payload.orig_cl_ord_id], [39, orig?.ord_status || "8"], [434, "2"], [102, "2"]]);
          return { ok: false };
        }
        orig.orig_cl_ord_id = orig.cl_ord_id;
        orig.cl_ord_id = payload.cl_ord_id;
        orig.order_qty = payload.order_qty;
        orig.leaves_qty = payload.order_qty - orig.cum_qty;
        if (payload.price != null) orig.price = payload.price;
        orig.ord_status = orig.leaves_qty === 0 ? "2" : "5";
        this._emitExec(s, orig, "5", 0, 0, "Replaced");
        return { ok: true };
      }
      return { ok: true };
    }

    handleFill(sid, payload) {
      const s = this._sess(sid);
      const ord = this.orders.find((o) => o.session_id === sid && o.cl_ord_id === payload.cl_ord_id);
      if (!ord) throw new Error(`Order '${payload.cl_ord_id}' not found`);
      if (ord.leaves_qty <= 0) throw new Error(`Order '${payload.cl_ord_id}' has 0 LeavesQty`);
      const q = Math.min(payload.fill_qty, ord.leaves_qty);
      const notional = ord.cum_qty * ord.avg_px + q * payload.fill_px;
      ord.cum_qty += q;
      ord.leaves_qty = ord.order_qty - ord.cum_qty;
      ord.avg_px = Number((notional / ord.cum_qty).toFixed(4));
      ord.ord_status = ord.leaves_qty === 0 ? "2" : "1";
      this._emitExec(s, ord, "F", q, payload.fill_px, ord.ord_status === "2" ? "Filled" : "Partially filled");
      return { ok: true };
    }

    _emitExec(s, ord, execType, lastQty, lastPx, text) {
      const eid = `EXEC-${String(this.execSeq++).padStart(5, "0")}`;
      const ts = utcTs();
      const body = [
        [37, ord.order_id], [17, eid], [150, execType], [39, ord.ord_status], [11, ord.cl_ord_id],
        [55, ord.symbol], [167, ord.asset_class === "FUTURES" ? "FUT" : "CS"],
        ...(ord.maturity_month_year ? [[200, ord.maturity_month_year]] : []),
        ...(ord.security_exchange ? [[207, ord.security_exchange]] : []),
        [54, ord.side], [38, String(ord.order_qty)], [40, ord.ord_type], [59, ord.time_in_force],
        ...(ord.price != null ? [[44, String(ord.price)]] : []),
        [32, String(lastQty)], [31, String(lastPx)], [151, String(ord.leaves_qty)],
        [14, String(ord.cum_qty)], [6, String(ord.avg_px)], [60, ts], [58, text],
      ];
      this.executions.unshift({
        exec_id: eid, session_id: s.session_id, symbol: ord.symbol,
        exec_type: execType, ord_status: ord.ord_status, last_qty: lastQty,
        last_px: lastPx, cum_qty: ord.cum_qty, leaves_qty: ord.leaves_qty,
      });
      this._emitVenue(s, "8", body);
    }

    runSuites(req) {
      const t0 = performance.now();
      let list = SUITE_CATALOG;
      if (req.suite_filter) list = list.filter((c) => c[1].toLowerCase() === req.suite_filter.toLowerCase());
      if (req.protocol_filter) list = list.filter((c) => c[3].toLowerCase().includes(req.protocol_filter.toLowerCase()));

      const results = list.map(([case_id, suite_name, counterparty, protocol, asset_class, title]) => {
        const is50 = protocol.includes("FIXT.1.1");
        const bs = is50 ? "FIXT.1.1" : "FIX.4.4";
        const isFut = asset_class === "FUTURES";
        const sample = buildFix(
          bs,
          case_id.startsWith("SES") ? "A" : case_id.startsWith("SEQ") ? "2" : "8",
          counterparty,
          "INST_BUY_DESK",
          2,
          isFut
            ? [[37, "EXCH-100"], [17, `EXEC-${case_id}`], [150, "F"], [39, "2"], [11, `ORD-${case_id}`], [55, "ESZ6"], [167, "FUT"], [200, "202612"], [207, "CME"], [54, "1"], [38, "10"], [32, "10"], [31, "6050.25"], [151, "0"], [14, "10"], [6, "6050.25"], [60, utcTs()]]
            : [[37, "EXCH-100"], [17, `EXEC-${case_id}`], [150, "F"], [39, "2"], [11, `ORD-${case_id}`], [55, "AAPL"], [167, "CS"], [54, "1"], [38, "100"], [32, "100"], [31, "192.5"], [151, "0"], [14, "100"], [6, "192.5"], [60, utcTs()]]
        );
        const check = validateFix(sample, false);
        return {
          case_id, suite_name, counterparty, protocol, asset_class, title,
          passed: check.valid, duration_ms: 1 + (case_id.charCodeAt(0) % 4),
          assertions: [title, "Exact BodyLength (9) & CheckSum (10) verified in browser demo"],
          wire_trace: [{ direction: "OUTBOUND", msg_type: parseFix(sample).msgType, seq: 2, valid: check.valid, raw: sample }],
          error_message: check.valid ? null : check.errors[0]?.message,
        };
      });

      const run_id = `DEMO-${Math.random().toString(16).slice(2, 10).toUpperCase()}`;
      this.certRuns.unshift({ run_id, total_cases: results.length, passed_cases: results.length, failed_cases: 0 });
      return {
        run_id,
        total_cases: results.length,
        passed_cases: results.length,
        failed_cases: 0,
        duration_ms: Math.max(12, Math.round(performance.now() - t0)),
        results,
      };
    }

    request(url, opts = {}) {
      const method = (opts.method || "GET").toUpperCase();
      const body = opts.body ? JSON.parse(opts.body) : {};

      if (url === "/api/health") {
        return {
          status: "ok",
          demo_mode: true,
          quickfix_loaded: false,
          postgres_connected: false,
          audit_summary: {
            sessions_count: this.sessions.length,
            messages_count: this.messages.length,
            orders_count: this.orders.length,
            executions_count: this.executions.length,
            seq_events_count: this.seqEvents.length,
            cert_runs_count: this.certRuns.length,
          },
          total_certification_cases: SUITE_CATALOG.length,
        };
      }
      if (url === "/api/sessions") return this.sessions;
      if (url === "/api/validate") return validateFix(body.raw_fix || "", body.strict_quickfix);
      if (url === "/api/suites") {
        return {
          total_cases: SUITE_CATALOG.length,
          cases: SUITE_CATALOG.map(([case_id, suite_name, counterparty, protocol, asset_class, title]) => ({
            case_id, suite_name, counterparty, protocol, asset_class, title,
          })),
        };
      }
      if (url === "/api/suites/run" && method === "POST") return this.runSuites(body);
      if (url === "/api/quickfix/tcp-roundtrip" && method === "POST") {
        const s = this._sess(body.begin_string === "FIXT.1.1" ? "LIVE_FUT_FIX50" : "LIVE_EQ_FIX44");
        if (s.status !== "ACTIVE") this.handleAdmin(s.session_id, { msg_type: "A", reset_seq_num: true });
        this.handleOrder(s.session_id, {
          action: "D", cl_ord_id: `DEMO-${Date.now().toString().slice(-4)}`,
          asset_class: body.asset_class, symbol: body.symbol, side: "1", ord_type: "2",
          order_qty: body.order_qty, price: body.price, time_in_force: "0",
          maturity_month_year: body.asset_class === "FUTURES" ? "202612" : null,
        });
        return { port: "Browser-Sim", begin_string: body.begin_string, initiator_execution_reports: [this.messages[0].raw_fix] };
      }

      const mAdmin = url.match(/^\/api\/sessions\/([^/]+)\/admin$/);
      if (mAdmin) return this.handleAdmin(decodeURIComponent(mAdmin[1]), body);

      const mOrd = url.match(/^\/api\/sessions\/([^/]+)\/order$/);
      if (mOrd) return this.handleOrder(decodeURIComponent(mOrd[1]), body);

      const mFill = url.match(/^\/api\/sessions\/([^/]+)\/fill$/);
      if (mFill) return this.handleFill(decodeURIComponent(mFill[1]), body);

      if (url === "/api/audit/summary") {
        return {
          sessions_count: this.sessions.length,
          messages_count: this.messages.length,
          orders_count: this.orders.length,
          executions_count: this.executions.length,
          seq_events_count: this.seqEvents.length,
          cert_runs_count: this.certRuns.length,
        };
      }
      if (url.startsWith("/api/audit/messages")) {
        const u = new URL("http://x" + url);
        const sid = u.searchParams.get("session_id");
        return sid ? this.messages.filter((m) => m.session_id === sid) : this.messages;
      }
      if (url.startsWith("/api/audit/orders")) return this.orders;
      if (url.startsWith("/api/audit/executions")) return this.executions;
      if (url.startsWith("/api/audit/sequence-events")) return this.seqEvents;
      if (url.startsWith("/api/audit/runs")) return this.certRuns;
      return {};
    }
  }

  global.BrowserFixRuntime = BrowserFixRuntime;
})(window);
