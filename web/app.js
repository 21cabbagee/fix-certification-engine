const state = {
  sessions: [],
  activeSessionId: "LIVE_EQ_FIX44",
  messages: [],
  cases: [],
  demoRuntime: null,
};

const VAL_PRESETS = {
  valid44: "8=FIX.4.4|9=139|35=D|49=INST_BUY_DESK|56=NASDAQ_SIM_44|34=2|52=20261217-16:30:00.000|11=ORD-1001|21=1|55=AAPL|54=1|60=20261217-16:30:00.000|38=100|40=2|44=192.50|59=0|167=CS|10=000|",
  valid50: "8=FIXT.1.1|9=176|35=D|49=CTA_DESK_01|56=CME_GLOBEX_50|34=2|52=20261217-16:30:00.000|1128=9|11=FUT-2001|55=ESZ6|54=1|60=20261217-16:30:00.000|38=10|40=2|44=6050.25|59=1|167=FUT|200=202612|207=CME|461=FXXXXS|10=000|",
  "bad-cs": "8=FIX.4.4|9=61|35=0|49=INST_BUY_DESK|56=NASDAQ_SIM_44|34=2|52=20261217-16:30:00.000|10=999|",
  "bad-fut": "8=FIXT.1.1|9=147|35=D|49=CTA_DESK_01|56=CME_GLOBEX_50|34=2|52=20261217-16:30:00.000|1128=9|11=FUT-BAD|55=NQZ6|54=1|60=20261217-16:30:00.000|38=5|40=2|44=21000.00|59=1|167=FUT|207=CME|10=000|",
  "bad-px": "8=FIX.4.4|9=129|35=D|49=INST_BUY_DESK|56=NASDAQ_SIM_44|34=2|52=20261217-16:30:00.000|11=ORD-NOPX|21=1|55=AAPL|54=1|60=20261217-16:30:00.000|38=100|40=2|59=0|167=CS|10=000|",
};

function fixChecksumFromPipe(pipeMsg) {
  const idx10 = pipeMsg.lastIndexOf("|10=");
  const base = idx10 !== -1 ? pipeMsg.slice(0, idx10 + 1) : pipeMsg;
  const sohPayload = base.replaceAll("|", "\x01");
  const idx9 = sohPayload.indexOf("9=");
  const firstSohAfter9 = sohPayload.indexOf("\x01", idx9);
  const body = sohPayload.slice(firstSohAfter9 + 1);
  const head = `8=${sohPayload.split("\x01")[0].split("=")[1]}\x019=${body.length}\x01${body}`;
  let sum = 0;
  for (let i = 0; i < head.length; i++) sum = (sum + head.charCodeAt(i)) % 256;
  const cs = String(sum).padStart(3, "0");
  return `${head}10=${cs}\x01`.replaceAll("\x01", "|");
}

async function api(url, opts = {}) {
  if (state.demoRuntime) {
    return state.demoRuntime.request(url, opts);
  }
  if (location.hostname.endsWith("github.io") || location.protocol === "file:") {
    state.demoRuntime = new window.BrowserFixRuntime();
    return state.demoRuntime.request(url, opts);
  }
  try {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    const contentType = res.headers.get("content-type") || "";
    if (!res.ok) {
      if (res.status === 404 && !contentType.includes("application/json")) {
        state.demoRuntime = new window.BrowserFixRuntime();
        return state.demoRuntime.request(url, opts);
      }
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || res.statusText);
    }
    return res.json();
  } catch (err) {
    if (url === "/api/health" && !state.demoRuntime) {
      state.demoRuntime = new window.BrowserFixRuntime();
      return state.demoRuntime.request(url, opts);
    }
    throw err;
  }
}

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function setupTabs() {
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  const panels = Array.from(document.querySelectorAll('[role="tabpanel"]'));

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      tabs.forEach((t) => t.setAttribute("aria-selected", String(t === tab)));
      panels.forEach((p) => {
        const active = p.id === tab.dataset.panel;
        p.hidden = !active;
        if (active) p.setAttribute("tabindex", "0");
        else p.removeAttribute("tabindex");
      });
      if (tab.dataset.panel === "panel-audit") refreshAudit();
    });
  });
}

async function refreshHealth() {
  const h = await api("/api/health");
  if (h.demo_mode) {
    document.getElementById("pill-qf").textContent = "GitHub Pages: In-Browser FIX Engine";
    document.getElementById("pill-pg").textContent = `Session Log: ${h.audit_summary.messages_count} Wire Msgs`;
  } else {
    document.getElementById("pill-qf").textContent = h.quickfix_loaded ? "QuickFIX 1.16: Online" : "QuickFIX: Offline";
    document.getElementById("pill-pg").textContent = h.postgres_connected ? `PostgreSQL: ${h.audit_summary.messages_count} Wire Msgs` : "PostgreSQL: Error";
  }
  document.getElementById("pill-cases").textContent = `${h.total_certification_cases} Counterparty Cases`;
}

async function refreshSessions() {
  state.sessions = await api("/api/sessions");
  const sel = document.getElementById("sim-session-select");
  const prev = sel.value || state.activeSessionId;
  sel.innerHTML = state.sessions
    .map((s) => `<option value="${esc(s.session_id)}">${esc(s.session_id)} (${esc(s.begin_string)} &middot; ${esc(s.counterparty_name)})</option>`)
    .join("");
  if (state.sessions.some((s) => s.session_id === prev)) {
    sel.value = prev;
  }
  state.activeSessionId = sel.value;
  updateSessionMeta();
}

function updateSessionMeta() {
  const s = state.sessions.find((x) => x.session_id === state.activeSessionId);
  if (!s) return;
  const badge = document.getElementById("sim-status-badge");
  badge.textContent = s.status;
  badge.className = `status-badge ${s.status.toLowerCase()}`;
  document.getElementById("sim-proto").textContent = s.begin_string === "FIXT.1.1" ? "FIXT.1.1 / 5.0 SP2" : "FIX.4.4";
  document.getElementById("sim-in-seq").textContent = s.in_seq_num;
  document.getElementById("sim-out-seq").textContent = s.out_seq_num;
}

async function refreshWireStream() {
  const msgs = await api(`/api/audit/messages?session_id=${encodeURIComponent(state.activeSessionId)}&limit=60`);
  state.messages = msgs;
  const body = document.getElementById("wire-stream-body");
  body.innerHTML = msgs
    .map(
      (m, idx) => `
      <tr class="clickable" data-msg-idx="${idx}">
        <td class="${m.direction === "INBOUND" ? "text-warn" : "text-ok"}">${esc(m.direction)}</td>
        <td class="mono">${esc(m.msg_seq_num)}</td>
        <td><strong>${esc(m.msg_type)}</strong> (${esc(m.msg_type_name)})</td>
        <td class="${m.validation_valid ? "text-ok" : "text-err"}">${m.validation_valid ? "PASS" : "REJECT"}</td>
        <td class="mono wire-preview">${esc(m.raw_fix)}</td>
      </tr>`
    )
    .join("");

  body.querySelectorAll("tr").forEach((tr) => {
    tr.addEventListener("click", () => inspectRawWire(msgs[Number(tr.dataset.msgIdx)].raw_fix));
  });
}

async function inspectRawWire(rawFix, title = "FIX Wire & Tag-Value Inspector", assertions = []) {
  const res = await api("/api/validate", {
    method: "POST",
    body: JSON.stringify({ raw_fix: rawFix, strict_quickfix: true }),
  });
  const dialog = document.getElementById("inspect-dialog");
  document.getElementById("inspect-title").textContent = title;
  document.getElementById("inspect-summary").innerHTML = `
    <span>Protocol: <strong>${esc(res.begin_string)}</strong></span>
    <span>MsgType: <strong>${esc(res.msg_type)} (${esc(res.msg_type_name)})</strong></span>
    <span>QuickFIX XML: <strong>${res.quickfix_dd_checked ? "Verified" : "N/A / Failed"}</strong></span>
    <span class="${res.valid ? "text-ok" : "text-err"}">${res.valid ? "VALID" : `INVALID (${res.errors.length} error)`}</span>
  `;
  document.getElementById("inspect-raw").textContent = rawFix;
  document.getElementById("inspect-assertions").innerHTML = assertions.length
    ? `<p><strong>Assertions:</strong> ${assertions.map(esc).join(" &bull; ")}</p>`
    : "";
  document.getElementById("inspect-tags-body").innerHTML = res.fields
    .map(
      (f) => `
      <tr>
        <td class="mono">${esc(f.tag)}</td>
        <td>${esc(f.name)}</td>
        <td class="mono">${esc(f.value)}</td>
        <td>${esc(f.enum_label || "")}</td>
        <td class="${f.status === "OK" ? "text-ok" : f.status === "WARNING" ? "text-warn" : "text-err"}">${esc(f.status)}${f.note ? `: ${esc(f.note)}` : ""}</td>
      </tr>`
    )
    .join("");
  dialog.showModal();
}

function setupSimulatorActions() {
  document.getElementById("sim-session-select").addEventListener("change", async (e) => {
    state.activeSessionId = e.target.value;
    updateSessionMeta();
    await refreshWireStream();
  });

  document.querySelectorAll("[data-admin]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const code = btn.dataset.admin;
      const payload = code === "A_RESET" ? { msg_type: "A", reset_seq_num: true } : { msg_type: code };
      await api(`/api/sessions/${encodeURIComponent(state.activeSessionId)}/admin`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      await refreshSessions();
      await refreshWireStream();
      await refreshHealth();
    });
  });

  document.getElementById("btn-qf-tcp").addEventListener("click", async () => {
    const is50 = state.activeSessionId.includes("50");
    const res = await api("/api/quickfix/tcp-roundtrip", {
      method: "POST",
      body: JSON.stringify({
        begin_string: is50 ? "FIXT.1.1" : "FIX.4.4",
        asset_class: is50 ? "FUTURES" : "EQUITY",
        symbol: is50 ? "ESZ6" : "AAPL",
        order_qty: is50 ? 5 : 100,
        price: is50 ? 6050.25 : 192.50,
      }),
    });
    await refreshSessions();
    await refreshHealth();
    if (res.initiator_execution_reports?.length) {
      await inspectRawWire(
        res.initiator_execution_reports[0],
        `Live QuickFIX TCP Roundtrip (Port ${res.port})`,
        [`Real QuickFIX SocketAcceptor & SocketInitiator TCP (${res.begin_string})`, "ExecutionReport (35=8) received over TCP socket"]
      );
    }
  });

  document.getElementById("btn-refresh-wire").addEventListener("click", refreshWireStream);

  // Presets
  const setOrderId = () => `ORD-${Date.now().toString().slice(-6)}`;
  document.getElementById("ord-cl-id").value = setOrderId();

  document.querySelectorAll("[data-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = btn.dataset.preset;
      document.getElementById("ord-action").value = "D";
      document.getElementById("ord-cl-id").value = setOrderId();
      document.getElementById("ord-orig-id").value = "";
      if (p === "eq-limit") {
        document.getElementById("ord-asset-class").value = "EQUITY";
        document.getElementById("ord-symbol").value = "AAPL";
        document.getElementById("ord-type").value = "2";
        document.getElementById("ord-tif").value = "0";
        document.getElementById("ord-qty").value = "100";
        document.getElementById("ord-price").value = "190.00";
        document.getElementById("ord-maturity").value = "";
        document.getElementById("ord-exchange").value = "XNAS";
      } else if (p === "eq-mkt") {
        document.getElementById("ord-asset-class").value = "EQUITY";
        document.getElementById("ord-symbol").value = "MSFT";
        document.getElementById("ord-type").value = "1";
        document.getElementById("ord-tif").value = "0";
        document.getElementById("ord-qty").value = "50";
        document.getElementById("ord-maturity").value = "";
        document.getElementById("ord-exchange").value = "XNAS";
      } else if (p === "eq-ioc") {
        document.getElementById("ord-asset-class").value = "EQUITY";
        document.getElementById("ord-symbol").value = "NVDA";
        document.getElementById("ord-type").value = "2";
        document.getElementById("ord-tif").value = "3";
        document.getElementById("ord-qty").value = "100";
        document.getElementById("ord-price").value = "140.00";
        document.getElementById("ord-maturity").value = "";
        document.getElementById("ord-exchange").value = "ARCX";
      } else if (p === "fut-es") {
        document.getElementById("ord-asset-class").value = "FUTURES";
        document.getElementById("ord-symbol").value = "ESZ6";
        document.getElementById("ord-type").value = "2";
        document.getElementById("ord-tif").value = "1";
        document.getElementById("ord-qty").value = "10";
        document.getElementById("ord-price").value = "6025.00";
        document.getElementById("ord-maturity").value = "202612";
        document.getElementById("ord-exchange").value = "CME";
      } else if (p === "fut-cl") {
        document.getElementById("ord-asset-class").value = "FUTURES";
        document.getElementById("ord-symbol").value = "CLF7";
        document.getElementById("ord-type").value = "2";
        document.getElementById("ord-tif").value = "1";
        document.getElementById("ord-qty").value = "20";
        document.getElementById("ord-price").value = "72.00";
        document.getElementById("ord-maturity").value = "202701";
        document.getElementById("ord-exchange").value = "NYMEX";
      }
    });
  });

  document.getElementById("order-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      action: fd.get("action"),
      cl_ord_id: fd.get("cl_ord_id"),
      orig_cl_ord_id: fd.get("orig_cl_ord_id") || null,
      asset_class: fd.get("asset_class"),
      symbol: fd.get("symbol"),
      side: fd.get("side"),
      ord_type: fd.get("ord_type"),
      time_in_force: fd.get("time_in_force"),
      order_qty: Number(fd.get("order_qty")),
      price: fd.get("price") ? Number(fd.get("price")) : null,
      maturity_month_year: fd.get("maturity_month_year") || null,
      security_exchange: fd.get("security_exchange") || null,
    };
    await api(`/api/sessions/${encodeURIComponent(state.activeSessionId)}/order`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    document.getElementById("fill-cl-id").value = payload.cl_ord_id;
    document.getElementById("ord-cl-id").value = setOrderId();
    await refreshSessions();
    await refreshWireStream();
    await refreshHealth();
  });

  document.getElementById("fill-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api(`/api/sessions/${encodeURIComponent(state.activeSessionId)}/fill`, {
      method: "POST",
      body: JSON.stringify({
        cl_ord_id: document.getElementById("fill-cl-id").value,
        fill_qty: Number(document.getElementById("fill-qty").value),
        fill_px: Number(document.getElementById("fill-px").value),
      }),
    });
    await refreshSessions();
    await refreshWireStream();
    await refreshHealth();
  });
}

async function loadSuitesCatalog() {
  const data = await api("/api/suites");
  state.cases = data.cases;
  renderSuitesTable(
    data.cases.map((c) => ({ ...c, passed: null, duration_ms: null, assertions: [], wire_trace: [] }))
  );
}

function renderSuitesTable(rows) {
  const tbody = document.getElementById("suites-table-body");
  tbody.innerHTML = rows
    .map(
      (r, idx) => `
      <tr class="${r.wire_trace?.length ? "clickable" : ""}" data-case-idx="${idx}">
        <td class="mono"><strong>${esc(r.case_id)}</strong></td>
        <td>${esc(r.suite_name)}</td>
        <td class="mono">${esc(r.counterparty)}</td>
        <td class="mono">${esc(r.protocol)}</td>
        <td>${esc(r.asset_class)}</td>
        <td>${esc(r.title)}</td>
        <td class="${r.passed === true ? "text-ok" : r.passed === false ? "text-err" : ""}">
          ${r.passed === true ? "PASS" : r.passed === false ? `FAIL (${esc(r.error_message)})` : "READY"}
        </td>
        <td class="mono">${r.duration_ms != null ? `${r.duration_ms} ms` : "&mdash;"}</td>
      </tr>`
    )
    .join("");

  tbody.querySelectorAll("tr.clickable").forEach((tr) => {
    tr.addEventListener("click", () => {
      const c = rows[Number(tr.dataset.caseIdx)];
      if (c.wire_trace?.length) {
        const lastWire = c.wire_trace[c.wire_trace.length - 1].raw;
        inspectRawWire(lastWire, `${c.case_id}: ${c.title}`, c.assertions);
      }
    });
  });
}

function setupSuitesRunner() {
  document.getElementById("btn-run-suites").addEventListener("click", async () => {
    const btn = document.getElementById("btn-run-suites");
    btn.disabled = true;
    btn.textContent = "Running Suites…";
    try {
      const res = await api("/api/suites/run", {
        method: "POST",
        body: JSON.stringify({
          suite_filter: document.getElementById("suite-filter").value || null,
          protocol_filter: document.getElementById("protocol-filter").value || null,
        }),
      });
      document.getElementById("kpi-total").textContent = res.total_cases;
      document.getElementById("kpi-passed").textContent = res.passed_cases;
      document.getElementById("kpi-failed").textContent = res.failed_cases;
      document.getElementById("kpi-duration").textContent = `${res.duration_ms} ms`;
      document.getElementById("kpi-run-id").textContent = res.run_id;
      renderSuitesTable(res.results);
      await refreshHealth();
    } finally {
      btn.disabled = false;
      btn.textContent = "Run Certification Suites";
    }
  });
}

function setupValidator() {
  const input = document.getElementById("val-raw-input");
  input.value = fixChecksumFromPipe(VAL_PRESETS.valid44);

  document.querySelectorAll("[data-val-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const key = btn.dataset.valPreset;
      input.value = key === "bad-cs" ? VAL_PRESETS[key] : fixChecksumFromPipe(VAL_PRESETS[key]);
      runValidation();
    });
  });

  document.getElementById("btn-validate-raw").addEventListener("click", runValidation);
  runValidation();
}

async function runValidation() {
  const raw = document.getElementById("val-raw-input").value.trim();
  const strict = document.getElementById("val-strict-qf").checked;
  const res = await api("/api/validate", {
    method: "POST",
    body: JSON.stringify({ raw_fix: raw, strict_quickfix: strict }),
  });

  const banner = document.getElementById("val-banner");
  banner.hidden = false;
  banner.className = `val-banner ${res.valid ? "ok" : "err"}`;
  banner.textContent = res.valid
    ? `VALID ${res.begin_string} ${res.msg_type_name} (35=${res.msg_type}) — QuickFIX DataDictionary: ${res.quickfix_dd_checked ? "PASSED" : "Skipped"}`
    : `INVALID (${res.errors.length} error): ${res.errors.map((e) => e.message).join(" | ")}`;

  document.getElementById("val-fields-body").innerHTML = res.fields
    .map(
      (f) => `
      <tr>
        <td class="mono">${esc(f.tag)}</td>
        <td>${esc(f.name)}</td>
        <td class="mono">${esc(f.value)}</td>
        <td>${esc(f.enum_label || "")}</td>
        <td class="${f.status === "OK" ? "text-ok" : f.status === "WARNING" ? "text-warn" : "text-err"}">${esc(f.status)}</td>
        <td>${esc(f.note || "")}</td>
      </tr>`
    )
    .join("");
}

async function refreshAudit() {
  const [summary, orders, execs, seqs] = await Promise.all([
    api("/api/audit/summary"),
    api("/api/audit/orders?limit=60"),
    api("/api/audit/executions?limit=60"),
    api("/api/audit/sequence-events?limit=40"),
  ]);
  document.getElementById("pg-sessions").textContent = summary.sessions_count;
  document.getElementById("pg-messages").textContent = summary.messages_count;
  document.getElementById("pg-orders").textContent = summary.orders_count;
  document.getElementById("pg-execs").textContent = summary.executions_count;
  document.getElementById("pg-seq").textContent = summary.seq_events_count;
  document.getElementById("pg-runs").textContent = summary.cert_runs_count;

  document.getElementById("audit-orders-body").innerHTML = orders
    .map(
      (o) => `
      <tr>
        <td class="mono">${esc(o.session_id)}</td>
        <td class="mono"><strong>${esc(o.cl_ord_id)}</strong></td>
        <td>${esc(o.asset_class)}</td>
        <td><strong>${esc(o.symbol)}</strong></td>
        <td class="mono">${esc([o.maturity_month_year, o.security_exchange].filter(Boolean).join(" / "))}</td>
        <td>${esc(o.side)}</td>
        <td class="mono">${esc(o.order_qty)}</td>
        <td class="mono">${esc(o.cum_qty)}</td>
        <td class="mono">${esc(o.leaves_qty)}</td>
        <td class="mono">${esc(o.price ?? "MKT")} / ${esc(o.avg_px)}</td>
        <td class="mono">${esc(o.ord_status)}</td>
      </tr>`
    )
    .join("");

  document.getElementById("audit-execs-body").innerHTML = execs
    .map(
      (x) => `
      <tr>
        <td class="mono">${esc(x.exec_id)}</td>
        <td><strong>${esc(x.symbol)}</strong></td>
        <td class="mono">${esc(x.exec_type)} (39=${esc(x.ord_status)})</td>
        <td class="mono">${esc(x.last_qty)}</td>
        <td class="mono">${esc(x.last_px)}</td>
        <td class="mono">${esc(x.cum_qty)}</td>
        <td class="mono">${esc(x.leaves_qty)}</td>
      </tr>`
    )
    .join("");

  document.getElementById("audit-seq-body").innerHTML = seqs
    .map(
      (s) => `
      <tr>
        <td class="mono">${esc(s.session_id)}</td>
        <td class="mono">${esc(s.event_type)}</td>
        <td class="mono">${esc(s.expected_seq)}</td>
        <td class="mono">${esc(s.received_seq)}</td>
        <td>${esc(s.details)}</td>
      </tr>`
    )
    .join("");
}

async function init() {
  setupTabs();
  setupSimulatorActions();
  setupSuitesRunner();
  setupValidator();
  document.getElementById("btn-refresh-audit").addEventListener("click", refreshAudit);

  await refreshHealth();
  await Promise.all([refreshSessions(), loadSuitesCatalog()]);
  await refreshWireStream();
}

init();
