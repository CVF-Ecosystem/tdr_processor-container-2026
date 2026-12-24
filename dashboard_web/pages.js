/* What each page shows. Every function returns HTML text built from the state S and the figures in figures.js.
   Text coming from the server always passes through esc(). */
const OLD = (() => { const at = document.querySelector('meta[name="tdr-old-dashboard"]')?.content || ""; return at && new URL(at, location.href).pathname !== location.pathname ? at : ""; })();
const PAGES = ["overview", "vessels", "cranes", "delays", "market", "containers", "forecast", "berthplan", "config"], CARGO = ["market", "containers", "forecast"];
const pageName = k => ({ overview: L("Tổng quan", "Overview"), vessels: L("Tàu", "Vessels"), cranes: L("Năng suất QC", "QC productivity"), delays: L("Ngưng làm hàng", "Stoppages"), more: L("Thêm", "More"),
  market: L("Thị trường", "Market"), containers: "Container", forecast: L("Dự báo", "Forecast"), berthplan: L("Kế hoạch cầu bến", "Berth plan"), config: L("Hệ thống", "System") })[k] || "";
const ICON = { overview: "M3 3h7v7H3zM14 3h7v4h-7zM14 11h7v10h-7zM3 14h7v7H3z", vessels: "M3 17l2 4h14l2-4-9-3zM6 15V8h12v7M9 8V4h6v4", cranes: "M4 21V5l14-2v4H8v14M18 7v6M16 13h4",
  delays: "M12 7v5l3 2M12 21a9 9 0 100-18 9 9 0 000 18z", cargo: "M3 8l9-5 9 5v8l-9 5-9-5zM3 8l9 5 9-5M12 13v8", berthplan: "M12 8a2.5 2.5 0 100-5 2.5 2.5 0 000 5zM12 8v13M5 13a7 7 0 0014 0M9 11h6",
  config: "M4 6h16M4 12h16M4 18h16M8 4v4M16 10v4M10 16v4", warn: "M12 4l9 16H3zM12 10v4M12 17v.5", more: "M5 12h.01M12 12h.01M19 12h.01" };
const ico = k => `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICON[k]}"/></svg>`;
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const wideTable = () => innerWidth >= 1360, widest = () => innerWidth >= 1480;  // fewer columns when there is no room, never smaller or cut text
const calls_ = n => `${nf(n)} ${L("chuyến", n === 1 ? "call" : "calls")}`, h_ = v => `${n1(v)} ${L("giờ", "h")}`, MOVES = () => L("moves/giờ", "moves/h");
const missing = text => `<span class="na">${text || L("Chưa có", "Missing")}</span>`;

/* ---------- Frame ---------- */
const headName = k => CARGO.includes(k) ? `${L("Hàng hóa", "Cargo")} · ${pageName(k)}` : pageName(k);
const goLink = (id, label = pageName(id), sub) => `<a href="${esc(addressOf({ page: id }))}" data-go="${id}" ${sub ? 'class="sub"' : ""} ${S.page === id ? 'aria-current="page"' : ""}>${sub ? "" : ico(id)}${label}</a>`;
function sideNav() {
  return `<nav class="side" aria-label="${L("Trang", "Pages")}"><div class="brand"><img src="logo.jpg" alt="Logo Cảng Sài Gòn"><div><b>TÂN THUẬN</b><span>${L("Báo cáo tàu TDR", "Vessel reports TDR")}</span></div></div>
   ${PAGES.slice(0, 4).map(k => goLink(k)).join("")}
   <div class="grp">${ico("cargo")}${L("Hàng hóa", "Cargo")}</div>${CARGO.map(k => goLink(k, pageName(k), true)).join("")}${goLink("berthplan")}<div class="foot">${goLink("config")}</div></nav>`;
}
const bottomNav = () => `<nav class="bottom" aria-label="${L("Trang", "Pages")}">${goLink("overview", pageName("overview"))}${goLink("vessels", pageName("vessels"))}${goLink("cranes", "QC")}${goLink("delays", pageName("delays"))}${goLink("more").replace("<a ", [...CARGO, "berthplan", "config"].includes(S.page) ? '<a aria-current="true" ' : "<a ")}</nav>`;
const langButtons = () => `<span class="seg" role="group" aria-label="${L("Ngôn ngữ", "Language")}">${["vi", "en"].map(k => `<button data-lang="${k}" aria-pressed="${S.lang === k}">${k.toUpperCase()}</button>`).join("")}</span>`;
const stampText = () => !NET.data ? "" : `${stale() ? L("Lần đọc được gần nhất", "Last good reading") : L("Số liệu đọc lúc", "Figures read at")} ${hm(NET.data.readAt)} ${L("ngày ", "")}${date(NET.data.readAt)}`;
function topBar(rows) {
  const unit = S.page === "cranes" ? (S.crane ? L("chuyến", "calls") : L("dòng", "rows")) : S.page === "delays" ? L("lần ngưng", "stops") : S.page === "forecast" ? groupName(fby()).toLowerCase() : S.page === "berthplan" ? (monthly() ? L("tháng", "months") : L("ngày", "days")) : L("chuyến", "calls");
  return `<header class="top"><div><h1>${headName(S.page)}</h1><span class="stamp"><span id="stamp">${stampText()}</span>${NET.data?.provisional ? ` · <button class="link prov" data-act="todo">${L("Tổng tạm tính", "Totals provisional")}</button>` : ""}</span></div>${NET.data && !NET.data.provisional && !stale() ? `<span class="org" aria-hidden="true"><img src="logo.jpg" alt=""><b>TÂN THUẬN</b></span>` : ""}<div class="tools">
    <button class="btn" data-act="refresh">${L("Làm mới", "Refresh")}</button>
    ${PAGES.includes(S.page) && S.page !== "config" ? `<button class="btn ${S.page === "overview" ? "" : "main"}" data-act="export" aria-label="${L("Tải về", "Download")} ${nf(rows.length)} ${unit}" ${stale() || !rows.length ? "disabled" : ""}><span>${L("Tải về", "Download")}<span class="txt"> ${nf(rows.length)} ${unit}</span></span></button>` : ""}
    ${langButtons()}
    <button class="btn" data-act="theme">${S.theme === "dark" ? L("Nền sáng", "Light") : L("Nền tối", "Dark")}</button></div></header>`;
}
const spans = () => { const n = NET.data.readAt, y = n.getFullYear(), m = n.getMonth(), at = (a, b) => iso(new Date(a, b, 1)); return [["month", L("Tháng này", "This month"), at(y, m)], ["quarter", L("Quý này", "This quarter"), at(y, m - m % 3)], ["year", L("Năm nay", "This year"), at(y, 0)]]; };
/* In January the month, the quarter and the year start on the same day, so keep what the reader picked */
const spanNow = () => { if (!S.from && !S.to) return ""; const same = S.to ? [] : spans().filter(x => x[2] === S.from); return (same.find(x => x[0] === S.span) || same[0] || ["custom"])[0]; };
const anyFilter = () => S.from || S.to || S.op || S.berth || S.vessel;
function scopeBar(calls) {
  const pick = (k, all, list) => {  // a saved link may name something no longer in the data. Show it, so an empty page explains itself
    const items = !S[k] || list.some(x => x[0] === S[k]) ? list : [...list, [S[k], S[k]]];
    return `<label><select data-f="${k}" class="${S[k] ? "on" : ""}" aria-label="${all}"><option value="">${all}</option>${items.map(([v, t]) => `<option value="${esc(v)}" ${S[k] === v ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></label>`;
  };
  const same = list => list.map(x => [x, x]), span = calls.length ? `ATB ${date(calls[calls.length - 1].atb)}–${date(calls[0].atb)}` : L("không có chuyến nào khớp", "nothing matches");
  return `<div class="scope ${S.scope ? "open" : ""}">
    <label><select data-span class="${spanNow() ? "on" : ""}" aria-label="${L("Khoảng thời gian", "Period")}"><option value="">${L("Mọi thời gian", "All time")}</option>${spans().map(([k, t]) => `<option value="${k}" ${spanNow() === k ? "selected" : ""}>${t}</option>`).join("")}${spanNow() === "custom" ? `<option value="custom" selected>${L("Tự chọn ngày", "Chosen dates")}</option>` : ""}</select></label>
    <label>${L("ATB từ", "ATB from")} <input type="date" data-f="from" value="${esc(S.from)}" class="${S.from ? "on" : ""}"></label><label>${L("đến", "to")} <input type="date" data-f="to" value="${esc(S.to)}" class="${S.to ? "on" : ""}"></label>
    ${pick("op", L("Mọi hãng tàu", "All lines"), same(NET.data.ops))}${pick("berth", L("Mọi cầu bến", "All berths"), same(NET.data.berths))}${pick("vessel", L("Mọi tàu", "All vessels"), NET.data.ships)}
    <span class="say"><b>${calls_(calls.length)}</b> · ${span}${anyFilter() ? ` · <button class="link" data-act="clear">${L("Xóa lọc", "Clear")}</button>` : ""}</span>
    <button class="btn tog" data-act="scope" aria-expanded="${S.scope}">${L("Lọc", "Filter")}</button></div>`;
}
const halt = (title, text, extra = "") => `<section class="panel halt">${ico("warn")}<h2>${title}</h2><p>${text}</p>${extra}</section>`;

/* Hours of n stops of which miss have no hours in the report */
const hourText = (h, n, miss, unit = "") => n && miss === n ? missing(L("Thiếu giờ", "No hours")) : n1(h) + unit, missNote = miss => miss ? L(`${nf(miss)} lần thiếu giờ, chưa cộng`, `${nf(miss)} without hours, not added`) : "";

/* ---------- Overview ---------- */
const perf = c => rated(c) ? `<span class="st ${isLow(c) ? "low" : ""}"><i></i>${rate(c)} ${MOVES()} · ${isLow(c) ? L("dưới", "below") : L("đạt", "meets")} KPI ${kpiShown()}</span>` : missing(L("Chưa tính được năng suất", "Productivity not computed"));
/* The daily job: exactly one report came in and it was counted */
const lastOne = () => { const b = NET.data.last; return b && b.processed === 1 && !b.held.length && b.reports.length === 1 && NET.data.calls.find(c => String(c.reportId ?? c.id) === b.reports[0]); };
const checkNew = n => L(`Kiểm tra ${nf(n)} báo cáo lần này`, `Check ${nf(n)} report${n === 1 ? "" : "s"} of this import`);
function lastBand(items) {  // the daily job: one report of one ship was just imported, look at that ship
  const n = items.length + NET.data.held.length, b = NET.data.last, one = lastOne(), late = recent().n, alone = one || (b && !b.processed && b.held.length === 1), all = L(`Tất cả cần kiểm tra (${nf(n)})`, `All to check (${nf(n)})`);
  // Two scopes, never the same words: this import is the button that stands out, everything still open is a link beside it
  const need = `<span class="checks">${late ? `<button class="need now" ${one ? `data-open="${esc(one.id)}"` : 'data-act="recent"'}>${ico("warn")}${alone ? L("Kiểm tra báo cáo này", "Check this report") : checkNew(late)}</button>${n > late ? `<button class="link" data-act="todo">${all}</button>` : ""}` : n ? `<button class="need" data-act="todo">${ico("warn")}${all}</button>` : `<span class="need none">${L("Không có chuyến cần kiểm tra", "Nothing to check")}</span>`}</span>`;
  const title = L("Báo cáo vừa nhập", "Latest report"), when = b?.at ? `${L("Nhập lúc", "Imported")} ${hm(b.at)} ${L("ngày ", "")}${date(b.at)}` : "", band = (cls, inner) => `<section class="batch ${cls}" aria-label="${title}">${inner}${need}</section>`;
  if (!b) return band("", `<h2>${title}</h2><span class="when">${L("Chưa có thông tin lần nhập gần nhất", "No record of the latest import")}</span>`);
  if (one) return band("", `<h2>${title}</h2><button class="link ship" data-open="${esc(one.id)}">${esc(one.name)} · ${esc(one.voyage)}</button><span class="when">${esc(one.berth)} · ATB ${dt(one.atb)}</span>${perf(one)}${one.flags.length ? `<span class="wait">${esc(one.flags[0].text)}</span>` : ""}${b.at ? `<span class="when">${L("Nhập lúc", "Imported")} ${hm(b.at)} ${day(b.at)}</span>` : ""}`);
  if (!b.processed && b.held.length === 1) { const x = b.held[0]; return band("bad", `<h2>${L("Báo cáo vừa nhập chưa vào số liệu", "Latest report not counted yet")}</h2><span class="ship">${esc(x.ship || x.file)}</span><b class="wait">${esc(x.reason)}</b><span class="when">${esc(x.next)}</span>`); }
  const other = b.skipped - b.held.length;
  return band(b.held.length ? "bad" : "", `<h2>${L("Lần nhập gần nhất", "Latest import")}</h2><span class="when">${when}</span><span>${L(`${nf(b.processed)} chuyến đã vào số liệu`, `${nf(b.processed)} counted`)}${b.held.length ? ` · <b class="wait">${L(`${nf(b.held.length)} báo cáo chưa vào`, `${nf(b.held.length)} not counted`)}</b>` : ""}${other > 0 ? ` · ${L(`${nf(other)} tệp bỏ qua`, `${nf(other)} files skipped`)}` : ""}</span>`);
}
function kpiCards(calls) {
  const mean = (list, f) => list.length ? sumOf(list, f) / list.length : null, big = (v, unit) => v == null ? L("Chưa có", "None") : `${v} <i>${unit}</i>`;
  const ok = calls.filter(rated), low = ok.filter(isLow).length, stay = calls.filter(c => c.stay > 0 && !c.flags.some(f => f.kind === "date")), waits = calls.filter(c => c.wait && c.wait.hours >= 72).length, noQty = calls.filter(c => c.teu == null || c.conts == null).length;
  const prov = calls.some(isRevision) ? `<small class="w">${L("Tạm tính · cần đối chiếu số chuyến", "Provisional · check voyage numbers")}</small>` : "";
  const st = tally(calls.flatMap(c => c.breaks || [])), noStop = calls.filter(c => !c.breaks).length, noHours = st.times && st.lost === st.times, lack = [noStop && L(`${nf(noStop)} chuyến chưa đọc được bảng ngưng`, `${nf(noStop)} calls without a stop table`), missNote(st.lost)].filter(Boolean).join(" · ");
  const some = k => calls.some(c => c[k] != null);
  const lines = NET.data.ops.map(o => [o, ok.filter(c => c.op === o)]).filter(x => x[1].length).sort((a, b) => b[1].length - a[1].length), show = lines.slice(0, 5).map(([o, cs]) => [o, mean(cs, c => c.nmph)]).sort((a, b) => a[0].localeCompare(b[0], "vi")), top = Math.max(70, kpi(), ...show.map(x => x[1]));
  return `<section class="kpis" aria-label="${L("Số chính theo bộ lọc đang chọn", "Main figures for the chosen filters")}">
   <button class="kpi" data-go="vessels"><span>${L("Chuyến tàu", "Vessel calls")}</span><strong>${nf(calls.length)}</strong>${prov || `<small>${L("theo bộ lọc đang chọn", "for the chosen filters")}</small>`}</button>
   <div class="kpi"><span>${L("Sản lượng", "Throughput")}</span><strong>${some("teu") ? big(nf(sumOf(calls, c => c.teu)), "TEU") : big(null)}</strong>${prov}${noQty ? `<small class="w">${L(`${nf(noQty)} chuyến thiếu số lượng, chưa cộng`, `${nf(noQty)} calls without quantity, not added`)}</small>` : ""}${!prov && !noQty ? `<small>${some("conts") ? `${nf(sumOf(calls, c => c.conts))} container` : ""}</small>` : ""}</div>
   <button class="kpi" data-act="low" aria-pressed="${S.low}"><span>${L("Năng suất tàu TB", "Avg. vessel productivity")}</span><strong>${big(ok.length ? n1(mean(ok, c => c.nmph)) : null, MOVES())}</strong><small><u>${L(`${nf(low)} chuyến dưới KPI ${kpiShown()}`, `${nf(low)} calls below KPI ${kpiShown()}`)}</u></small></button>
   <div class="kpi"><span>${L("Giờ nằm cầu TB", "Avg. time at berth")}</span><strong>${big(stay.length ? n1(mean(stay, c => c.stay)) : null, L("giờ", "h"))}</strong>${stay.length < calls.length ? `<small class="w">${L(`Chưa tính ${calls.length - stay.length} chuyến cần kiểm tra ngày`, `${calls.length - stay.length} calls left out, check dates`)}</small>` : `<small>${waits ? L(`${waits} chuyến chờ trên 3 ngày`, `${waits} calls waited over 3 days`) : L("mỗi chuyến tàu", "per call")}</small>`}</div>
   <button class="kpi" data-go="delays"><span>${L("Tàu ngưng làm hàng", "Ship stoppages")}</span><strong>${big(noStop === calls.length || noHours ? null : n1(st.all), L("giờ", "h"))}</strong>${st.times || !lack ? `<small>${L(`${nf(st.times)} lần`, `${nf(st.times)} stops`)}${st.all ? ` · ${Math.round(st.h[1] / st.all * 100)}% ${L("do cảng", "by port")}` : ""}</small>` : ""}${calls.length && lack ? `<small class="w">${lack}</small>` : ""}</button>
   <div class="kpi wide"><span>${L("Moves/giờ theo hãng", "Moves/h by line")} <em>${L("vạch", "mark")} = KPI ${kpiShown()}${lines.length > 5 ? ` · ${L("5 hãng nhiều chuyến nhất", "5 busiest lines")}` : ""}</em></span><div class="ops">${show.map(([o, v]) =>
     `<span title="${esc(o)}">${esc(o)}</span><div><i style="width:${v / top * 100}%"></i><u style="left:${Math.min(99, kpi() / top * 100)}%"></u></div><b>${n1(v)}</b>`).join("")}</div></div></section>`;
}

/* ---------- Calls ---------- */
// Widths follow the longest real content (ship names of 19 characters, voyages of 13), so nothing is cut at 1366.
// Fifth value: when the column appears. x = wide screens, q = wide, one step later on Tàu, v = widest and only on Tàu
const columns = () => [["name", L("Tàu", "Vessel"), 192, 1], ["voyage", L("Chuyến", "Voyage"), 122, 1], ["op", L("Hãng tàu", "Line"), 84, 1, "x"], ["berth", L("Cầu bến", "Berth"), 66, 1], ["atb", "ATB", 114], ["atd", "ATD", 114, 0, "v"], ["stay", L("Giờ nằm cầu", "At berth (h)"), 92, 0, "x"],
  ["qc", L("Số cẩu", "Cranes"), 76, 0, "q"], ["nmph", L("Moves/giờ", "Moves/h"), 118], ["conts", "Cont.", 58, 0, "x"], ["teu", "TEU", 58], ["flag", L("Ghi chú", "Notes"), 160, 1]];
function cell(c, k) {
  if (k === "atb" || k === "atd") return c[k] ? dt(c[k]) : missing();
  if (k === "stay") return c.stay == null ? missing() : c.flags.some(f => f.kind === "date") ? `<b class="bad">${nf(c.stay)} ⚠</b>` : n1(c.stay);
  if (k === "qc") return c.craneCount == null ? missing() : nf(c.craneCount);
  if (k === "nmph") return rated(c) ? `<span class="st ${isLow(c) ? "low" : ""}"><i></i>${rate(c)} ${isLow(c) ? L("Dưới", "Below") : L("Đạt", "Meets")}</span>` : missing(L("Chưa tính", "Not computed"));
  if (k === "conts" || k === "teu") return c[k] == null ? missing() : nf(c[k]);
  if (k === "flag") return c.flags.length ? `<span class="chip w" title="${esc(c.flags.map(f => f.text).join(" · "))}">${esc(c.flags[0].text)}${c.flags.length > 1 ? ` +${c.flags.length - 1}` : ""}</span>` : c.wait ? `<span class="chip">${esc(c.wait.short || L("Chờ hàng", "Waiting"))} ${h_(c.wait.hours)}</span>` : "";
  return esc(c[k]);
}
function callTable(rows, page) {
  const all = wideTable(), here = page === "vessels", cols = columns().filter(c => !c[4] || (c[4] === "x" && all) || (c[4] === "q" && all && (!here || widest())) || (c[4] === "v" && here && widest())), total = add(cols.map(c => c[2])), now = sortNow();
  const th = c => here ? `<th class="${c[3] ? "l" : ""}" aria-sort="${now.key === c[0] ? (now.down ? "descending" : "ascending") : "none"}"><button data-sort="${c[0]}">${c[1]}<i aria-hidden="true">${now.key === c[0] ? (now.down ? "▼" : "▲") : ""}</i></button></th>` : `<th class="${c[3] ? "l" : ""}">${c[1]}</th>`;
  return `<table class="${here ? "sorts" : ""}"><colgroup>${cols.map(c => `<col style="width:${c[2] / total * 100}%">`).join("")}</colgroup><thead><tr>${cols.map(th).join("")}</tr></thead>
   <tbody>${rows.map(r => `<tr tabindex="0" data-open="${esc(r.id)}">${cols.map(c => `<td class="${c[3] ? "l" : ""} ${c[0] === "name" ? "nm" : ""}"${["name", "voyage", "op", "berth"].includes(c[0]) ? ` title="${esc(r[c[0]])}"` : ""}>${cell(r, c[0])}</td>`).join("")}</tr>`).join("")}</tbody></table>
   <div class="cards">${rows.map(r => `<button class="card" data-open="${esc(r.id)}"><b>${esc(r.name)}</b><span class="r">${cell(r, "nmph")}</span>
     <small>${esc(r.voyage)} · ${esc(r.berth)} · ATB ${dt(r.atb)}</small><small class="r">${cell(r, "teu")} TEU</small>${r.flags.length || r.wait ? `<span>${cell(r, "flag")}</span>` : ""}</button>`).join("")}</div>`;
}
const pager = pages => `<span>${L("Trang", "Page")} ${S.pg + 1}/${nf(pages)}</span><span class="pg"><button class="btn" data-pg="-1" ${S.pg ? "" : "disabled"}>${L("Trước", "Previous")}</button> <button class="btn" data-pg="1" ${S.pg < pages - 1 ? "" : "disabled"}>${L("Sau", "Next")}</button></span>`;
function paged(rows, per) { const pages = Math.max(1, Math.ceil(rows.length / per)); S.pg = Math.max(0, Math.min(S.pg, pages - 1)); return [rows.slice(S.pg * per, S.pg * per + per), pages]; }
function listPanel(calls, page) {
  const rows = shown(calls), here = page === "vessels", per = here ? 20 : 12, [view, pages] = here ? paged(rows, per) : [rows.slice(0, per), 1], now = sortNow();
  const order = here ? `<label class="order">${L("Xếp theo", "Sort by")} <select data-order aria-label="${L("Xếp theo", "Sort by")}">${columns().flatMap(([k, t]) => ["asc", "desc"].map(d => `<option value="${k}.${d}" ${now.key === k && now.down === (d === "desc") ? "selected" : ""}>${t} ${d === "asc" ? L("tăng dần", "ascending") : L("giảm dần", "descending")}</option>`)).join("")}</select></label>` : "";
  return `<section class="panel"><div class="phead"><h2>${here ? L("Mỗi dòng một chuyến tàu", "One row per call") : L("Tàu cập cầu gần đây", "Latest arrivals")}</h2><span class="cnt">${calls_(rows.length)}</span>
     <button class="link level" data-act="kpi">KPI ${kpiShown()} ${MOVES()} · ${L("Đổi", "Change")}</button>
     ${here ? `<input class="find" type="search" placeholder="${L("Tìm tàu, chuyến", "Find vessel, voyage")}" value="${esc(S.find)}" aria-label="${L("Tìm tàu, chuyến", "Find vessel, voyage")}">` : ""}</div>${order}
   ${S.low ? `<div class="band"><b>${L(`${nf(rows.length)} chuyến dưới KPI ${kpiShown()}`, `${nf(rows.length)} calls below KPI ${kpiShown()}`)}</b> ${L(`trong ${nf(calls.length)} chuyến đang xem`, `of ${nf(calls.length)} in view`)}<button class="link" data-act="low">${L("Hiện lại tất cả", "Show all")}</button></div>` : ""}
   ${rows.length ? callTable(view, page) : `<div class="more">${L("Không có chuyến nào khớp.", "Nothing matches.")} <button class="link" data-act="clear">${L("Xóa lọc", "Clear")}</button></div>`}
   <div class="more">${here ? pager(pages) : rows.length > per ? `${L(`Đang hiện ${per} chuyến mới nhất.`, `Showing the latest ${per}.`)} <button class="link" data-go="vessels">${L(`Xem cả ${nf(rows.length)} chuyến`, `See all ${nf(rows.length)}`)}</button>` : ""}</div></section>`;
}

/* ---------- Side panels ---------- */
const sidePanel = (label, head, body, cls = "") => `<div class="veil" data-act="close"></div><aside class="drawer" role="dialog" aria-modal="true" aria-label="${label}"><header>${head}<button class="btn" data-act="close">${L("Quay lại", "Back")}</button></header><div class="body ${cls}">${body}</div></aside>`;
function todoPanel(every) {  // everything still open, or only what came with the latest import
  const late = S.todo === "new", total = every.length + NET.data.held.length, { held, items } = late ? recent() : { held: NET.data.held, items: every }, title = late ? L("Cần kiểm tra trong lần nhập này", "To check in this import") : L("Tất cả cần kiểm tra", "All to check"), at = NET.data.last?.at;
  return sidePanel(title, `<div><h2>${title}</h2>${late && at ? `<span class="stamp">${L("Nhập lúc", "Imported")} ${hm(at)} ${L("ngày ", "")}${date(at)}</span>` : ""}</div>`, `${held.length ? `<h3>${L("Chưa tính vào số liệu", "Not counted yet")}</h3>${held.map(x => `<div class="item"><b>${esc(x.ship || x.file)}</b><span class="why">${x.noAtb ? L("Thiếu ATB", "ATB missing") : esc(x.reason)}</span><small>${x.noAtb ? L("Kiểm tra giờ cập cầu trong Excel.", "Check the berthing time in Excel.") : esc(x.next)}</small><small>${L("Tệp", "File")}: ${esc(x.file)}</small></div>`).join("")}` : ""}
   ${items.length ? `<h3>${late ? L("Đã tính vào số liệu, có điểm cần xem", "Counted, with something to look at") : L("Đã tính vào số liệu, có điểm cần xem · mọi thời gian", "Counted, with something to look at · all time")}</h3>${items.map(({ c, flags }) => `<button class="item" data-open="${esc(c.id)}"><b>${esc(c.name)} · ${esc(c.voyage)}</b>${flags.map(f => `<span class="why">${esc(f.text)}</span><small>${esc(f.detail)}</small>`).join("")}</button>`).join("")}` : ""}
   ${!items.length && !held.length ? `<div class="item"><small>${L("Không có chuyến cần kiểm tra.", "Nothing to check.")}</small></div>` : ""}${late && total > held.length + items.length ? `<div class="item"><button class="link" data-act="todo">${L(`Xem tất cả cần kiểm tra (${nf(total)})`, `See all to check (${nf(total)})`)}</button></div>` : ""}`, "todo");
}
function kpiForm() {
  const own = ownKpi() != null, base = new Intl.NumberFormat(loc()).format(NET.data.kpi);
  return `<form class="kpiSet" data-form="kpi"><label for="kpiBox">${L("Đạt khi từ", "Met from")}</label> <input id="kpiBox" type="text" inputmode="decimal" autocomplete="off" value="${esc(S.kpiText ?? kpiShown())}" aria-describedby="kpiNote" ${S.kpiBad ? 'aria-invalid="true"' : ""}> ${MOVES()}
    <p id="kpiNote" class="${S.kpiBad ? "why" : ""}">${S.kpiBad ? L(`Nhập số từ ${KPI_MIN} đến ${KPI_MAX}. Mức cũ vẫn giữ.`, `Enter a number from ${KPI_MIN} to ${KPI_MAX}. The old level is kept.`) : L(`Đang dùng ${kpiShown()}. Chỉ đổi trên máy này, không đổi báo cáo Excel.`, `Now ${kpiShown()}. Changes this computer only, not the Excel reports.`)}</p>
    <div class="acts"><button class="btn main" type="submit">${L("Lưu mức này", "Save")}</button>${own ? `<button class="btn" type="button" data-act="kpibase">${L("Về mức chung", "Use the shared level")} ${base}</button>` : ""}</div></form>`;
}
const kpiPanel = () => sidePanel("KPI", `<h2>${L("Mức KPI năng suất tàu", "Vessel productivity KPI")}</h2>`, kpiForm());
function cargoPart(c) {  // shift holds both directions of re-handling
  const title = `<h3>${L("Hàng hóa", "Cargo")}${c.conts == null ? "" : ` · ${nf(c.conts)} cont`}</h3>`; if (!c.cargo) return title + `<p class="na">${L("Báo cáo này không có bảng hàng hóa.", "This report has no cargo table.")}</p>`;
  const name = { dis: L("Dỡ", "Discharge"), load: L("Xếp", "Load"), shift: L("Đảo chuyển", "Shifting") }, num = v => v == null ? missing() : nf(v), row = (label, a, b) => `<td class="l">${label}</td><td>${num(a)}</td><td>${num(b)}</td><td>${num(a == null || b == null ? null : a + b)}</td>`, all = side => { const v = WORK.map(k => part(c, k, side)); return v.includes(null) ? null : add(v); };
  return `${title}<table class="qcStops cargo"><thead><tr><th class="l"></th><th>${L("Có hàng", "Laden")}</th><th>${L("Rỗng", "Empty")}</th><th>${L("Tổng", "Total")}</th></tr></thead><tbody>${WORK.map(k => `<tr>${row(name[k], part(c, k, "full"), part(c, k, "empty"))}</tr>`).join("")}</tbody><tfoot><tr>${row(L("Cộng", "Sum"), all("full"), all("empty"))}</tr></tfoot></table>
    ${cargoFits(c) ? "" : !cargoWhole(c) ? `<p class="note">${L("Bảng hàng hóa của báo cáo còn thiếu số. Chưa đưa phần chi tiết của chuyến này vào tổng hàng hóa.", "The cargo table of this report is incomplete. The details of this call are left out of cargo totals.")}</p>` : `<p class="note">${L(`Các dòng này cộng ${nf(cargoSum(c))} container, tổng trên báo cáo ${c.conts == null ? "chưa có" : nf(c.conts)}. Chưa đưa phần chi tiết của chuyến này vào tổng hàng hóa.`, `These rows add up to ${nf(cargoSum(c))} containers, the report total is ${c.conts == null ? "missing" : nf(c.conts)}. The details of this call are left out of cargo totals.`)}</p>`}`;
}
const clock = v => { const d = asDate(v); return d ? `${hm(d)} ${day(d)}` : L("chưa ghi", "not recorded"); };
function shipStopsOf(c) {
  const title = n => `<h3>${L("Tàu ngưng", "Ship stops")}${n == null ? "" : ` · ${L(`${n} lần`, n)}`}</h3>`;
  if (!c.breaks) return title() + `<p class="na">${L("Chưa đọc được bảng Break Time.", "The Break Time table was not read.")}</p>`;
  const all = sumOf(c.breaks, x => x.hours);
  return title(c.breaks.length) + (c.breaks.length ? `<table class="qcStops shipStops"><thead><tr><th class="l">${L("Từ – đến", "From – to")}</th><th class="l">${L("Lý do", "Reason")}</th><th>${L("Giờ", "Hours")}</th></tr></thead><tbody>${c.breaks.map(x => `<tr><td class="l">${clock(x.from)}<br>${clock(x.to)}</td><td class="l">${x.kind ? `${esc(x.kind)}<br>` : ""}<small${x.group ? "" : ' class="wait"'}>${whose(x.group)}${x.basis === "crane" ? L(", theo bảng cẩu", ", from the crane table") : ""}</small>${x.outside > .01 ? `<br><small>${h_(x.outside)} ${L("ngoài giờ làm hàng, không trừ vào Net", "outside working time, not taken off Net")}</small>` : ""}</td><td>${x.hours == null ? missing() : n1(x.hours)}</td></tr>`).join("")}</tbody></table>${c.stop != null && Math.abs(all - c.stop) >= .06 ? `<p class="note">${L(`Các lần ngưng cộng lại ${n1(all)} giờ, tổng trên báo cáo ${n1(c.stop)} giờ. Giờ Net đang trừ theo tổng trên báo cáo.`, `The stops add up to ${n1(all)} h, the report total is ${n1(c.stop)} h. Net uses the report total.`)}</p>` : ""}` : `<p class="na">${L("Bảng Break Time không ghi lần ngưng nào.", "The Break Time table lists no stop.")}</p>`);
}
const qcCard = (x, more = "", tag = "div", attr = "") => `<${tag} class="qcRow" ${attr}><span><b>${esc(x.crane)}</b><small>${nf(x.moves)} moves</small>${more}</span><span>Gross<br>${L("Khai thác", "Operating")}<br>${L("Vận hành", "Driving")}</span><span>${["gross", "net", "driving"].map(k => `${hours(x[k])} ${L("giờ", "h")}`).join("<br>")}</span><span>${speed(x, "gross")}<br><b>${speed(x, "net")}</b><br><b>${speed(x, "driving")}</b></span></${tag}>`;
function callPanel() {
  const c = NET.data.calls.find(x => x.id === S.open), label = L("Chi tiết chuyến", "Call details");
  if (!c) return sidePanel(label, `<h2>${label}</h2>`, `<p class="na">${L("Chuyến này không còn trong số liệu đang có. Có thể báo cáo đã được sửa hoặc thay.", "This call is no longer in the data. The report may have been corrected or replaced.")}</p>`);
  const row = (k, v) => `<dt>${k}</dt><dd>${v}</dd>`, h2 = v => v == null ? null : `${new Intl.NumberFormat(loc(), { maximumFractionDigits: 2 }).format(v)} ${L("giờ", "h")}`, lost = unmatched(c);
  return sidePanel(label, `<div><h2>${esc(c.name)}</h2><span class="stamp">${L("Chuyến", "Voyage")} ${esc(c.voyage)} · ${esc(c.op)} · ${esc(c.berth)}</span></div>`, `${c.flags.map(f => `<div class="note">${esc(f.text)}. ${esc(f.detail)}</div>`).join("")}
    <dl>${row("ATB", full(c.atb))}${row("ATD", full(c.atd) || missing())}${row(L("Giờ nằm cầu", "Time at berth"), h2(c.stay) || missing())}${c.wait ? row(c.wait.short && c.wait.short !== "Chờ hàng" ? L("Trong đó", "Including") : L("Trong đó chờ", "Including waiting"), `${h_(c.wait.hours)} · ${esc(c.wait.why)}`) : ""}${row(L("Giờ Gross", "Gross hours"), h2(c.gross) || missing())}${row(L("Tàu ngưng làm hàng", "Ship stopped"), h2(c.stop) || missing(L("Cần đối chiếu", "To be checked")))}${row(L("Giờ làm hàng (Net)", "Net hours"), h2(c.net) || missing(L("Chưa tính", "Not computed")))}
      ${row(L("Sản lượng", "Quantity"), `${c.conts == null ? missing() : nf(c.conts)} container · ${c.teu == null ? missing() : nf(c.teu)} TEU`)}${row(L("Năng suất tàu", "Vessel productivity"), perf(c))}</dl>
    ${c.source ? `<p class="qcSource">Excel · ${esc(c.source)}</p>` : ""}${shipStopsOf(c)}
    <h3>${pageName("cranes")}</h3>${c.qc.length && lost.length ? `<p class="note">${L("Có giờ ngưng chưa ghép được với cẩu. Chưa tính chuyến này vào QC chung.", "Some stop hours match no crane. This call is left out of the QC totals.")}</p>` : ""}
    ${c.qc.length ? `<div class="qcLabels">${L("Tốc độ (moves/giờ)", "Speed (moves/h)")}</div>${c.qc.map(x => { const s = qcStats(c, x); return s ? qcCard(s) : `<p class="na">${esc(x.crane)} · ${esc(x.review || L("Cần đối chiếu", "To be checked"))}</p>`; }).join("")}` : `<p class="na">${esc(c.flags.find(f => f.kind === "missing_qc")?.text || L("Chưa có số liệu QC", "No QC figures yet"))}</p>`}
    <h3>${L("Từng cẩu ngưng", "Stops per crane")}${c.qc.length || c.delays.length ? ` · ${L(`${c.delays.length} lần`, c.delays.length)}` : ""}</h3>${c.delays.length ? `<table class="qcStops"><thead><tr><th class="l">${L("Cẩu", "Crane")}</th><th class="l">${L("Nguyên nhân", "Reason")}</th><th>${L("Giờ", "Hours")}</th></tr></thead><tbody>${c.delays.map(x => `<tr><td class="l">${esc(x.crane)}</td><td class="l">${esc(x.kind)}<br><small>${stopGroup(x.group)}</small></td><td>${x.hours == null ? missing() : n1(x.hours)}</td></tr>`).join("")}</tbody></table>` : `<p class="na">${c.qc.length ? L("Bảng Delay times không ghi lần ngưng nào.", "The Delay times table lists no stop.") : L("Chưa có số liệu từng cẩu, nên chưa biết cẩu ngưng bao lâu.", "No crane figures, so crane stops are not known.")}</p>`}${cargoPart(c)}`);
}

/* ---------- QC productivity ---------- */
const cranePick = () => `<div class="cranes" role="group" aria-label="${L("Chọn cẩu", "Choose a crane")}">${["", ...QC7].map(k => `<button data-crane="${k}" aria-pressed="${S.crane === k}">${k || (S.page === "delays" ? L("Tất cả", "All") : L("Cả 7 cẩu", "All 7"))}</button>`).join("")}</div>`;
const leftOut = x => x.held ? L(`${nf(x.held)} chuyến, chưa đủ số liệu để tính`, `${nf(x.held)} calls, figures incomplete`) : L("Không có chuyến", "No calls"), plusHeld = x => x.held ? `<small class="wait">+${nf(x.held)} ${L("chưa tính", "left out")}</small>` : "";
const GROUP_HEAD = () => [L("Do cảng<br>(Stop 1)", "Port<br>(Stop 1)"), L("Do hãng tàu<br>(Stop 2)", "Line<br>(Stop 2)"), L("Bất khả kháng<br>(Stop 3)", "Force majeure<br>(Stop 3)")];
function qcCompare(rows, total, used) {  // always seven rows. A crane without work says so, it does not show 0
  const all = wideTable(), op = L("Khai thác", "Operating"), dr = L("Vận hành", "Driving");
  const cells = x => `<td>${nf(x.moves)}</td><td class="g">${hours(x.gross)}</td>${(all ? ["port", "line", "force", "net", "driving"].map(k => hours(x[k])) : [hours(stopped(x))]).map(v => `<td>${v}</td>`).join("")}<td class="g">${speed(x, "gross")}</td><td class="r1"><b>${speed(x, "net")}</b></td><td class="r2"><b>${speed(x, "driving")}</b></td>`;
  return `<section class="panel cols1 qcPanel"><header class="phead"><h2>${L("So sánh các cẩu", "Crane comparison")}</h2><span class="cnt">${L("Bấm một cẩu để xem riêng", "Select a crane to see it alone")}</span></header>
    <table><thead><tr><th class="l" rowspan="2">${L("Cẩu", "Crane")}</th><th rowspan="2">${L("Chuyến", "Calls")}</th><th rowspan="2">Moves</th><th class="g" colspan="${all ? 6 : 2}">${L("Thời gian (giờ)", "Time (h)")}</th><th class="g" colspan="3">${L("Tốc độ (moves/giờ)", "Speed (moves/h)")}</th></tr>
    <tr><th class="g">Gross</th>${all ? [...GROUP_HEAD(), op, dr].map(t => `<th>${t}</th>`).join("") : `<th>${L("Ngưng", "Stopped")}</th>`}<th class="g">Gross</th><th class="r1">${op}</th><th class="r2">${dr}</th></tr></thead>
    <tbody>${rows.map(x => `<tr tabindex="0" data-crane="${x.crane}"><td class="l nm">${x.crane}</td>${x.calls ? `<td>${nf(x.calls)}${plusHeld(x)}</td>${cells(x)}` : `<td class="l na" colspan="${all ? 11 : 7}">${leftOut(x)}</td>`}</tr>`).join("")}</tbody>
    <tfoot><tr><td class="l nm">${L("Cả 7 cẩu", "All 7")}</td><td>${nf(used)}</td>${cells(total)}</tr></tfoot></table>
    <div class="cards">${rows.map(x => x.calls ? qcCard(x, `<small>${calls_(x.calls)}</small>${plusHeld(x)}<small>${L("Ngưng", "Stopped")} ${hours(stopped(x))} ${L("giờ", "h")}</small>`, "button", `data-crane="${x.crane}"`) : `<button class="qcRow none" data-crane="${x.crane}"><b>${x.crane}</b><span class="na">${leftOut(x)}</span></button>`).join("")}</div>
    <p class="qcFoot">${L(`Tốc độ = tổng moves chia tổng giờ của cẩu trên các chuyến đủ số liệu. Một chuyến có nhiều cẩu, nên cộng cột Chuyến sẽ lớn hơn ${nf(used)}.`, `Speed = total moves divided by total crane hours over complete calls. One call uses several cranes, so the Calls column adds up to more than ${nf(used)}.`)}</p></section>`;
}
function chartPanel(calls, lines) {
  chart = timeline(calls, lines); const { by, list } = chart, some = list.filter(b => b.calls.size), unit = byName(by).toLowerCase(), short = by === "day" || by === "week";
  return `<section class="panel cols1 trend"><header class="phead"><h2>${L(`Tốc độ ${S.crane || "cả 7 cẩu"} theo ${unit}`, `${S.crane || "All 7 cranes"}, speed by ${unit}`)}</h2><span class="seg" role="group" aria-label="${L("Gộp theo", "Group by")}">${BY.map(k => `<button data-by="${k}" aria-pressed="${k === by}">${byName(k)}</button>`).join("")}</span></header>
    ${some.length ? `<div class="legend">${lineNames().map(([, v, c]) => `<span><i class="${c}"></i>${v}</span>`).join("")}<em>${MOVES()}</em></div><div class="plot" tabindex="0" role="group" aria-label="${L(`Biểu đồ tốc độ. Dùng phím mũi tên trái, phải để xem từng ${unit}`, `Speed chart. Use the left and right arrow keys to read each ${unit}`)}"></div>
    ${list.length > some.length ? `<p class="qcFoot">${short ? L(`Đường nối thẳng qua các ${unit} không có chuyến đủ số liệu.`, `Lines run straight across a ${unit} without complete calls.`) : L(`Chỗ đứt là ${unit} không có chuyến đủ số liệu.`, `A gap is a ${unit} without complete calls.`)}</p>` : ""}
    <details data-see="numbers" ${S.see.numbers ? "open" : ""}><summary>${L("Xem bảng số", "See the numbers")}</summary><div class="nums"><table><thead><tr><th class="l">${byName(by)}</th><th>${L("Chuyến", "Calls")}</th><th>Moves</th><th>${L("Giờ Gross", "Gross hours")}</th>${lineNames().map(x => `<th>${x[1]}</th>`).join("")}</tr></thead><tbody>${[...list].reverse().filter(b => b.calls.size || b.held.size || !short).map(b => `<tr><td class="l">${slotName(b.d, by)}</td>${b.calls.size ? `<td>${nf(b.calls.size)}</td><td>${nf(b.moves)}</td><td>${hours(b.gross)}</td>${lineNames().map(([k]) => `<td>${speed(b, k)}</td>`).join("")}` : `<td class="l na" colspan="6">${leftOut({ held: b.held.size })}</td>`}</tr>`).join("")}</tbody></table></div></details>` : `<p class="qcFoot">${L("Chưa có chuyến nào đủ số liệu để vẽ.", "No call has complete figures to draw.")}</p>`}</section>`;
}
function linesPanel(lines) {  // one row = one crane on one call
  const all = wideTable(), one = !!S.crane, held = lines.filter(x => !x.stat).length, [view, pages] = paged(lines, 12), op = L("Khai thác", "Operating"), dr = L("Vận hành", "Driving");
  const head = `<th class="l">${L("Tàu", "Vessel")}</th><th class="l">${L("Chuyến", "Voyage")}</th>${one ? "" : `<th class="l">${L("Cẩu", "Crane")}</th>`}<th>ATB</th><th>Moves</th><th class="g">${L("Giờ Gross", "Gross hours")}</th>${(all ? [L("Do cảng", "Port"), L("Do hãng tàu", "Line"), L("Bất khả kháng", "Force majeure")] : [L("Ngưng", "Stopped")]).map(t => `<th>${t}</th>`).join("")}<th class="g">Gross</th><th class="r1">${op}</th><th class="r2">${dr}</th>`;
  const row = ({ c, crane, moves, stat: s, why }) => `<tr tabindex="0" data-open="${esc(c.id)}"><td class="l nm">${esc(c.name)}</td><td class="l">${esc(c.voyage)}</td>${one ? "" : `<td class="l">${esc(crane)}</td>`}<td>${dt(c.atb)}</td><td>${moves == null ? "" : nf(moves)}</td>${s ? `<td class="g">${hours(s.gross)}</td>${(all ? [s.port, s.line, s.force] : [stopped(s)]).map(v => `<td>${hours(v)}</td>`).join("")}<td class="g">${speed(s, "gross")}</td><td class="r1"><b>${speed(s, "net")}</b></td><td class="r2"><b>${speed(s, "driving")}</b></td>` : `<td class="l g why" colspan="${all ? 7 : 5}"><b>${L("Chưa tính", "Left out")}</b> · ${esc(why)}</td>`}</tr>`;
  const card = ({ c, crane, moves, stat: s, why }) => `<button class="card" data-open="${esc(c.id)}"><b>${esc(c.name)}</b><span class="r">${s ? `<b>${speed(s, "driving")}</b> <small>${dr.toLowerCase()}</small>` : missing(L("Chưa tính", "Left out"))}</span><small>${one ? "" : esc(crane) + " · "}${esc(c.voyage)} · ATB ${dt(c.atb)}</small><small class="r">${s ? `${op} ${speed(s, "net")}` : ""}</small>${s ? `<small>${nf(moves)} moves · Gross ${hours(s.gross)} ${L("giờ · ngưng", "h · stopped")} ${hours(stopped(s))} ${L("giờ", "h")}</small>` : `<small class="full">${esc(why)}</small>`}</button>`;
  return `<section class="panel cols1 qcPanel lines"><header class="phead"><h2>${one ? L(`Từng chuyến của ${S.crane}`, `Calls of ${S.crane}`) : L("Từng chuyến, từng cẩu", "Each call, each crane")}</h2><span class="cnt">${one ? calls_(lines.length) : `${nf(lines.length)} ${L("dòng", "rows")}`}${held ? ` · ${nf(held)} ${L("chưa tính", "left out")}` : ""}</span></header>
    <table><thead><tr>${head}</tr></thead><tbody>${view.map(row).join("")}</tbody></table><div class="cards">${view.map(card).join("")}</div><div class="more">${pager(pages)}</div></section>`;
}
const sums3 = h => `<div class="qcStopsSummary">${GROUPS.map(n => `<div><span>${stopGroup(n)}</span><b>${h_(h[n - 1])}</b></div>`).join("")}</div>`;
function qcPage(calls) {
  if (!calls.length) return cranePick() + halt(L("Chưa có số liệu QC", "No QC figures"), L("Chọn lại thời gian hoặc bộ lọc.", "Choose another period or filter."));
  const { rows, byQC, total, absent, holds, used, lines } = qcTotals(calls), one = S.crane && byQC.get(S.crane), now = one || total, waiting = one ? holds.filter(c => c.qc.some(x => x.crane === S.crane)) : holds, mine = one ? lines.filter(x => x.crane === S.crane) : lines;
  const gs = absent.filter(c => c.qcIssue === "gs").length, empty = absent.filter(c => c.qcIssue === "empty").length, unread = absent.length - gs - empty;
  const note = [empty && L(`${nf(empty)} chuyến không có bảng QC`, `${nf(empty)} calls without a QC table`), gs && L(`${nf(gs)} chuyến dùng GS`, `${nf(gs)} calls with ship gear`), unread && L(`${nf(unread)} chuyến chưa đọc được QC`, `${nf(unread)} calls with unread QC`), waiting.length && L(`${nf(waiting.length)} chuyến ${one ? `của ${S.crane} ` : ""}cần đối chiếu`, `${nf(waiting.length)} calls ${one ? `of ${S.crane} ` : ""}to check`)].filter(Boolean).join(" · ");
  const links = () => [...waiting, ...absent].map(c => `<button class="link" data-open="${esc(c.id)}"><b>${esc(c.name)} · ${esc(c.voyage)} · ${dt(c.atb)}</b><small>${esc(heldWhy(c))}</small></button>`).join("");
  const stat = (k, label, text) => `<section class="panel qcStat"><h2>${label}</h2><strong>${now[k] > 0 ? `${speed(now, k)} <small>${MOVES()}</small>` : L("Chưa có", "None")}</strong><p>${now[k] > 0 ? `<b>${hours(now[k])} ${L("giờ", "h")}</b><span> · </span>` : ""}${text}</p>${one ? `<p class="avg">${L("Cả 7 cẩu", "All 7")}: ${speed(total, k)}</p>` : ""}</section>`;
  return `${cranePick()}<div class="qcInfo"><span><b>${one ? S.crane : L("QC chung", "All QC")} · ${calls_(one ? one.calls : used)}</b>${one ? ` · ${nf(one.ships.size)} ${L("tàu", "vessels")}` : ""} · ${nf(now.moves)} moves</span></div>
    ${note ? `<details class="note qcCheck" data-see="held" ${S.see.held ? "open" : ""}><summary>${L("Chưa tính", "Left out:")} ${note} · ${L("Xem chi tiết", "See details")}</summary>${links()}</details>` : ""}
    <div class="qcPair">${stat("gross", "Gross", L("Gồm cả giờ ngưng làm hàng", "Stops included"))}${stat("net", L("Năng suất khai thác", "Operating productivity"), L("Trừ giờ do hãng tàu và bất khả kháng", "Line and force majeure stops taken off"))}${stat("driving", L("Năng suất vận hành", "Driving productivity"), L("Trừ tất cả giờ ngưng", "All stops taken off"))}</div>
    ${one ? "" : qcCompare(rows, total, used)}
    ${mine.length ? (one && one.calls ? `<section class="panel cols1 qcPanel"><header class="phead"><h2>${L(`Giờ ngưng của ${S.crane}`, `Stop hours of ${S.crane}`)}</h2><button class="link" data-go="delays">${L("Xem nguyên nhân", "See reasons")}</button></header>${sums3([one.port, one.line, one.force].map(v => v / 3600))}</section>` : "") + chartPanel(calls, mine) + linesPanel(mine)
      : one ? `<section class="panel cols1"><p class="qcFoot">${L(`${S.crane} không có chuyến nào trong phạm vi đang xem.`, `${S.crane} has no call in view.`)}</p></section>` : ""}`;
}

/* ---------- Stoppages ---------- */
const reasonRow = (kind, small, n, h, miss) => `<div class="stopRow"><div><b>${esc(kind)}</b><small>${small}${miss && miss < n ? ` · ${missNote(miss)}` : ""}</small></div><span>${L(`${nf(n)} lần`, `${nf(n)} times`)}</span><b>${hourText(h, n, miss, ` ${L("giờ", "h")}`)}</b></div>`;
function shipStopsPanel(calls) {
  const known = calls.filter(c => c.breaks), t = tally(known.flatMap(c => c.breaks)), kinds = new Map(), blank = []; if (!known.length) return "";
  for (const c of known) for (const x of c.breaks) {
    const g = GROUPS.includes(x.group) ? x.group : 0;
    if (!g) { blank.push([c, x]); continue; }
    const kind = (x.kind || "").replace(/ \([a-z]\)$/, "") || L("Tàu không ghi lý do, xếp theo bảng cẩu", "No reason on the ship side, placed by the crane table"), guess = x.basis === "crane" && x.kind ? L(", theo bảng cẩu", ", from the crane table") : "", key = [g, kind, guess].join("/"), r = kinds.get(key) || { g, kind, guess, n: 0, hours: 0, miss: 0 };
    r.n++; r.hours += x.hours || 0; r.miss += asNumber(x.hours) == null; kinds.set(key, r);
  }
  const unread = calls.length - known.length;
  return `<section class="panel stopPanel shipPanel"><header class="phead"><h2>${L("Cả tàu ngưng", "Whole ship stopped")}</h2><span class="cnt">${L(`${nf(t.times)} lần`, `${nf(t.times)} times`)}</span></header><div class="qcStopsSummary four">${(blank.length ? [1, 2, 3, 0] : GROUPS).map(g => `<div><span>${whose(g)}</span><b>${hourText(t.h[g], t.n[g], t.miss[g], ` ${L("giờ", "h")}`)}</b></div>`).join("")}</div>
  <p>${L("Lúc cả tàu không làm hàng, theo bảng Break Time. Giờ Net của tàu trừ tất cả.", "Times when the whole ship was idle, from the Break Time table. Net takes all of them off.")}${unread ? ` ${L(`${nf(unread)} chuyến chưa đọc được bảng này.`, `${nf(unread)} calls have no readable table.`)}` : ""}${t.lost ? ` ${missNote(t.lost)}.` : ""}</p>
  ${[...kinds.values()].sort((a, b) => a.g - b.g || b.hours - a.hours).map(r => reasonRow(r.kind, whose(r.g) + r.guess, r.n, r.hours, r.miss)).join("")}
  ${blank.length ? `<details class="blank" data-see="blank" ${S.see.blank ? "open" : ""}><summary>${L(`${nf(blank.length)} lần chưa ghi lý do · Xem chuyến`, `${nf(blank.length)} without a reason · See calls`)}</summary>${blank.map(([c, x]) => `<button class="item" data-open="${esc(c.id)}"><b>${esc(c.name)} · ${esc(c.voyage)}</b><small>${clock(x.from)} ${L("đến", "to")} ${clock(x.to)}${x.hours == null ? "" : ` · ${h_(x.hours)}`}${x.kind ? ` · ${esc(x.kind)}` : ""}</small></button>`).join("")}</details>` : ""}</section>`;
}
function rankPanel(calls) {
  const rows = stopRank(calls); if (!rows.length) return "";
  const [view, pages] = paged(rows, 10), order = rows.some(r => r.t.n[0]) ? [1, 2, 3, 0] : GROUPS, off = r => !r.unread && r.total != null && Math.abs(r.total - r.t.all) >= .06, col = ({ t, unread }, g) => unread ? missing() : hourText(t.h[g], t.n[g], t.miss[g]);
  const heads = order.map(g => g ? GROUP_HEAD()[g - 1] : L("Chưa ghi<br>lý do", "No<br>reason")), total = r => r.total == null ? missing(L("Chưa tính", "Not computed")) : `<b>${n1(r.total)}</b>${off(r) ? `<small class="wait">${L("các lần cộng", "stops add up to")} ${n1(r.t.all)}</small>` : ""}${r.t.lost && r.total != null ? `<small class="wait">${missNote(r.t.lost)}</small>` : ""}`;
  return `<section class="panel qcPanel rank"><header class="phead"><h2>${S.crane ? L(`Chuyến ${S.crane} ngưng nhiều nhất`, `Calls where ${S.crane} stopped most`) : L("Tàu ngưng nhiều nhất", "Ships stopped most")}</h2><span class="cnt">${S.crane ? L(`Chỉ giờ của ${S.crane}, không phải giờ cả tàu`, `Hours of ${S.crane} only, not of the ship`) : L("Tổng giờ cả tàu, nhiều trước", "Whole-ship hours, most first")}</span></header>
    <table><thead><tr><th class="l">${L("Tàu", "Vessel")}</th><th class="l">${L("Chuyến", "Voyage")}</th><th>ATB</th>${heads.map((t, i) => `<th class="${i ? "" : "g"}">${t}</th>`).join("")}<th class="r2">${L("Tổng giờ", "Total h")}</th></tr></thead><tbody>${view.map(r => `<tr tabindex="0" data-open="${esc(r.c.id)}"><td class="l nm">${esc(r.c.name)}</td><td class="l">${esc(r.c.voyage)}</td><td>${dt(r.c.atb)}</td>${order.map((g, i) => `<td class="${i ? "" : "g"}">${col(r, g)}</td>`).join("")}<td class="r2">${total(r)}</td></tr>`).join("")}</tbody></table>
    <div class="cards">${view.map(r => `<button class="card" data-open="${esc(r.c.id)}"><b>${esc(r.c.name)}</b><span class="r">${total(r)} ${r.total == null ? "" : L("giờ", "h")}</span><small class="full2">${esc(r.c.voyage)} · ATB ${dt(r.c.atb)}</small><small class="full2">${order.filter(g => r.t.n[g]).map(g => `${whose(g)} ${col(r, g)}`).join(" · ")}</small></button>`).join("")}</div><div class="more">${pager(pages)}</div></section>`;
}
function stopsPage(calls) {
  const groups = new Map(), list = craneStops(calls), sum = tally(list.map(x => x.d)), t = qcTotals(calls), skip = new Set([...t.holds, ...t.absent]), unclear = sum.h[0]; let out = 0;
  for (const { c, d } of list) {
    const g = GROUPS.includes(d.group) ? d.group : 0, key = d.kind + "/" + g, r = groups.get(key) || { kind: d.kind, g, n: 0, hours: 0, miss: 0 }, h = d.hours || 0;
    r.n++; r.hours += h; r.miss += asNumber(d.hours) == null; groups.set(key, r); if (skip.has(c)) out += h;
  }
  const ship = S.crane ? "" : shipStopsPanel(calls), rank = rankPanel(calls), top = `${cranePick()}<div class="qcInfo"><span>${S.crane ? `<b>${S.crane}</b> · ` : ""}${L("Ngưng do ai, vì sao", "Who caused the stops, and why")}</span></div>`;
  if (!groups.size) return top + ship + (S.crane ? "" : rank) + halt(L(`${S.crane ? S.crane + " chưa" : "Chưa"} ghi nhận lần ngưng làm hàng nào`, `${S.crane ? S.crane + ": no" : "No"} crane stop recorded`), L("Chọn cẩu hoặc khoảng thời gian khác để xem thêm.", "Choose another crane or period."));
  const crane = `<section class="panel stopPanel"><header class="phead"><h2>${S.crane ? L(`${S.crane} ngưng`, `${S.crane} stopped`) : L("Từng cẩu ngưng", "Cranes stopped")}</h2><button class="link" data-go="cranes">${pageName("cranes")}</button></header><div class="qcStopsSummary">${GROUPS.map(g => `<div><span>${stopGroup(g)}</span><b>${hourText(sum.h[g], sum.n[g], sum.miss[g], ` ${L("giờ", "h")}`)}</b></div>`).join("")}</div>
  <p>${ship ? L("Cộng giờ của mọi cẩu, theo bảng Delay times. Không cộng với giờ cả tàu ngưng. ", "Hours of all cranes, from the Delay times table. Never added to whole-ship hours. ") : ""}${L("Năng suất khai thác trừ phần do hãng tàu và bất khả kháng. Năng suất vận hành trừ tất cả.", "Operating productivity takes off line and force majeure stops. Driving productivity takes off all.")}${out ? L(` Trong các số này có ${n1(out)} giờ của chuyến chưa đủ số liệu QC, trang Năng suất QC không tính phần đó.`, ` ${n1(out)} h belong to calls with incomplete QC figures, which the QC page leaves out.`) : ""}${unclear ? L(` ${n1(unclear)} giờ chưa rõ do ai.`, ` ${n1(unclear)} h have no known cause.`) : ""}${sum.lost ? ` ${missNote(sum.lost)}.` : ""}</p>
  ${[...groups.values()].sort((a, b) => (a.g || 9) - (b.g || 9) || b.hours - a.hours).map(r => reasonRow(r.kind || L("Chưa ghi lý do", "No reason given"), stopGroup(r.g), r.n, r.hours, r.miss)).join("")}</section>`;
  return top + (S.crane ? crane + rank : ship + rank + crane);
}

/* ---------- Page body ---------- */
const again = () => `<button class="btn" data-act="retry">${L("Thử lại ngay", "Try again now")}</button>`;
function morePage() {
  return `<section class="panel cols1 todo">${[...CARGO, "berthplan", "config"].map(k => `<a class="item link" href="${esc(addressOf({ page: k }))}" data-go="${k}">${headName(k)}</a>`).join("")}<div class="item langRow"><span>${L("Ngôn ngữ", "Language")}</span>${langButtons()}</div></section>`;
}
function haltPage() {  // no figures at all: say what is happening and what to do, never zeros
  if (NET.state === "load") return `<div class="sk" role="status" aria-label="${L("Đang đọc số liệu", "Reading figures")}"><i></i><i style="height:78px"></i><i style="height:300px"></i></div>`;
  if (NET.state === "locked") return halt(L("Cần mã truy cập", "Access code needed"), NET.triedToken ? L("Mã không đúng hoặc đã đổi. Số liệu đã được ẩn.", "The code is wrong or has changed. Figures are hidden.") : L("Nhập mã truy cập để xem số liệu.", "Enter the access code to see the figures."), `<form class="keyForm" data-form="key"><input class="find" type="password" autocomplete="off" placeholder="${L("Nhập mã truy cập", "Access code")}" aria-label="${L("Mã truy cập", "Access code")}"><button class="btn main" type="submit">${L("Mở số liệu", "Open")}</button></form>`);
  if (NET.state === "busy") return halt(L("Đang nhập báo cáo tàu", "Reports are being imported"), L("Ứng dụng TDR đang ghi số liệu. Trang tự mở lại sau 10 giây. Tạm chưa hiện số để tránh nhìn nhầm số chưa đủ.", "The TDR application is writing. This page tries again in 10 seconds. Nothing is shown until the figures are complete."), again());
  if (NET.state === "nocalls") return halt(L("Chưa có số liệu từng chuyến", "No call figures yet"), L("Máy chủ đang chạy bản chưa gửi số liệu từng chuyến, nên trang này chưa hiện số.", "The server in use does not send call figures yet, so nothing is shown here.") + (OLD ? ` ${L("Dashboard đang dùng vẫn xem được.", "The current Dashboard still works.")}` : ""), again() + (OLD ? `<a class="link" href="${esc(OLD)}">${L("Mở Dashboard đang dùng", "Open the current Dashboard")}</a>` : ""));
  return halt(L("Chưa đọc được số liệu", "Figures could not be read"), L("Không kết nối được máy chủ TDR. Kiểm tra ứng dụng TDR còn chạy không. Trang tự thử lại sau 10 giây.", "The TDR server does not answer. Check that the TDR application is running. This page tries again in 10 seconds."), again());
}
const staleBand = () => !stale() ? "" : `<div class="stale">${ico("warn")}<span>${NET.state === "busy" ? L("Ứng dụng TDR đang ghi số liệu.", "The TDR application is writing.") : L("Chưa đọc được số liệu mới.", "New figures could not be read.")} ${L("Đang hiện số của lần đọc được gần nhất, lúc", "Showing the last good reading, from")} ${hm(NET.data.readAt)}.</span><button class="btn" data-act="retry">${L("Thử lại", "Try again")}</button></div>`;
function pageBody(calls, items) {
  if (S.page === "more") return morePage();
  if (!NET.data) return haltPage();
  if (S.page === "config") return systemPage(items);
  if (!NET.data.calls.length && !NET.data.held.length) return staleBand() + halt(L("Chưa có báo cáo tàu nào", "No vessel report yet"), L("Mở ứng dụng TDR trên máy này và nhập báo cáo TDR của một tàu. Nhập xong, trang này tự hiện số liệu.", "Open the TDR application on this computer and import the TDR report of a vessel. The figures then appear here."));
  const top = scopeBar(calls) + staleBand();
  if (S.page === "cranes") return top + qcPage(calls);
  if (S.page === "delays") return top + stopsPage(calls);
  const more = { market: marketPage, containers: containerPage, forecast: forecastPage, berthplan: berthPage }[S.page]; if (more) return top + more(calls);
  if (S.page === "vessels") return top + `<div class="cols1">${listPanel(calls, "vessels")}</div>`;
  return top + lastBand(items) + kpiCards(calls) + `<div class="cols1">${listPanel(calls, "overview")}</div>`;
}
const sidePart = items => !NET.data ? "" : S.kpiPanel ? kpiPanel() : S.open ? callPanel() : S.todo ? todoPanel(items) : "";
