import { h, render } from 'preact';
import { useState, useEffect, useRef, useCallback } from 'preact/hooks';
import htm from 'htm';
const html = htm.bind(h);

/* ---------- helpers ---------- */
const api = (path, opts) => fetch('/api' + path, opts).then(async r => {
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Request failed');
  return body;
});
const post = (path, body) => api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
const nf = new Intl.NumberFormat('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = (v, cur = 'INR') => v == null || v === '' ? 'not stated' : (cur === 'INR' ? '₹' : cur + ' ') + nf.format(Number(v));
const STATUS = { APPROVED: 'Approved', REVIEW: 'Held for review', BLOCKED: 'Blocked', CANCELLED: 'Cancelled' };
const STAGES = [
  ['intake', 'Receive invoice'], ['extraction', 'Read document'], ['document', 'Completeness and arithmetic'],
  ['vendor', 'Vendor and payment details'], ['duplicates', 'Duplicate check'], ['po_match', 'Find purchase order'],
  ['line_match', 'Line items and prices'], ['three_way', 'Goods receipt (three-way)'], ['decision', 'Decision']];
const FIELDS = [['vendor_name', 'Vendor'], ['invoice_number', 'Invoice number'], ['invoice_date', 'Date'],
  ['po_reference', 'PO reference'], ['total', 'Total'], ['bank_account', 'Pay to']];
const classFor = s => ({ approved: 'done', review: 'needs_review', blocked: 'blocked' }[s] || s);
const iconFor = s => ({ done: '✓', needs_review: '!', blocked: '×', failed: '×', skipped: '–' }[classFor(s)] || '');

const Status = ({ s }) => html`<span class="status ${s}">${STATUS[s] || s}</span>`;

/* ---------- document viewer with evidence ---------- */
function Viewer({ srcFor, pages = 1, extraction, scanned }) {
  const [dim, setDim] = useState({ w: 0, h: 0 });
  const [pg, setPg] = useState(1);
  const src = srcFor ? srcFor(pg) : null;
  const [active, setActive] = useState(null);
  const ev = (extraction && extraction.evidence) || {};
  const k = 110 / 72;                       // image pixels per PDF point (we request dpi=110)
  const pos = b => `left:${b[0] * k / dim.w * 100}%;top:${b[1] * k / dim.h * 100}%;width:${(b[2] - b[0]) * k / dim.w * 100}%;height:${(b[3] - b[1]) * k / dim.h * 100}%`;
  return html`<div class="stack">
    ${pages > 1 && html`<div class="row" style="gap:6px;align-items:center"><span class="small muted">Page</span>${Array.from({ length: pages }, (_, i) => html`<button class=${'btn small ' + (pg === i + 1 ? '' : 'sec')} onClick=${() => setPg(i + 1)}>${i + 1}</button>`)}</div>`}
    <div class="page">
      ${src ? html`<img src=${src} alt="Invoice page" onLoad=${e => setDim({ w: e.target.naturalWidth, h: e.target.naturalHeight })} />` : html`<div class="empty">Waiting for document</div>`}
      ${dim.w > 0 && Object.entries(ev).map(([key, e]) => e.bbox && e.page === pg && html`<div class="hl ${active === key ? 'on' : ''}" style=${pos(e.bbox)}></div>`)}
    </div>
    ${extraction && html`<div class="panel"><header><h3>Extracted fields</h3><span class="small faint">${scanned ? 'Scanned image: read by vision, no text coordinates' : 'Click a row to see where it was read'}</span></header>
      <table class="fields"><tbody>
        ${FIELDS.map(([key, label]) => {
          const v = extraction[key]; const located = ev[key]; const uncertain = (extraction.uncertain_fields || []).includes(key);
          return html`<tr class=${active === key ? 'on' : ''} onClick=${() => setActive(active === key ? null : key)}>
            <td class="muted" style="width:120px">${label}</td>
            <td class="nums">${v == null ? html`<span class="faint">not found</span>` : key === 'total' ? money(v, extraction.currency) : String(v)}</td>
            <td class="r">${located ? html`<span class="loc">found on page ${located.page}</span>` : uncertain ? html`<span class="noloc">could not verify</span>` : ''}</td></tr>`;
        })}
      </tbody></table></div>`}
  </div>`;
}

/* ---------- pipeline ladder ---------- */
function Ladder({ stages, checks }) {
  return html`<div class="panel"><header><h2>Pipeline</h2><span class="small faint">AI reads the document. Fixed rules decide.</span></header>
    <div class="ladder">${STAGES.map(([k, label]) => {
      const st = stages[k]; const cls = st ? classFor(st.status) : 'pending';
      const cs = (checks || []).filter(c => c.stage === k);
      return html`<div class="st ${cls}"><div class="ic">${iconFor(st && st.status)}</div>
        <div><div class="name">${label}</div>
          ${st && st.detail && html`<div class="small muted">${st.detail}</div>`}
          ${cs.map(c => html`<div class="chk"><b class=${c.passed ? 'ok' : 'no'}>${c.passed ? '✓' : '×'}</b><span>${c.name}: ${c.detail}</span></div>`)}
        </div><div class="ms">${st && st.ms != null && st.status !== 'running' ? st.ms + ' ms' : ''}</div></div>`;
    })}</div></div>`;
}

/* ---------- decision card ---------- */
function CoverBar({ r }) {
  const o = r.ordered || 1; const pct = x => Math.max(0, x / o * 100);
  const prev = r.previously_billed, cov = r.covered_by_receipt, uns = r.unsupported;
  return html`<div style="margin-bottom:6px"><div class="small"><b>${r.sku}</b> <span class="muted">${r.description}</span></div>
    <div class="cover" title="Ordered ${r.ordered}">
      <i style="left:0;width:${pct(prev)}%;background:#9AA7B3"></i>
      <i style="left:${pct(prev)}%;width:${pct(cov)}%;background:var(--ok)"></i>
      <i style="left:${pct(prev + cov)}%;width:${pct(uns)}%;background:var(--bad)"></i>
      <div class=${'tick' + (pct(r.received) > 80 ? ' r' : '')} style="left:${Math.min(pct(r.received), 100)}%"><span>received ${r.received}</span></div>
    </div>
    <div class="keyrow"><span><span class="dot" style="background:#9AA7B3"></span>already billed ${prev}</span>
      <span><span class="dot" style="background:var(--ok)"></span>this invoice, received ${cov}</span>
      <span><span class="dot" style="background:var(--bad)"></span>this invoice, not received ${uns}</span>
      <span>ordered ${r.ordered}</span></div></div>`;
}

function Decision({ invoice, onPick, busy }) {
  const r = invoice.result;
  return html`<div class="panel">
    <div class="verdict ${r.status}"><div><div class="big">${STATUS[r.status]}</div><div class="small">${r.summary}</div></div></div>
    ${r.outcomes.length === 0 && html`<div class="pad muted">Every control passed. Quantities are covered by goods receipts and prices are within policy v${r.policy_version}.</div>`}
    ${r.outcomes.map(o => html`<div class="outcome">
      <h3><span class="status ${o.severity === 'BLOCK' ? 'BLOCKED' : o.severity === 'REVIEW' ? 'REVIEW' : 'INFO'}">${o.severity === 'BLOCK' ? 'Blocked' : o.severity === 'REVIEW' ? 'Review' : 'Note'}</span> ${o.title} <span class="rid">${o.rule_id}</span></h3>
      <div>${o.message}</div>
      ${o.action && html`<div class="next"><b>Next:</b> ${o.action}</div>`}
      ${onPick && o.evidence && o.evidence.candidates && o.evidence.candidates.map(c => html`<div class="cand"><div><b>${c.po_id}</b> <span class="muted small">match score ${c.score}, raised ${c.date}</span></div>
        <button class="btn small" disabled=${busy} onClick=${() => onPick(c.po_id)}>Use this PO</button></div>`)}
    </div>`)}
  </div>
  ${r.line_matches && r.line_matches.length > 0 && html`<div class="panel"><header><h3>Invoice lines against the PO ${r.po_id || ''}</h3></header>
    <table><thead><tr><th>Line</th><th>PO item</th><th class="r">PO price</th><th class="r">Invoice price</th><th class="r">Variance</th></tr></thead><tbody>
    ${r.line_matches.map(l => html`<tr><td>${l.description}</td><td>${l.po_sku ? html`${l.po_sku} <span class="faint small">${l.method}</span>` : html`<span class="status REVIEW">not on PO</span>`}</td>
      <td class="r nums">${l.po_price ? money(l.po_price) : ''}</td><td class="r nums">${l.invoice_price ? money(l.invoice_price) : ''}</td>
      <td class="r nums ${l.status === 'price_variance' ? (Number(l.variance_pct) > 0 ? 'up' : 'down') : ''}">${l.variance_pct != null ? (Number(l.variance_pct) > 0 ? '+' : '') + l.variance_pct + '%' : ''}</td></tr>`)}
    </tbody></table></div>`}
  ${r.three_way && r.three_way.length > 0 && html`<div class="panel"><header><h3>Ordered, received and billed</h3><span class="small faint">Quantities per PO line</span></header>
    <div class="pad">${r.three_way.map(t => html`<${CoverBar} r=${t} />`)}</div></div>`}`;
}

/* ---------- exception actions ---------- */
function Actions({ invoice, onDone, toast }) {
  const r = invoice.result; const ex = invoice.extraction;
  const [reviewer, setReviewer] = useState('Asha (AP reviewer)');
  const [reason, setReason] = useState('');
  const [f, setF] = useState({ invoice_number: ex.invoice_number || '', invoice_date: ex.invoice_date || '', po_reference: ex.po_reference || '', total: ex.total || '', bank_account: ex.bank_account || '' });
  const [busy, setBusy] = useState(false);
  const [channel, setChannel] = useState('phone_on_file');
  const bankChange = r.outcomes.some(o => o.rule_id === 'BANK_001');
  const hardBlocked = r.outcomes.some(o => o.severity === 'BLOCK');
  const blocked = hardBlocked;
  const act = async (body, msg) => {
    setBusy(true);
    try { const res = await post(`/invoices/${invoice.id}/resolve`, { reviewer, reason, ...body }); toast(msg); onDone(res); }
    catch (e) { toast(e.message); } finally { setBusy(false); }
  };
  const changed = Object.fromEntries(Object.entries(f).filter(([k, v]) => String(v) !== String(ex[k] ?? '')));
  const cand = (r.outcomes.find(o => o.evidence && o.evidence.candidates) || {}).evidence;
  return html`<div class="panel"><header><h3>Resolve</h3><span class="small faint">Every action is recorded with your name and reason</span></header><div class="pad stack">
    ${blocked && html`<div class="next" style="margin:0"><b>Hard control.</b> Blocks cannot be overridden with a reason alone. ${bankChange ? 'A bank change is cleared only by verifying it through a trusted channel, below.' : 'Follow the next step shown above.'}</div>`}
    ${bankChange && html`<div style="border:1px solid var(--rule);border-radius:6px;padding:10px"><label>Verify the bank change</label>
      <div class="small muted" style="margin-bottom:8px">Confirm the new account with the vendor using a contact you already had on file. The invoice and any email reply do not count as verification. Verifying updates the vendor master and re-runs every check.</div>
      <div class="row" style="gap:8px"><select value=${channel} onChange=${e => setChannel(e.target.value)} style="flex:1"><option value="phone_on_file">Phone call to number on file</option><option value="in_person">In person</option><option value="vendor_portal">Vendor portal (logged in)</option></select>
      <button class="btn" disabled=${busy || reason.trim().length < 10} onClick=${() => act({ action: 'verify_bank', channel }, 'Bank change verified, master updated, checks re-run')}>Verify and update master</button></div>
      <div class="small faint" style="margin-top:6px">Use the Reason box below to record who you spoke to and what they confirmed.</div></div>`}
    ${cand && cand.candidates && !blocked && html`<div><label>Purchase order</label><div class="row" style="gap:8px;flex-wrap:wrap">${cand.candidates.map(c => html`<button class="btn sec small" disabled=${busy} onClick=${() => act({ action: 'select_po', po_id: c.po_id }, `Re-ran checks with ${c.po_id}`)}>Use ${c.po_id}</button>`)}</div></div>`}
    <div><label>Correct extracted values</label><div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
      ${[['invoice_number', 'Invoice number'], ['invoice_date', 'Date (yyyy-mm-dd)'], ['po_reference', 'PO reference'], ['total', 'Total'], ['bank_account', 'Pay-to account']].map(([k, l]) => html`<div><label>${l}</label><input value=${f[k]} onInput=${e => setF({ ...f, [k]: e.target.value })} /></div>`)}
    </div></div>
    <div class="row" style="gap:12px"><div style="flex:1"><label>Reviewer</label><input value=${reviewer} onInput=${e => setReviewer(e.target.value)} /></div>
      <div style="flex:2"><label>Reason (required for overrides)</label><input value=${reason} onInput=${e => setReason(e.target.value)} placeholder="What did you verify?" /></div></div>
    <div class="row" style="gap:8px;flex-wrap:wrap">
      <button class="btn" disabled=${busy || Object.keys(changed).length === 0 || reason.trim().length < 3} onClick=${() => act({ action: 'correct', fields: changed }, 'Corrected values and re-ran checks')}>Apply correction and re-run</button>
      <button class="btn sec" disabled=${busy} onClick=${() => act({ action: 'rerun' }, 'Re-ran checks on current policy')}>Re-run on current policy</button>
      <button class="btn warn" disabled=${busy || blocked || reason.trim().length < 10} title=${blocked ? 'Not allowed for blocked invoices' : ''} onClick=${() => act({ action: 'approve_override' }, 'Approved with documented override')}>Approve with override</button>
    </div></div></div>`;
}

function CancelPanel({ invoice, onDone, toast }) {
  const [reason, setReason] = useState(''); const [reviewer, setReviewer] = useState('Asha (AP reviewer)');
  const go = async () => { try { onDone(await post(`/invoices/${invoice.id}/cancel`, { reason, reviewer })); toast('Invoice cancelled and PO quantity released'); } catch (e) { toast(e.message); } };
  return html`<div class="panel"><header><h3>Cancel this invoice</h3><span class="small faint">For credit notes or invoices raised in error. Frees the PO quantity.</span></header>
    <div class="pad row" style="gap:10px;align-items:flex-end"><div style="flex:1"><label>Reason</label><input value=${reason} onInput=${e => setReason(e.target.value)} placeholder="e.g. Vendor issued credit note CN-77" /></div>
    <div style="width:200px"><label>By</label><input value=${reviewer} onInput=${e => setReviewer(e.target.value)} /></div>
    <button class="btn warn" disabled=${reason.trim().length < 10} onClick=${go}>Cancel invoice</button></div></div>`;
}

function Draft({ draft, toast }) {
  if (!draft) return null;
  return html`<div class="panel"><header><h3>Vendor email draft</h3><span class="status INFO">Draft, not sent</span>
    <button class="btn sec small" onClick=${() => { navigator.clipboard && navigator.clipboard.writeText(draft.body); toast('Draft copied'); }}>Copy</button></header>
    <div class="pad stack"><div class="small"><span class="muted">To:</span> ${draft.to}<br/><span class="muted">Subject:</span> ${draft.subject}</div><div class="mail">${draft.body}</div></div></div>`;
}

function Audit({ events }) {
  const pretty = e => { const p = JSON.parse(e.payload || '{}');
    if (e.event === 'DECISION') return `${p.status}${p.rules && p.rules.length ? ' (' + p.rules.join(', ') + ')' : ''}, policy v${p.policy_version}`;
    if (e.event === 'REVIEWER_ACTION') return `${p.action}: ${p.status_before} to ${p.status_after}. Reason: ${p.reason || 'none'}`;
    if (e.event === 'INVOICE_RECEIVED') return `${p.filename || ''} via ${p.source}`;
    return ''; };
  return html`<div class="panel"><header><h3>Audit trail</h3><span class="small faint">Hash-chained, tamper evident</span></header>
    <ul class="timeline">${events.map(e => html`<li><span class="muted nums">${e.ts.replace('T', ' ').slice(0, 19)}</span><span><b>${e.event.replaceAll('_', ' ').toLowerCase()}</b> by ${e.actor}<br/><span class="muted">${pretty(e)}</span></span></li>`)}</ul></div>`;
}

/* ---------- screens ---------- */
function Overview({ tick, refresh, toast, goto }) {
  const [d, setD] = useState(null); const [inv, setInv] = useState([]); const [pos, setPos] = useState([]);
  const [pol, setPol] = useState(null); const [draft, setDraft] = useState({}); const [evalr, setEval] = useState({});
  useEffect(() => { api('/dashboard').then(setD); api('/invoices').then(setInv); api('/pos').then(setPos);
    api('/policy').then(p => { setPol(p); setDraft(p.policy); }); api('/evaluation').then(setEval); }, [tick]);
  if (!d || !pol) return html`<div class="empty">Loading</div>`;
  const tot = d.total || 1; const pct = n => n / tot * 100;
  const savePolicy = async () => { try { const p = await api('/policy', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ policy: { price_tolerance_pct: String(draft.price_tolerance_pct), qty_tolerance_pct: String(draft.qty_tolerance_pct),
        approval_limit: String(draft.approval_limit), flag_underpricing: !!draft.flag_underpricing }, actor: 'Finance controller' }) });
      setPol(p); toast(`Policy v${p.version} is now active`); refresh(); } catch (e) { toast(e.message); } };
  const rows = inv.filter(i => i.source !== 'seed').slice(0, 8);
  return html`<div class="stack">
    <div><h1>Overview</h1><div class="muted">Everything processed in this session, and the policy it was decided under.</div></div>
    <div class="panel"><div class="ledger">
      <div><div class="v">${d.total}</div><div class="l">invoices processed</div></div>
      <div><div class="v">${d.stp_rate}%</div><div class="l">validated with no human touch</div></div>
      <div><div class="v">${money(d.value_on_hold)}</div><div class="l">value on hold or blocked</div></div>
      <div><div class="v">${(d.avg_ms / 1000).toFixed(1)}s</div><div class="l">average decision time</div></div></div>
      <div class="pad" style="border-top:1px solid var(--rule-2)">
        <div class="splitbar"><i style="width:${pct(d.by_status.APPROVED)}%;background:var(--ok)"></i><i style="width:${pct(d.by_status.REVIEW)}%;background:#D9A03A"></i><i style="width:${pct(d.by_status.BLOCKED)}%;background:var(--bad)"></i></div>
        <div class="legend"><span><span class="dot" style="background:var(--ok)"></span>Approved <b>${d.by_status.APPROVED}</b></span><span><span class="dot" style="background:#D9A03A"></span>Held for review <b>${d.by_status.REVIEW}</b></span><span><span class="dot" style="background:var(--bad)"></span>Blocked <b>${d.by_status.BLOCKED}</b></span>
        <span class="faint small" style="margin-left:auto">Estimated ${d.est_minutes_saved} reviewer minutes saved. ${d.est_note}</span></div></div></div>
    <div class="grid2">
      <div class="stack">
        <div class="panel"><header><h2>Recent runs</h2></header>
          ${rows.length === 0 ? html`<div class="empty">No runs yet. Open Process and run a demo invoice.</div>` : html`<table><thead><tr><th>Invoice</th><th>PO</th><th class="r">Total</th><th>Decision</th><th class="r">Time</th></tr></thead><tbody>
          ${rows.map(i => html`<tr class="click" onClick=${() => goto('exceptions', i.id)}><td><b>${i.number || 'no number'}</b><div class="small faint">${i.filename}</div></td><td>${i.po_id || ''}</td><td class="r nums">${money(i.total, i.currency)}</td><td><${Status} s=${i.status} /></td><td class="r nums faint">${i.duration_ms} ms</td></tr>`)}</tbody></table>`}</div>
        <div class="panel"><header><h2>Purchase order balances</h2><span class="small faint">Ordered, received, billed</span></header>
          <table><thead><tr><th>PO</th><th>Item</th><th class="r">Ordered</th><th class="r">Received</th><th class="r">Billed</th></tr></thead><tbody>
          ${pos.flatMap(p => p.lines.map((l, i) => html`<tr><td>${i === 0 ? html`<b>${p.id}</b>` : ''}</td><td>${l.description}</td><td class="r nums">${l.qty}</td><td class="r nums">${l.received}</td><td class="r nums ${l.billed > l.received ? 'up' : ''}">${l.billed}</td></tr>`))}</tbody></table></div>
      </div>
      <div class="stack">
        <div class="panel policy"><header><h2>Policy</h2><span class="status INFO">Version ${pol.version}</span></header><div class="pad">
          <div class="f"><label>Price tolerance (%)</label><input type="number" step="0.1" value=${draft.price_tolerance_pct} onInput=${e => setDraft({ ...draft, price_tolerance_pct: e.target.value })} /></div>
          <div class="f"><label>Quantity tolerance (%)</label><input type="number" step="0.1" value=${draft.qty_tolerance_pct} onInput=${e => setDraft({ ...draft, qty_tolerance_pct: e.target.value })} /></div>
          <div class="f"><label>Auto-approval limit</label><input type="number" step="1000" value=${draft.approval_limit} onInput=${e => setDraft({ ...draft, approval_limit: e.target.value })} /></div>
          <div class="f"><label>Flag prices below contract</label><input type="checkbox" style="width:auto;justify-self:start" checked=${!!draft.flag_underpricing} onChange=${e => setDraft({ ...draft, flag_underpricing: e.target.checked })} /></div>
          <button class="btn" onClick=${savePolicy}>Save as new version</button>
          <p class="small muted">Each decision stores the policy version that produced it, so older results stay explainable.</p></div></div>
        ${(evalr.rules || evalr.extraction) && html`<div class="panel"><header><h2>Measured accuracy</h2><span class="small faint">${(evalr.extraction || evalr.rules).n} labelled invoices</span></header><div class="pad stack" style="gap:12px">
          ${[['extraction', 'Live extraction to decision'], ['rules', 'Decision rules on ground-truth data']].filter(([k]) => evalr[k]).map(([k, label]) => { const e = evalr[k]; return html`<div>
            <div class="small muted" style="margin-bottom:4px">${label}${e.model ? ' (' + e.model + ')' : ''}</div>
            <div class="keyrow chipv" style="font-size:13px;color:var(--ink)"><span>Decisions correct ${e.decision_accuracy}%</span><span>False approvals ${e.false_approvals.length}</span><span>False holds ${e.false_holds.length}</span><span>Duplicates caught ${e.duplicate_recall}</span><span>Avg ${e.avg_ms} ms</span></div>
            ${e.field_accuracy && html`<div class="small muted" style="margin-top:4px">Field accuracy: ${Object.entries(e.field_accuracy).map(([f, v]) => f.replace('_', ' ') + ' ' + v + '%').join(', ')}</div>`}</div>`; })}
          <div class="small faint">Run <span class="rid">python evaluate.py --mode extraction</span> to measure the live model on all 20 PDFs.</div></div></div>`}
        <div class="panel"><header><h2>Why invoices were held</h2></header>
          ${d.top_reasons.length === 0 ? html`<div class="empty">Nothing held yet.</div>` : html`<div class="pad stack" style="gap:10px">${d.top_reasons.map(([k, n]) => html`<div style="display:grid;grid-template-columns:90px 1fr 24px;gap:10px;align-items:center"><span class="rid">${k}</span><div class="hbar"><i style="width:${n / d.top_reasons[0][1] * 100}%"></i></div><b class="nums">${n}</b></div>`)}</div>`}</div>
      </div></div></div>`;
}

function Process({ refresh, toast, goto, tick }) {
  const [fx, setFx] = useState([]); const [live, setLive] = useState(null); const [inv, setInv] = useState(null); const [over, setOver] = useState(false);
  const [intake, setIntake] = useState({ messages: [], mode: '' }); const [mailFx, setMailFx] = useState('F01'); const [spoof, setSpoof] = useState(false);
  const es = useRef(null);
  const loadIntake = () => api('/intake').then(setIntake);
  useEffect(() => { api('/fixtures').then(setFx); loadIntake(); }, [tick]);
  const watch = (runId, name) => {
    setInv(null); setLive({ name, stages: {}, running: true });
    if (es.current) es.current.close();
    const src = new EventSource(`/api/runs/${runId}/events`); es.current = src;
    src.onmessage = m => { const ev = JSON.parse(m.data);
      if (ev.stage === 'complete') { src.close(); api('/invoices/' + ev.invoice_id).then(d => { setInv(d); setLive(l => ({ ...l, running: false })); refresh(); }); return; }
      if (ev.stage === 'error') { src.close(); setLive(l => ({ ...l, running: false, error: ev.detail })); return; }
      setLive(l => ({ ...l, sha: (ev.data && ev.data.sha) || l.sha, meta: (ev.data && ev.data.meta) || l.meta, extraction: (ev.data && ev.data.extraction) || l.extraction,
        stages: { ...l.stages, [ev.stage]: { ...(l.stages[ev.stage] || {}), ...ev, data: undefined } } })); };
    src.onerror = () => src.close();
  };
  const start = async (file) => {
    setInv(null); setLive({ name: file.name, stages: {}, running: true });
    const fd = new FormData(); fd.append('file', file);
    try { const res = await fetch('/api/invoices', { method: 'POST', body: fd }); const j = await res.json(); if (!res.ok) throw new Error(j.detail); watch(j.run_id, file.name); }
    catch (e) { setLive(l => ({ ...l, running: false, error: e.message })); }
  };
  const runFx = async f => { const b = await (await fetch(`/api/fixtures/${f.id}/pdf`)).blob(); start(new File([b], f.id + '.pdf', { type: 'application/pdf' })); };
  const sendMail = async () => { try { const r = await post('/intake/simulate', { fixture_id: mailFx, spoof });
      if (!r.processed.length) { toast(r.note); } else { toast(`Email received from ${r.sender}`); watch(r.processed[0].run_id, `Email attachment ${r.processed[0].filename}`); } loadIntake(); } catch (e) { toast(e.message); } };
  const checkInbox = async () => { try { const r = await post('/intake/poll', {}); toast(`${r.processed.length} new invoice(s) from the inbox`); if (r.processed.length) watch(r.processed[0].run_id, r.processed[0].filename); loadIntake(); } catch (e) { toast(e.message); } };
  const stagesFromInv = inv ? Object.fromEntries(inv.result.stages.map(s => [s.stage, s])) : null;
  const stages = inv ? { ...live.stages, ...stagesFromInv, extraction: live.stages.extraction || stagesFromInv.extraction } : (live ? live.stages : {});
  const extraction = inv ? inv.extraction : live && live.extraction;
  const srcFor = inv ? (p => `/api/invoices/${inv.id}/page.png?dpi=110&page=${p}`) : live && live.sha ? (p => `/api/preview/${live.sha}.png?dpi=110&page=${p}`) : null;
  const pages = inv ? inv.pages : (live && live.meta && live.meta.pages) || 1;
  return html`<div class="workspace">
    <div class="stack">
    <div class="panel"><header><h2>Inbox</h2><span class="small faint">${intake.mode}</span></header><div class="pad stack" style="gap:8px">
      ${intake.configured ? html`<button class="btn" onClick=${checkInbox}>Check inbox now</button>` : html`<div><label>Vendor email with attachment</label><select value=${mailFx} onChange=${e => setMailFx(e.target.value)}>${fx.map(f => html`<option value=${f.id}>${f.id}: ${f.scenario.slice(0, 44)}</option>`)}</select></div>
        <label style="display:flex;gap:8px;align-items:center;font-weight:400"><input type="checkbox" style="width:auto" checked=${spoof} onChange=${e => setSpoof(e.target.checked)} />Sent from a look-alike domain</label>
        <button class="btn" disabled=${live && live.running} onClick=${sendMail}>Deliver email</button>`}
      ${intake.messages.length > 0 && html`<div class="small muted">Recent messages</div>${intake.messages.slice(0, 4).map(m => html`<div class="small"><b>${m.subject || '(no subject)'}</b><div class="faint">${m.sender}, ${m.filenames}</div></div>`)}`}</div></div>
    <div class="panel"><header><h2>Run an invoice</h2></header>
      <div class=${'drop' + (over ? ' over' : '')} onDragOver=${e => { e.preventDefault(); setOver(true); }} onDragLeave=${() => setOver(false)}
        onDrop=${e => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (f) start(f); }}>
        Drop a PDF here, or <label style="display:inline;color:var(--accent);cursor:pointer;text-decoration:underline">choose a file<input type="file" accept="application/pdf" style="display:none" onChange=${e => e.target.files[0] && start(e.target.files[0])} /></label></div>
      <div class="small faint" style="padding:0 14px 8px">Demo invoices with a known correct outcome</div>
      <div class="demo-list">${fx.map(f => html`<div class="demo-item"><span class="id">${f.id}</span><span class="t">${f.scenario}</span>
        <button class="btn sec small" disabled=${live && live.running} onClick=${() => runFx(f)}>Run</button></div>`)}</div></div></div>
    <div>${!live ? html`<div class="panel"><div class="empty"><h2>Pick a demo invoice to watch it run</h2><p>Each stage appears as it executes: reading the document, checking the vendor and bank details, finding duplicates, matching the PO, comparing prices line by line, and checking goods receipts.</p></div></div>` : html`<div class="stack">
      <div class="row" style="align-items:center"><h1 style="flex:1">${live.name}</h1>${inv && html`<${Status} s=${inv.status} />`}${inv && inv.status !== 'APPROVED' && html`<button class="btn sec small" onClick=${() => goto('exceptions', inv.id)}>Open in exception workbench</button>`}</div>
      ${live.error && html`<div class="panel pad" style="border-color:var(--bad)"><b>Processing failed.</b> ${live.error}</div>`}
      <div class="view"><div>${srcFor || extraction ? html`<${Viewer} srcFor=${srcFor} pages=${pages} extraction=${extraction} scanned=${inv ? !Object.keys(extraction.evidence || {}).length : false} />` : html`<div class="panel"><div class="empty">Waiting for document</div></div>`}</div>
        <div class="stack"><${Ladder} stages=${stages} checks=${inv && inv.result.checks} />${inv && html`<${Decision} invoice=${inv} />`}</div></div></div>`}</div></div>`;
}

function Exceptions({ tick, refresh, toast, selected, setSelected }) {
  const [list, setList] = useState([]); const [inv, setInv] = useState(null); const [pending, setPending] = useState(true);
  useEffect(() => { api('/invoices').then(l => { const ex = l.filter(i => i.status !== 'APPROVED' || (selected === i.id));
      setList(ex); if (!selected && ex.length) setSelected(ex[0].id); }); }, [tick]);
  const load = useCallback(id => api('/invoices/' + id).then(setInv), []);
  useEffect(() => { if (selected) load(selected); }, [selected, tick]);
  const done = res => { setInv(res); refresh(); };
  return html`<div class="stack"><div><h1>Exception workbench</h1><div class="muted">Invoices the system would not pay on its own. Resolve them here; checks re-run and every action is logged.</div></div>
    <div class="exc"><div class="panel"><header><h2>Queue</h2><span class="small faint">${list.length} open</span></header>
      ${list.length === 0 ? html`<div class="empty">No exceptions. Run a demo invoice that fails a control.</div>` : html`<table><tbody>${list.map(i => html`<tr class="click ${selected === i.id ? 'sel' : ''}" onClick=${() => setSelected(i.id)}><td><b>${i.number || 'no number'}</b><div class="small faint">${i.filename}</div></td><td class="r"><${Status} s=${i.status} /><div class="small faint nums">${money(i.total, i.currency)}</div></td></tr>`)}</tbody></table>`}</div>
      <div>${!inv ? html`<div class="panel"><div class="empty">Select an invoice</div></div>` : html`<div class="stack">
        <div class="row" style="align-items:center"><h1 style="flex:1">${inv.number || 'Invoice without a number'}</h1><span class="muted">${inv.vendor ? inv.vendor.name : 'Unknown vendor'}</span><${Status} s=${inv.status} /></div>
        <div class="view"><${Viewer} srcFor=${p => `/api/invoices/${inv.id}/page.png?dpi=110&page=${p}`} pages=${inv.pages} extraction=${inv.extraction} />
          <div class="stack"><${Decision} invoice=${inv} /></div></div>
        ${(inv.status === 'APPROVED' || inv.status === 'REVIEW') && html`<${CancelPanel} invoice=${inv} onDone=${done} toast=${toast} key=${'c' + inv.id + inv.status} />`}
        ${inv.status !== 'APPROVED' && inv.status !== 'CANCELLED' && html`<div class="grid2"><${Actions} invoice=${inv} onDone=${done} toast=${toast} key=${inv.id + inv.status} /><${Draft} draft=${inv.draft} toast=${toast} /></div>`}
        <${Audit} events=${inv.audit} /></div>`}</div></div></div>`;
}

/* ---------- app shell ---------- */
function App() {
  const [tab, setTab] = useState('overview'); const [tick, setTick] = useState(0); const [sel, setSel] = useState(null);
  const [msg, setMsg] = useState(''); const [stat, setStat] = useState(''); const [open, setOpen] = useState(0);
  const refresh = () => setTick(t => t + 1);
  const toast = m => { setMsg(m); setTimeout(() => setMsg(''), 2600); };
  useEffect(() => { api('/status').then(s => setStat(s.extraction)); }, []);
  useEffect(() => { api('/invoices').then(l => setOpen(l.filter(i => i.status !== 'APPROVED').length)); }, [tick]);
  const goto = (t, id) => { if (id) setSel(id); setTab(t); };
  const reset = async () => { if (!confirm('Reset all demo data to the starting state?')) return; await post('/reset', {}); setSel(null); refresh(); toast('Demo data reset'); };
  return html`<div>
    <div class="top"><div class="brand">Veritas AP<span>invoice intelligence</span></div>
      <nav class="tabs">${[['overview', 'Overview'], ['process', 'Process'], ['exceptions', 'Exceptions']].map(([k, l]) => html`<button class="tab" aria-current=${tab === k} onClick=${() => setTab(k)}>${l}${k === 'exceptions' && open > 0 ? html`<span class="count">${open}</span>` : ''}</button>`)}</nav>
      <div class="sp"></div><span class="chip-top">Extraction: ${stat}</span><button class="btn-ghost" onClick=${reset}>Reset demo data</button></div>
    <main>${tab === 'overview' ? html`<${Overview} tick=${tick} refresh=${refresh} toast=${toast} goto=${goto} />`
      : tab === 'process' ? html`<${Process} tick=${tick} refresh=${refresh} toast=${toast} goto=${goto} />`
      : html`<${Exceptions} tick=${tick} refresh=${refresh} toast=${toast} selected=${sel} setSelected=${setSel} />`}</main>
    ${msg && html`<div class="toast" role="status">${msg}</div>`}</div>`;
}
render(html`<${App} />`, document.getElementById('app'));
