/* Hàng hóa: Market, Container, Forecast. Quantities come from the Discharge/Load tables of each report.
   A call whose table does not add up to its report total is named and left out, never guessed. */
const jobs = () => [["dis", L("Dỡ", "Discharge"), "c1"], ["load", L("Xếp", "Load"), "c2"], ["shift", L("Đảo chuyển", "Shifting"), "c0"]];
const pct = (a, b) => b ? Math.round(a / b * 100) : 0, badDate = c => c.flags.some(f => f.kind === "date");
function cargoOf(calls) {
  const t = { calls: 0, conts: 0, teu: 0, noTeu: 0, dis: 0, load: 0, shift: 0, full: 0, empty: 0, s: [0, 0, 0], left: [] };
  for (const c of calls) {
    if (!cargoFits(c)) { t.left.push(c); continue; }
    t.calls++; t.conts += c.conts; if (c.teu == null) t.noTeu++; else t.teu += c.teu;
    for (const k of WORK) { t[k] += worked(c, k); t.full += part(c, k, "full"); t.empty += part(c, k, "empty"); for (const i of [0, 1, 2]) t.s[i] += c.cargo[k].full[i] + c.cargo[k].empty[i]; }
  }
  return t;
}
const byLine = calls => [...new Set(calls.map(c => c.op))].map(op => ({ op, ...cargoOf(calls.filter(c => c.op === op)) })).filter(x => x.calls).sort((a, b) => b.conts - a.conts);
const lineName = op => op ? esc(op) : L("Chưa ghi hãng", "Line not given"), all_ = () => L("Tất cả", "All");

/* ---------- Shared pieces ---------- */
const figure = (name, big, unit, small, warn, cls = "") => `<div class="kpi ${cls}"><span>${name}</span><strong>${big}${unit ? ` <i>${unit}</i>` : ""}</strong><small${warn ? ' class="w"' : ""}>${small}</small></div>`;
const squares = (list, unit) => `<div class="legend">${list.map(([, v, c]) => `<span><i class="sq ${c}"></i>${v}</span>`).join("")}<em>${unit}</em></div>`;
const choose = (key, list, now, label) => `<span class="seg np" role="group" aria-label="${label}">${list.map(([k, v]) => `<button data-${key}="${k}" aria-pressed="${k === now}">${v}</button>`).join("")}</span>`;
const groupName = by => by === "year" ? L("Năm", "Year") : byName(by), groups = list => list.map(k => [k, groupName(k)]);
const nothing = (what, calls) => halt(L(`Chưa có ${what[0]}`, `No ${what[1]}`), calls.length || !anyFilter() ? L("Các chuyến đang có chưa đủ số liệu. Xem chuyến nào cần kiểm tra và lý do.", "The calls at hand are incomplete. See which ones to check and why.") : L("Không có chuyến nào khớp. Chọn lại thời gian hoặc bộ lọc.", "Nothing matches. Choose another period or filter."), `<span class="acts">${calls.length || !anyFilter() ? `<button class="btn" data-act="todo">${L("Xem chuyến cần kiểm tra", "See calls to check")}</button>` : ""}${anyFilter() ? `<button class="btn" data-act="clear">${L("Xóa lọc", "Clear")}</button>` : ""}</span>`);
const named = (key, title, calls, why) => !calls.length ? "" : `<details class="note qcCheck cols1" data-see="${key}" ${S.see[key] ? "open" : ""}><summary>${title} · ${L("Xem chuyến", "See calls")}</summary>${calls.map(c => `<button class="link" data-open="${esc(c.id)}"><b>${esc(c.name)} · ${esc(c.voyage)} · ${dt(c.atb)}</b><small>${esc(why(c))}</small></button>`).join("")}</details>`;
const twice = (calls, vi, en) => named("twice", L(vi, en), calls.filter(isRevision), c => c.flags.find(f => f.kind === "revision").detail);
const teuOf = x => x.noTeu === x.calls && x.calls ? missing() : nf(x.teu) + (x.noTeu ? ` <small class="wait">${L(`thiếu ${x.noTeu}`, `${x.noTeu} missing`)}</small>` : "");  // a missing TEU is not a zero
function cargoNotes(t, calls) {
  const why = c => !c.cargo ? L("Báo cáo không có bảng hàng hóa", "The report has no cargo table") : !cargoWhole(c) ? L("Bảng hàng hóa còn thiếu số", "The cargo table is incomplete") : L(`Bảng hàng hóa cộng ${nf(cargoSum(c))} cont, tổng trên báo cáo ${c.conts == null ? "chưa có" : nf(c.conts)}`, `The cargo table adds up to ${nf(cargoSum(c))}, the report total is ${c.conts == null ? "missing" : nf(c.conts)}`);
  return named("left", L(`${nf(t.left.length)} chuyến chưa đủ chi tiết hàng, chưa tính vào trang này`, `${calls_(t.left.length)} without complete cargo details, left out of this page`), t.left, why)
    + twice(calls, "Có chuyến cần đối chiếu số chuyến, sản lượng có thể đang tính hai lần", "Some voyage numbers need checking, quantities may be counted twice");
}
/* heads: [name, left-aligned, only when wide]. rows: {cells, attr, card} */
function plainTable(heads, rows, foot) {
  const on = heads.map(h => !h[2] || wideTable()), keep = a => a.filter((_, i) => on[i]), line = r => keep(r).map((x, i) => `<td class="${keep(heads)[i][1] ? "l" : ""} ${i ? "" : "nm"}">${x}</td>`).join("");
  return `<table class="plain"><thead><tr>${keep(heads).map(h => `<th class="${h[1] ? "l" : ""}">${h[0]}</th>`).join("")}</tr></thead><tbody>${rows.map(r => `<tr ${r.attr ? `tabindex="0" ${r.attr}` : 'class="still"'}>${line(r.cells)}</tr>`).join("")}</tbody>${foot ? `<tfoot><tr>${line(foot)}</tr></tfoot>` : ""}</table>
    <div class="cards">${rows.map(r => r.attr ? `<button class="card" ${r.attr}>${r.card}</button>` : `<div class="card still">${r.card}</div>`).join("")}</div>`;
}
const card4 = (a, b, c, d) => `<b>${a}</b><span class="r">${b}</span><small>${c}</small><small class="r">${d}</small>`;
const pagerRow = (pages, n, unit) => pages > 1 ? `<div class="more">${pager(pages)}<span>${nf(n)} ${unit}</span></div>` : "";
const lineAttr = x => x.op ? `data-line="${esc(x.op)}" title="${S.op ? L("Bấm để xem lại mọi hãng tàu", "Select to see all lines again") : L("Bấm để chỉ xem hãng này", "Select to see this line alone")}"` : "";
const lineHead = () => `<header class="phead"><h2>${L("Theo hãng tàu", "By line")}</h2><span class="cnt">${S.op ? L("Bấm lại để xem mọi hãng", "Select again to see all lines") : L("Bấm một hãng để xem riêng", "Select a line to see it alone")}</span></header>`;

/* Stacked columns in plain HTML, they stretch with the screen. cols: {name, tick, parts, note, cls} */
let stack = null;
function stacked(cols, series, label) {
  const top = Math.max(1, ...cols.map(c => add(series.map(([k]) => c.parts[k])))), step = [1, 10, 100, 1000, 1e4, 1e5, 1e6].flatMap(n => [n, n * 2, n * 5]).find(n => top / n <= 4), max = Math.ceil(top / step) * step; stack = { cols, series };
  return `<div class="bars" tabindex="0" role="group" aria-label="${label}. ${L("Dùng phím mũi tên trái, phải để xem từng cột", "Use the left and right arrow keys to read each column")}">
    ${Array.from({ length: Math.round(max / step) + 1 }, (_, i) => `<u style="bottom:${i * step / max * 100}%"><span>${nf(i * step)}</span></u>`).join("")}
    <div class="cols">${cols.map(c => `<div class="col ${c.cls || ""}">${[...series].reverse().map(([k, , color]) => c.parts[k] ? `<i class="${color}" style="height:${c.parts[k] / max * 100}%"></i>` : "").join("")}</div>`).join("")}</div>
    <div class="ticks">${cols.map(c => `<span>${c.tick}</span>`).join("")}</div><div class="tip" role="status" hidden></div></div>`;
}
function drawStack(root) {  // fewer labels when there is no room, and the reading of one column
  const box = root.querySelector(".bars"); if (!box || !stack) return;
  const { cols, series } = stack, plot = box.querySelector(".cols"), every = Math.max(1, Math.ceil(46 / (plot.clientWidth / cols.length))), tip = box.querySelector(".tip"), all = [...box.querySelectorAll(".col")]; let at = -1;
  box.querySelectorAll(".ticks span").forEach((t, i) => t.style.visibility = (cols.length - 1 - i) % every ? "hidden" : "");
  const show = i => {
    all[at]?.classList.remove("at"); at = i; const c = cols[i], el = all[i], some = series.filter(([k]) => c.parts[k] != null); el.classList.add("at"); tip.hidden = false;
    tip.innerHTML = `<b>${c.name}</b>${some.map(([k, v, color]) => `<span><i class="sq ${color}"></i>${v}<strong>${nf(c.parts[k])}</strong></span>`).join("")}${some.length ? `<span>${L("Tổng", "Total")}<strong>${nf(add(some.map(([k]) => c.parts[k])))}</strong></span>` : ""}${c.note ? `<small>${c.note}</small>` : ""}`;
    const x = el.offsetLeft, W = box.clientWidth; tip.style.left = Math.max(0, Math.min(W - tip.offsetWidth, x > W / 2 ? x - tip.offsetWidth - 10 : x + el.offsetWidth + 10)) + "px";
  };
  const hide = () => { all[at]?.classList.remove("at"); at = -1; tip.hidden = true; };
  box.onpointermove = box.onpointerdown = e => { const r = plot.getBoundingClientRect(); show(Math.max(0, Math.min(cols.length - 1, Math.floor((e.clientX - r.left) / r.width * cols.length)))); };
  box.onpointerleave = e => { if (e.pointerType === "mouse") hide(); }; box.onblur = hide;
  box.onkeydown = e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (!d) return; e.preventDefault(); show(at < 0 ? cols.length - 1 : Math.max(0, Math.min(cols.length - 1, at + d))); };
}

/* ---------- Market ---------- */
function slotsOf(calls, by) {  // every period from the first call to the last, an empty one keeps its place
  const out = new Map(); if (!calls.length) return out;
  for (let d = slot(calls[calls.length - 1].atb, by), end = slot(calls[0].atb, by); d <= end; d = after(d, by)) out.set(+d, []);
  for (const c of calls) out.get(+slot(c.atb, by)).push(c);
  return out;
}
function marketPage(calls) {
  const t = cargoOf(calls), notes = cargoNotes(t, calls); if (!t.calls) return notes + nothing(["số liệu hàng hóa", "cargo figures"], calls);
  const good = calls.filter(c => !badDate(c)), off = t.calls - good.filter(cargoFits).length, days = good.length ? (good[0].atb - good[good.length - 1].atb) / 864e5 : 0, by = ["week", "month", "quarter"].includes(S.per) ? S.per : days <= 200 ? "week" : "month";
  const slots = [...slotsOf(good, by)].map(([d, cs]) => [new Date(d), cargoOf(cs)]), lost = x => x.left.length ? L(`${x.left.length} chuyến chưa đủ chi tiết`, `${x.left.length} incomplete`) : L("Không có chuyến", "No calls"), unit = groupName(by).toLowerCase(), lines = byLine(calls), JOBS = jobs(), title = L(`Sản lượng theo ${unit}`, `Throughput by ${unit}`);
  const share = (n, what) => figure(what, `${pct(n, t.conts)}%`, "", `${nf(n)} cont`), row = (x, name) => { const d = pct(x.dis, x.dis + x.load); return [name, nf(x.calls), nf(x.conts), `<span class="share"><i style="width:${t.conts ? x.conts / t.conts * 100 : 0}%"></i></span>${pct(x.conts, t.conts)}%`, nf(x.dis), nf(x.load), x.dis + x.load ? `${d} / ${100 - d}` : "", nf(x.shift), nf(x.full), nf(x.empty), teuOf(x)]; };
  return `${notes}<section class="kpis four">${figure(L("Sản lượng", "Throughput"), nf(t.conts), "cont", `${t.noTeu === t.calls ? "" : `${nf(t.teu)} TEU · `}${calls_(t.calls)}${t.noTeu ? ` · ${L(`${t.noTeu} chuyến thiếu TEU`, `${t.noTeu} without TEU`)}` : ""}`, t.noTeu)}${share(t.dis, JOBS[0][1])}${share(t.load, JOBS[1][1])}${figure(JOBS[2][1], `${n1(t.conts ? t.shift / t.conts * 100 : 0)}%`, "", `${nf(t.shift)} cont, ${L("tính cả lúc hạ và lúc xếp lại", "both directions counted")}`)}</section>
  <section class="panel cols1 trend"><header class="phead"><h2>${title}</h2>${choose("per", groups(["week", "month", "quarter"]), by, L("Gộp theo", "Group by"))}</header>${squares(JOBS, L("cont, theo ngày ATB", "cont, by ATB date"))}
    ${!slots.length ? "" : stacked(slots.map(([d, x]) => ({ name: slotName(d, by), tick: slotTick(d, by), parts: x.calls ? { dis: x.dis, load: x.load, shift: x.shift } : {}, note: x.calls ? `${calls_(x.calls)}${x.noTeu === x.calls ? "" : ` · ${nf(x.teu)} TEU`}${x.left.length ? ` · ${lost(x)}` : ""}` : lost(x) })), JOBS, title)}
    ${off ? `<p class="qcFoot">${L(`${calls_(off)} cần kiểm tra ngày giờ, có trong tổng nhưng không có trong biểu đồ.`, `${calls_(off)} with dates to check: in the totals, not in the chart.`)}</p>` : ""}
    <details data-see="numbers" ${S.see.numbers ? "open" : ""}><summary>${L("Xem bảng số", "See the numbers")}</summary><div class="nums"><table><thead><tr><th class="l">${groupName(by)}</th><th>${L("Chuyến", "Calls")}</th>${JOBS.map(x => `<th>${x[1]}</th>`).join("")}<th>${L("Tổng cont", "Total cont")}</th><th>TEU</th></tr></thead><tbody>${[...slots].reverse().map(([d, x]) => `<tr><td class="l">${slotName(d, by)}</td>${x.calls ? [nf(x.calls) + (x.left.length ? `<small class="wait"> +${x.left.length} ${L("chưa đủ", "incomplete")}</small>` : ""), ...[x.dis, x.load, x.shift, x.conts].map(nf), teuOf(x)].map(v => `<td>${v}</td>`).join("") : `<td class="l na" colspan="6">${lost(x)}</td>`}</tr>`).join("")}</tbody></table></div></details></section>
  <section class="panel cols1">${lineHead()}
    ${plainTable([[L("Hãng tàu", "Line"), 1], [L("Chuyến", "Calls")], [L("Tổng cont", "Total cont")], [L("Tỷ trọng", "Share")], [JOBS[0][1]], [JOBS[1][1]], [L("Dỡ / xếp (%)", "Disch. / load (%)")], [JOBS[2][1]], [L("Có hàng", "Laden"), 0, 1], [L("Rỗng", "Empty"), 0, 1], ["TEU"]],
      lines.map(x => ({ cells: row(x, lineName(x.op)), attr: lineAttr(x), card: card4(lineName(x.op), `<b>${nf(x.conts)}</b> cont`, `${JOBS[0][1]} ${nf(x.dis)} · ${JOBS[1][1].toLowerCase()} ${nf(x.load)} · ${L("đảo", "shift")} ${nf(x.shift)}`, `${pct(x.conts, t.conts)}% · ${calls_(x.calls)}`) })), lines.length > 1 ? row(t, all_()) : null)}</section>`;
}

/* ---------- Container ---------- */
function shareRows(title, series, list) {
  const val = (x, k) => k[0] === "s" ? x.s[+k[1]] : x[k], p = (x, k) => x.conts ? val(x, k) / x.conts * 100 : 0;
  return `<section class="panel"><header class="phead"><h2>${title}</h2></header>${squares(series, L("% số cont", "% of cont"))}<div class="mix">${list.map(([name, x]) => `<b>${name}</b><div role="img" aria-label="${series.map(([k, v]) => `${v} ${n1(p(x, k))}%`).join(", ")}" title="${series.map(([k, v]) => `${v}: ${nf(val(x, k))} cont, ${n1(p(x, k))}%`).join(" · ")}">${series.map(([k, , c]) => p(x, k) ? `<i class="${c}" style="flex:${p(x, k)} 0 0">${p(x, k) >= 12 ? `<em>${Math.round(p(x, k))}%</em>` : ""}</i>` : "").join("")}</div>`).join("")}</div></section>`;
}
function containerPage(calls) {
  const t = cargoOf(calls), notes = cargoNotes(t, calls); if (!t.calls) return notes + nothing(["số liệu container", "container figures"], calls);
  const FULL = L("Có hàng", "Laden"), EMPTY = L("Rỗng", "Empty"), lines = byLine(calls), list = [...(lines.length > 1 ? [[all_(), t]] : []), ...lines.map(x => [lineName(x.op), x])], box = (n, what) => figure(what, `${pct(n, t.conts)}%`, "", `${nf(n)} cont`);
  const row = (x, name) => [name, nf(x.calls), nf(x.conts), nf(x.full), nf(x.empty), `${pct(x.full, x.conts)}%`, ...x.s.map(nf), teuOf(x)];
  return `${notes}<section class="kpis four">${box(t.full, FULL)}${box(t.empty, EMPTY)}${box(t.s[0], "20'")}${figure(L("40' và 45'", "40' and 45'"), `${pct(t.s[1] + t.s[2], t.conts)}%`, "", `${nf(t.s[1])} cont 40' · ${nf(t.s[2])} cont 45'`)}</section>
  <div class="two">${shareRows(L("Có hàng và rỗng", "Laden and empty"), [["full", FULL, "c1"], ["empty", EMPTY, "c0"]], list)}${shareRows(L("Cỡ container", "Container size"), [["s0", "20'", "c1"], ["s1", "40'", "c2"], ["s2", "45'", "c0"]], list)}</div>
  <section class="panel cols1">${lineHead()}
    ${plainTable([[L("Hãng tàu", "Line"), 1], [L("Chuyến", "Calls")], [L("Tổng cont", "Total cont")], [FULL], [EMPTY], [L("% có hàng", "% laden")], ["20'"], ["40'"], ["45'"], ["TEU"]],
      lines.map(x => ({ cells: row(x, lineName(x.op)), attr: lineAttr(x), card: card4(lineName(x.op), `<b>${nf(x.conts)}</b> cont`, `${FULL} ${nf(x.full)} · ${EMPTY.toLowerCase()} ${nf(x.empty)}`, `20' ${pct(x.s[0], x.conts)}%`) })), lines.length > 1 ? row(t, all_()) : null)}
    <p class="qcFoot">${L("Gồm dỡ, xếp và đảo chuyển. Cont lạnh nằm trong Có hàng hoặc Rỗng theo cột của báo cáo.", "Discharge, load and shifting together. Reefers are under Laden or Empty, as in the report.")}</p></section>`;
}

/* ---------- Forecast: average of the three months just before, discharge and load only ---------- */
const NEAR = 3 * 864e5;  // ships arrive almost daily. If reports stop more than 3 days short of a month end, that month is not complete
const monthOf = d => slot(d, "month"), nextMonth = d => after(monthOf(d), "month"), monthName = d => `${p2(d.getMonth() + 1)}/${d.getFullYear()}`;
const pslot = (d, by) => by === "year" ? new Date(d.getFullYear(), 0, 1) : slot(d, by), pafter = (d, by) => by === "year" ? new Date(d.getFullYear() + 1, 0, 1) : after(d, by), pname = (d, by) => by === "year" ? `${groupName(by)} ${d.getFullYear()}` : slotName(d, by);
/* Whether a month is complete is decided on every report of the port, not on the filtered ones:
   a small line may truly have no ship in a month, but a month without any report is a month not entered. */
function coverage() {
  const all = NET.data.calls.filter(c => !badDate(c)), has = new Set(all.map(c => +monthOf(c.atb))); if (!all.length) return () => false;
  const old = midnight(all[all.length - 1].atb), last = midnight(all[0].atb), begin = old - monthOf(old) <= NEAR ? monthOf(old) : nextMonth(old), end = nextMonth(last) - last <= NEAR ? nextMonth(last) : monthOf(last), from = S.from ? new Date(S.from + "T00:00") : begin, to = S.to ? new Date(S.to + "T00:00") : null;
  if (to) to.setDate(to.getDate() + 1);
  return (d, by) => {
    const e = pafter(d, by); if (d < begin || d < from || e > end || e > NET.data.readAt || (to && e > to)) return false;
    for (let m = d; m < e; m = nextMonth(m)) if (!has.has(+m)) return false;
    return true;
  };
}
function periods(calls, by) {
  const fine = c => !badDate(c) && cargoFits(c), good = calls.filter(c => !badDate(c)), map = new Map(), whole = coverage(); if (!good.some(fine)) return [];
  const last = S.to && new Date(S.to + "T23:59:59") < NET.data.readAt ? new Date(S.to + "T23:59:59") : NET.data.readAt;
  for (let d = pslot(good[good.length - 1].atb, by); d <= last || d <= good[0].atb; d = pafter(d, by)) map.set(+d, { d, by, dis: 0, load: 0, calls: 0, left: 0, whole: whole(d, by) });
  for (const c of calls) { const p = map.get(+pslot(c.atb, by)); if (!p) continue; if (!fine(c)) { p.left++; p.whole = false; continue; } p.last ||= c.atb; p.calls++;  // one call left out makes the period incomplete, never a smaller total
    p.dis += worked(c, "dis"); p.load += worked(c, "load"); }
  const list = [...map.values()]; while (!list[list.length - 1].calls && !list[list.length - 1].left && !list[list.length - 1].whole) list.pop();  // months after the last report: said once on the page, not as a row of blanks each
  list.forEach((p, i) => { const b = list[i - 1]; p.sum = p.dis + p.load; p.move = p.whole && b?.whole && b.sum ? (p.sum - b.sum) / b.sum * 100 : null; });
  return list;
}
function estimate(months) {  // the target is the month still running, or the month right after the chosen end date
  const last = S.to && new Date(S.to + "T23:59:59") < NET.data.readAt ? nextDay(new Date(S.to + "T00:00")) : NET.data.readAt;
  const d = monthOf(last), at = new Map(months.map(p => [+p.d, p])), three = x => [3, 2, 1].map(n => new Date(x.getFullYear(), x.getMonth() - n, 1)), base = three(d).map(x => at.get(+x)), lack = three(d).filter((_, i) => !base[i]?.whole);
  const mean = (a, k) => Math.round(add(a.map(p => p[k])) / a.length), tried = months.filter(p => p.whole && three(p.d).every(x => at.get(+x)?.whole)).slice(-12), real = sumOf(tried, p => p.sum);
  const off = real ? sumOf(tried, p => Math.abs(mean(three(p.d).map(x => at.get(+x)), "sum") - p.sum)) / real * 100 : null;
  return lack.length ? { d, lack, left: new Set(months.filter(p => p.left).map(p => +p.d)) } : { d, lack, base, dis: mean(base, "dis"), load: mean(base, "load"), get sum() { return this.dis + this.load; }, tried: tried.length, off };
}
function whyNone(est) {
  const names = list => list.map(monthName).join(", "), cut = est.lack.filter(d => cutByDates(d, "month")), has = coverage();
  return L("Cần đủ ba tháng liền trước. ", "Needs the three months before. ") + (cut.length ? L(`Bộ lọc ngày chưa gồm đủ ${names(cut)}`, `The chosen dates leave out ${names(cut)}`) : est.lack.every(d => has(d, "month") && !est.left.has(+d)) ? L(`Chưa có chuyến ở ${names(est.lack)}`, `No calls yet in ${names(est.lack)}`) : L(`Thiếu ${names(est.lack)}`, `Missing ${names(est.lack)}`));
}
const FBY = ["month", "quarter", "year"], fby = () => FBY.includes(S.per) ? S.per : "month";
const forecastRows = calls => periods(calls, fby()).reverse();
const cutByDates = (d, by) => (S.from && d < new Date(S.from + "T00:00")) || (S.to && pafter(d, by) > nextDay(new Date(S.to + "T00:00")));
function whyPart(p) {  // empty when the only reason is a call left out, which has its own chip
  const last = NET.data.calls.find(c => !badDate(c))?.atb;
  if (pafter(p.d, p.by) > NET.data.readAt) return L(`Chưa hết ${groupName(p.by).toLowerCase()}`, `${groupName(p.by)} still running`);
  if (cutByDates(p.d, p.by)) return L("Chưa đủ ngày trong bộ lọc", "Cut by the chosen dates");
  return pafter(p.d, p.by) - midnight(last) > NEAR ? L(`Báo cáo mới đến ${date(last)}`, `Reports only up to ${date(last)}`) : coverage()(p.d, p.by) ? "" : L("Chưa đủ báo cáo", "Reports incomplete");
}
const reasons = p => [p.whole ? "" : whyPart(p), p.left ? L(`Thiếu ${p.left} chuyến`, `${p.left} calls left out`) : ""].filter(Boolean);
function forecastPage(calls) {
  const months = periods(calls, "month"), dates = calls.filter(badDate), t = cargoOf(calls), notes = cargoNotes(t, calls) + named("dates", L(`${calls_(dates.length)} cần kiểm tra ngày giờ, chưa tính vào trang này`, `${calls_(dates.length)} with dates to check, left out of this page`), dates, c => c.flags.find(f => f.kind === "date").detail); if (!months.length) return notes + nothing(["số liệu hàng hóa", "cargo figures"], calls);
  const by = fby(), unit = groupName(by).toLowerCase(), pair = jobs().slice(0, 2), [DIS, LOAD] = pair.map(x => x[1]), rows = forecastRows(calls), est = estimate(months), ok = !est.lack.length, now = months.filter(p => p.whole).pop(), newest = NET.data.calls.find(c => !badDate(c))?.atb, run = months.find(p => +p.d === +est.d);
  const sign = v => `${v > 0 ? "+" : ""}${n1(v)}%`, diff = p => `${p.load > p.dis ? "+" : ""}${nf(p.load - p.dis)}`, LAST = L("Tháng đủ ngày gần nhất", "Latest complete month");
  const cols = months.slice(-13).map(p => ({ name: slotName(p.d, "month"), tick: slotTick(p.d, "month"), parts: p.calls || p.whole ? { dis: p.dis, load: p.load } : {}, note: p.whole ? calls_(p.calls) : reasons(p).join(" · "), cls: p.whole ? "" : "part" }));
  if (ok) cols.push({ name: L(`Ước tính cả tháng ${monthName(est.d)}`, `Estimate for ${monthName(est.d)}`), tick: L("Ước tính", "Estimate"), parts: { dis: est.dis, load: est.load }, note: L("Trung bình 3 tháng trước", "Average of the 3 months before"), cls: "guess" });
  const [view, pages] = paged(rows, 14), chip = p => reasons(p).map(x => `<span class="chip w">${x}</span>`).join("");
  return `${notes}<section class="kpis four">
    ${now ? figure(LAST, nf(now.sum), "cont", `${L("Tháng ", "")}${monthName(now.d)}${now.move == null ? "" : ` · ${sign(now.move)} ${L("so với tháng trước", "on the month before")}`}`) + figure(DIS, `${pct(now.dis, now.sum)}%`, "", `${nf(now.dis)} cont`) + figure(LOAD, `${now.sum ? 100 - pct(now.dis, now.sum) : 0}%`, "", `${nf(now.load)} cont`)
      : figure(LAST, L("Chưa có", "None"), "", L("Khoảng đang xem chưa trọn tháng nào", "No complete month in view")) + figure(DIS, L("Chưa có", "None"), "", "") + figure(LOAD, L("Chưa có", "None"), "", "")}
    ${figure(L(`Ước tính cả tháng ${monthName(est.d)}`, `Estimate for ${monthName(est.d)}`), ok ? nf(est.sum) : L("Chưa đủ dữ liệu", "Not enough data"), ok ? "cont" : "", ok ? (run?.calls ? L(`Đã có ${nf(run.sum)} cont, ATB đến ${day(run.last)}`, `${nf(run.sum)} cont so far, ATB up to ${day(run.last)}`) : L("Trung bình 3 tháng trước", "Average of the 3 months before")) : whyNone(est), !ok, "guessBox")}</section>
  <section class="panel cols1 trend"><header class="phead"><h2>${L("Từng tháng và ước tính", "Each month and the estimate")}</h2></header>${squares(pair, L("cont, không gồm đảo chuyển", "cont, shifting not included"))}${stacked(cols, pair, L("Dỡ và xếp từng tháng", "Discharge and load by month"))}
    <p class="qcFoot">${ok ? `<b>${L("Cách ước tính:", "How it is estimated:")}</b> ${L(`trung bình ba tháng liền trước, ${est.base.map(p => monthName(p.d)).join(", ")}. Đây không phải số đã làm.`, `the average of the three months before, ${est.base.map(p => monthName(p.d)).join(", ")}. These are not actual figures.`)} ` : ""}${est.off != null && est.tried >= 3 ? L(`Thử lại cách này với ${est.tried} tháng đã qua, mỗi tháng chỉ dùng số liệu có trước đó, lệch bình quân ${n1(est.off)}%. `, `Tried on ${est.tried} past months, each with earlier data only: ${n1(est.off)}% off on average. `) : ""}${newest && nextMonth(newest) < monthOf(NET.data.readAt) && !S.to ? L(`Báo cáo mới nhất có ATB ${date(newest)}, các tháng sau chưa có báo cáo. `, `The latest report has ATB ${date(newest)}, later months have no report yet. `) : ""}${cols.some(c => c.cls === "part") ? L("Cột nhạt là tháng chưa đủ, không dùng để ước tính.", "Pale columns are incomplete months, not used for the estimate.") : ""}</p></section>
  <section class="panel cols1 trend"><header class="phead"><h2>${L(`Dỡ và xếp theo ${unit}`, `Discharge and load by ${unit}`)}</h2>${choose("per", groups(FBY), by, L("Gộp theo", "Group by"))}</header>
    ${plainTable([[L("Thời gian", "Period"), 1], [L("Chuyến", "Calls")], [DIS], [LOAD], [L("Tổng cont", "Total cont")], [L(`So với ${unit} trước`, `On the ${unit} before`)], [L("Xếp trừ dỡ", "Load minus disch.")], [L("Ghi chú", "Notes"), 1]],
      view.map(p => ({ cells: p.calls || p.whole ? [pname(p.d, by), nf(p.calls), nf(p.dis), nf(p.load), `<b>${nf(p.sum)}</b>`, p.move == null ? "" : sign(p.move), diff(p), chip(p)] : [pname(p.d, by), missing(), "", "", "", "", "", chip(p)], card: card4(pname(p.d, by), p.calls || p.whole ? `<b>${nf(p.sum)}</b> cont` : missing(), p.whole ? `${DIS} ${nf(p.dis)} · ${LOAD.toLowerCase()} ${nf(p.load)}` : `<span class="wait">${reasons(p).join(" · ")}</span>`, p.move == null ? "" : sign(p.move)) })))}${pagerRow(pages, rows.length, unit)}</section>`;
}

/* ---------- Files ---------- */
const endOf = { month: "thang", quarter: "quy", year: "nam" };
function forecastFile(rows) {
  return [`do_xep_${rows.length}_${endOf[fby()]}.csv`, [["Thoi gian", "Chuyen", "Do", "Xep", "Tong cont", "So voi ky truoc (%)", "Xep tru do", "Ghi chu"], ...rows.map(p => [pname(p.d, p.by), ...(p.calls || p.whole ? [p.calls, p.dis, p.load, p.sum, p.move, p.load - p.dis] : Array(6).fill("")), reasons(p).join("; ")])]];
}
function cargoFile(rows) {
  const name = { dis: "Do", load: "Xep", shift: "Dao chuyen" }, sides = [["full", "co hang"], ["empty", "rong"]], cut = c => cargoFits(c) ? "" : !c.cargo ? "Báo cáo không có bảng hàng hóa, chưa tính vào trang" : "Bảng hàng hóa chưa khớp tổng, chưa tính vào trang", lack = c => [cut(c), c.teu == null ? "Thiếu TEU" : "", badDate(c) ? "Cần kiểm tra ngày giờ" : ""].filter(Boolean).join("; ");
  return [`hang_hoa_${rows.length}_chuyen.csv`, [["Tau", "Chuyen", "Hang tau", "Cau ben", "ATB", ...WORK.flatMap(k => sides.flatMap(([, s]) => ["20", "40", "45"].map(z => `${name[k]} ${s} ${z}`))), "Tong cont", "TEU", "Ghi chu"], ...rows.map(c => [c.name, c.voyage, c.op, c.berth, full(c.atb), ...WORK.flatMap(k => sides.flatMap(([side]) => [0, 1, 2].map(i => c.cargo?.[k]?.[side]?.[i]))), c.conts, c.teu, lack(c)])]];
}
