/* Filtering, sorting, every figure on the pages, and the CSV files. No HTML here.
   S (state) is declared in this file because filters and language decide the figures and their wording. */
const S = { page: "overview", from: "", to: "", op: "", berth: "", vessel: "", crane: "", by: "", low: false, sort: "", find: "", pg: 0, open: "", todo: "",
  lang: store.get("tdr_lang") === "en" ? "en" : "vi", theme: store.get("tdr_web_theme") === "dark" ? "dark" : "light", span: "", kpiPanel: false, kpiText: null, kpiBad: false, per: "", rank: "", mon: "", scope: false, see: {} };
const L = (vi, en) => S.lang === "en" ? en : vi;
const inVi = f => { const lang = S.lang; S.lang = "vi"; try { return f(); } finally { S.lang = lang; } };  // files keep one wording whatever the screen language

const QC7 = ["GC01", "GC02", "GW01", "GW02", "GW03", "GW04", "GW05"];  // the port has exactly 7 quay cranes. Any other code is a typing error, not a new crane
const loc = () => L("vi-VN", "en-GB");
const nf = n => new Intl.NumberFormat(loc()).format(n), n1 = n => new Intl.NumberFormat(loc(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(n);
const p2 = n => String(n).padStart(2, "0"), day = d => `${p2(d.getDate())}/${p2(d.getMonth() + 1)}`, hm = d => `${p2(d.getHours())}:${p2(d.getMinutes())}`;
const date = d => `${day(d)}/${d.getFullYear()}`, dt = d => d ? `${day(d)}/${p2(d.getFullYear() % 100)} ${hm(d)}` : L("Chưa có", "Missing"), full = d => d ? `${date(d)} ${hm(d)}` : "";
const iso = d => `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())}`;
const sumOf = (list, f) => list.reduce((s, x) => s + (f(x) || 0), 0);

/* KPI level: the one this person chose, else the one from the server */
const KPI_KEY = "tdr_kpi_target", KPI_MIN = 1, KPI_MAX = 200;
const kpiFrom = text => { const t = String(text ?? "").trim().replace(",", "."), v = Number(t); return t && v >= KPI_MIN && v <= KPI_MAX ? v : null; };
const ownKpi = () => kpiFrom(store.get(KPI_KEY)), kpi = () => ownKpi() ?? NET.data?.kpi ?? 45;
const kpiShown = () => new Intl.NumberFormat(loc(), { maximumFractionDigits: 2 }).format(kpi());
const rated = c => c.nmph != null, isLow = c => rated(c) && c.nmph < kpi();
const rate = c => {  // 44,96 under a level of 45 must not be shown as "45,0 below 45"
  const v = c.nmph, near = isLow(c) && v.toFixed(1) === kpi().toFixed(1);
  return near ? new Intl.NumberFormat(loc(), { minimumFractionDigits: 2, maximumFractionDigits: 3 }).format(v) : n1(v);
};

/* The one set of calls behind every figure, by ATB in port time, newest first */
const scoped = () => NET.data.calls.filter(c => { const d = iso(c.atb); return (!S.from || d >= S.from) && (!S.to || d <= S.to) && (!S.op || c.op === S.op) && (!S.berth || c.berth === S.berth) && (!S.vessel || (c.shipKey || c.name) === S.vessel); });
const plainText = s => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/g, "d");
const found = c => S.page !== "vessels" || !S.find.trim() || plainText(c.name + " " + c.voyage).includes(plainText(S.find.trim()));

const SORTS = { name: c => c.name, voyage: c => c.voyage, op: c => c.op, berth: c => c.berth, atb: c => +c.atb, atd: c => c.atd && +c.atd, stay: c => c.stay, qc: c => c.craneCount, nmph: c => c.nmph, conts: c => c.conts, teu: c => c.teu,
  flag: c => c.flags.length ? "0" + c.flags[0].text : c.wait ? "1" + (c.wait.short || "") : "" };
const sortNow = () => { const [key, dir] = S.sort.split("."); return SORTS[key] ? { key, down: dir === "desc" } : { key: "atb", down: true }; };
function sorted(calls) {  // the whole filtered set, before paging. A missing figure goes last in both directions
  const { key, down } = sortNow(), of = SORTS[key], none = v => v == null || v === "";
  return [...calls].sort((a, b) => {
    const x = of(a), y = of(b);
    if (none(x) || none(y)) return none(x) - none(y) || b.atb - a.atb;
    return (typeof x === "string" ? x.localeCompare(y, "vi", { numeric: true }) : x - y) * (down ? -1 : 1) || b.atb - a.atb;
  });
}
function shown(calls) {  // same set for the table, the count, the button and the file
  const list = calls.filter(c => (!S.low || isLow(c)) && found(c));
  return S.page === "vessels" ? sorted(list) : list;
}
function todo(calls = NET.data.calls) {  // one entry per call with all its notes. Two reports of one call share a group and count once
  const done = new Set(), out = [];
  for (const c of calls) {
    const fresh = c.flags.filter(f => { const key = f.group ? `${f.kind}/${f.group}` : `${c.id}/${f.text}/${f.detail}`; return !done.has(key) && done.add(key); });
    if (fresh.length) out.push({ c, flags: fresh });
  }
  return out;
}

/* The same, for the latest import only: reports kept out of the figures, and reports counted but with a note */
function recent() {
  const b = NET.data.last, mine = id => !!b && b.reports.includes(id), held = [...(b?.held || []), ...NET.data.held.filter(x => x.noAtb && mine(x.report))], items = todo(NET.data.calls.filter(c => mine(String(c.reportId ?? c.id))));
  return { held, items, n: held.length + items.length };
}

/* Cargo of one call. shift already holds both directions */
const WORK = ["dis", "load", "shift"], add = a => (a || []).reduce((s, x) => s + (x || 0), 0);
const sizes = a => Array.isArray(a) && a.length && a.every(x => asNumber(x) != null) ? add(a) : null;  // a missing size is not a zero
const part = (c, k, side) => sizes(c.cargo[k]?.[side]), worked = (c, k) => { const a = part(c, k, "full"), b = part(c, k, "empty"); return a == null || b == null ? null : a + b; };
const cargoWhole = c => !!c.cargo && WORK.every(k => worked(c, k) != null), cargoSum = c => sumOf(WORK, k => worked(c, k)), cargoFits = c => cargoWhole(c) && cargoSum(c) === c.conts;  // details must add up to the report total

/* Hours of one crane on one call, in seconds. null = not enough to compute, never zero */
const GROUPS = [1, 2, 3];
function qcStats(c, x) {
  const stops = c.delays.filter(d => d.crane === x.crane);
  if (x.review || !(x.gross > 0) || !(x.conts >= 0) || x.conts == null || stops.some(d => !GROUPS.includes(d.group) || !(d.hours >= 0) || d.hours == null)) return null;
  const gross = Math.round(x.gross * 3600), of = k => sumOf(stops.filter(d => d.group === k), d => Math.round(d.hours * 3600)), port = of(1), line = of(2), force = of(3);
  const net = gross - line - force, driving = net - port;
  return driving > 0 ? { crane: x.crane, moves: x.conts, gross, port, line, force, net, driving } : null;
}
const stopped = x => x.port + x.line + x.force;
const unmatched = c => [...new Set(c.delays.map(d => d.crane).filter(k => !c.qc.some(x => x.crane === k)))];
const isRevision = c => c.flags.some(f => f.kind === "revision");
// Hired GS equipment only: nothing is missing, so the call is not listed among those to check
const noCranes = c => c.qcIssue === "gs" ? L("Tàu dùng thiết bị GS, không có số liệu QC", "Worked with GS equipment, no QC figures") : L("Chưa có số liệu QC", "No QC figures yet");
function heldWhy(c) {
  if (!c.qc.length) return c.flags.find(f => f.kind === "missing_qc")?.detail || noCranes(c);
  const said = new Map();  // a reason shared by the whole call is said once, a crane's own reason keeps its name
  for (const x of c.qc) for (const s of (x.review || (QC7.includes(x.crane) ? "" : L(`Mã ${x.crane} không có trong 7 cẩu của cảng. Sửa mã trong Excel rồi nhập lại`, `Code ${x.crane} is not one of the 7 port cranes. Correct it in Excel and import again`))).split(/\.\s+|\.$/).filter(Boolean)) said.set(s, [...(said.get(s) || []), x.crane]);
  const out = [...said].map(([s, who]) => /^(Mã|Code) /.test(s) || s.includes("trong Excel") || (who.length === c.qc.length && who.length > 1) || who.every(k => s.startsWith(k)) ? s : `${who.join(", ")}: ${s}`);
  const lost = unmatched(c);
  if (lost.length) out.push(L("Chưa ghép được giờ ngưng với bảng cẩu", "Stop hours do not match the crane table") + ` (${lost.join(", ")})`);
  if (!out.length && c.qc.some(x => !qcStats(c, x))) out.push(L("Chưa đủ giờ làm hàng hoặc nhóm ngưng để tính", "Working hours or stop groups are incomplete"));
  return out.join(" / ") || L("Cần kiểm tra số chuyến", "Check the voyage number");
}
/* A call enters QC productivity only when all its cranes and all their stops are complete */
const PARTS = ["moves", "gross", "port", "line", "force", "net", "driving"], zero = () => Object.fromEntries(PARTS.map(k => [k, 0]));
function qcTotals(calls) {
  const byQC = new Map(QC7.map(crane => [crane, { crane, ...zero(), calls: 0, held: 0, ships: new Set() }])), total = zero(), holds = [], absent = [], lines = [];
  let used = 0;
  for (const c of calls) {
    if (!c.qc.length) { absent.push(c); continue; }
    const rows = c.qc.map(x => qcStats(c, x));
    if (isRevision(c) || rows.some(x => !x) || c.qc.some(x => !QC7.includes(x.crane)) || unmatched(c).length) {
      holds.push(c);
      for (const k of new Set(c.qc.map(x => x.crane))) if (byQC.has(k)) byQC.get(k).held++;
      for (const x of c.qc) lines.push({ c, crane: x.crane, moves: x.conts, stat: null, why: x.review || heldWhy(c) });
      continue;
    }
    used++;
    for (const x of rows) {
      const own = byQC.get(x.crane); own.calls++; own.ships.add(c.shipKey || c.name);
      for (const k of PARTS) { own[k] += x[k]; total[k] += x[k]; }
      lines.push({ c, crane: x.crane, moves: x.moves, stat: x });
    }
  }
  return { rows: [...byQC.values()], byQC, total, holds, absent, used, lines };
}
const qcLines = calls => qcTotals(calls).lines.filter(x => !S.crane || x.crane === S.crane);
const speed = (x, k) => x[k] > 0 ? n1(x.moves * 3600 / x[k]) : L("Chưa có", "None"), hours = seconds => n1(seconds / 3600);

/* Stops. breaks[] belongs to the whole ship, delays[] to single cranes. The two are never added together */
const stopGroup = n => [L("Cần đối chiếu", "To be checked"), L("Do cảng (Stop 1)", "Port (Stop 1)"), L("Do hãng tàu (Stop 2)", "Line (Stop 2)"), L("Bất khả kháng (Stop 3)", "Force majeure (Stop 3)")][n || 0];
const whose = n => n ? stopGroup(n) : L("Chưa ghi lý do", "No reason given");
const craneStops = calls => calls.flatMap(c => c.delays.filter(d => !S.crane || d.crane === S.crane).map(d => ({ c, d })));
/* Hours of a list of stops by group. A stop without hours is counted in miss, never added as zero */
function tally(list) {
  const t = { h: [0, 0, 0, 0], n: [0, 0, 0, 0], miss: [0, 0, 0, 0] };
  for (const x of list) { const g = GROUPS.includes(x.group) ? x.group : 0; t.n[g]++; if (asNumber(x.hours) == null) t.miss[g]++; else t.h[g] += x.hours; }
  return { ...t, all: add(t.h), times: add(t.n), lost: add(t.miss) };
}
const stopFile = calls => [...(S.crane ? [] : calls.flatMap(c => (c.breaks || []).map(x => ({ c, d: { ...x, crane: "Ca tau", ship: true } })))), ...craneStops(calls)];
/* One row per call, most hours first: the whole ship's hours, or only the chosen crane's */
function stopRank(calls) {
  const out = [];
  for (const c of calls) {
    const t = tally(S.crane ? c.delays.filter(d => d.crane === S.crane) : c.breaks || []), unread = !S.crane && !c.breaks;
    const total = S.crane ? (t.lost === t.times ? null : t.all) : c.stop ?? (t.lost || (c.net == null && t.times) ? null : t.all);
    if (total == null ? t.times : total > 0 || t.lost) out.push({ c, t, unread, total });
  }
  return out.sort((a, b) => (a.total == null) - (b.total == null) || b.total - a.total || b.c.atb - a.c.atb);
}

/* Files. Numbers stay unrounded numbers, text that could start a formula is quoted, a missing figure is an empty cell with its reason in Ghi chu */
const csvCell = x => typeof x === "number" ? String(x) : `"${String(x ?? "").replace(/^(?=\s*[=+@-])/, "'").replace(/"/g, '""')}"`;
const csvText = table => "\ufeff" + table.map(r => r.map(csvCell).join(",")).join("\r\n");
const shipHead = ["Tau", "Chuyen", "Hang tau", "Cau ben", "ATB", "ATD", "Gio nam cau", "Moves/gio", "Container", "TEU", "Ghi chu", "Gio Gross", "Gio Net", "Moves/gio nam cau (VMPH)", "Moves/gio Gross (GMPH)", "Do", "Xep", "Dao chuyen", "So cau"];
function shipRow(c) {
  const why = c.flags.map(f => f.text), fits = cargoFits(c), cannot = "chưa có đủ dữ liệu trong báo cáo";
  if (c.wait) why.push(`Chờ ${n1(c.wait.hours)} giờ: ${c.wait.why}`);
  if (c.nmph == null) why.push(`Chưa tính Moves/giờ: ${c.net == null ? "thiếu giờ Net" : cannot}`);
  if (c.net == null) why.push(`Chưa tính giờ Net: ${c.flags.find(f => ["break", "net"].includes(f.kind))?.detail || cannot}`);
  for (const [k, label] of [["stay", "giờ nằm cầu"], ["gross", "giờ Gross"], ["vmph", "VMPH"], ["gmph", "GMPH"]]) if (c[k] == null) why.push(`Thiếu ${label}`);
  if (!c.cargo) why.push("Báo cáo không có bảng hàng hóa"); else if (!cargoWhole(c)) why.push("Bảng hàng hóa còn thiếu số"); else if (!fits) why.push(`Bảng hàng hóa cộng ${cargoSum(c)}, tổng báo cáo ${c.conts ?? "chưa có"}, để trống dỡ, xếp, đảo chuyển`);
  if (c.craneCount == null) why.push("Chưa có số cẩu");
  return [c.name, c.voyage, c.op, c.berth, full(c.atb), full(c.atd), c.stay, c.nmph, c.conts, c.teu, why.join("; "), c.gross, c.net, c.vmph, c.gmph, ...WORK.map(k => fits ? worked(c, k) : null), c.craneCount];
}
function qcRow({ c, crane, moves, stat: s, why }) {
  const h = v => +(v / 3600).toFixed(2), r = k => +(s.moves * 3600 / s[k]).toFixed(1);
  return [c.name, c.voyage, full(c.atb), crane, moves, ...(s ? [h(s.gross), h(s.port), h(s.line), h(s.force), h(s.net), h(s.driving), r("gross"), r("net"), r("driving"), ""] : [...Array(9).fill(""), "Chua tinh: " + why])];
}
// An inferred group is said in Ghi chu. Trach nhiem keeps exactly four values, so it can be filtered and added in Excel
const stopNote = d => [d.basis === "crane" ? "Trách nhiệm theo bảng cẩu" : "", d.outside > .01 ? `${n1(d.outside)} giờ ngoài giờ làm hàng, không trừ vào Net` : "", d.hours == null ? "Thiếu giờ, chưa tính" : ""].filter(Boolean).join("; ");
const stopRow = ({ c, d }) => [c.name, c.voyage, full(c.atb), d.crane, d.kind || "", d.ship ? whose(d.group) : stopGroup(d.group), d.hours == null ? "" : +d.hours.toFixed(2), full(asDate(d.from)), full(asDate(d.to)), stopNote(d)];
const exportRows = calls => ({ market: x => x, containers: x => x, forecast: forecastRows, berthplan: planRows, config: () => [] }[S.page] || listRows)(calls);
function listRows(calls) { return S.page === "cranes" ? qcLines(calls) : S.page === "delays" ? stopFile(calls) : shown(calls); }
function exportFile() {
  const tail = S.crane ? "_" + S.crane : "";
  return inVi(() => { const rows = exportRows(scoped()); return S.page === "market" || S.page === "containers" ? cargoFile(rows) : S.page === "forecast" ? forecastFile(rows) : S.page === "berthplan" ? berthFile(rows) : S.page === "cranes" ? [`qc${tail}_${rows.length}_dong.csv`, [["Tau", "Chuyen", "ATB", "Cau", "Moves", "Gio Gross", "Gio do cang (Stop 1)", "Gio do hang tau (Stop 2)", "Gio bat kha khang (Stop 3)", "Gio khai thac", "Gio van hanh", "Toc do Gross", "Nang suat khai thac", "Nang suat van hanh", "Ghi chu"], ...rows.map(qcRow)]]
    : S.page === "delays" ? [`ngung${tail}_${rows.length}_lan.csv`, [["Tau", "Chuyen", "ATB", "Cau", "Nguyen nhan", "Trach nhiem", "Gio", "Tu", "Den", "Ghi chu"], ...rows.map(stopRow)]]
      : [`tdr_${rows.length}_chuyen.csv`, [shipHead, ...rows.map(shipRow)]]; });
}
