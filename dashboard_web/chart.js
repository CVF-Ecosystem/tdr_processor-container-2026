/* QC speed over time. Each period adds moves and hours first, then divides. Line colours were measured for colour-blind readers on both themes. */
const byName = k => ({ day: L("Ngày", "Day"), week: L("Tuần", "Week"), month: L("Tháng", "Month"), quarter: L("Quý", "Quarter") })[k];
const BY = ["day", "week", "month", "quarter"], lineNames = () => [["gross", "Gross", "c0"], ["net", L("Khai thác", "Operating"), "c1"], ["driving", L("Vận hành", "Driving"), "c2"]];
const slot = (d, by) => by === "day" ? new Date(d.getFullYear(), d.getMonth(), d.getDate()) : by === "week" ? new Date(d.getFullYear(), d.getMonth(), d.getDate() - (d.getDay() + 6) % 7) : new Date(d.getFullYear(), by === "month" ? d.getMonth() : d.getMonth() - d.getMonth() % 3, 1);
const after = (d, by) => new Date(d.getFullYear(), d.getMonth() + (by === "month" ? 1 : by === "quarter" ? 3 : 0), d.getDate() + (by === "day" ? 1 : by === "week" ? 7 : 0));
const slotTick = (d, by) => by === "quarter" ? `${L("Q", "Q")}${d.getMonth() / 3 + 1}/${p2(d.getFullYear() % 100)}` : by === "month" ? `${p2(d.getMonth() + 1)}/${p2(d.getFullYear() % 100)}` : day(d);
function slotName(d, by) {
  if (by === "day") return date(d);
  if (by === "quarter") return `${byName(by)} ${d.getMonth() / 3 + 1}/${d.getFullYear()}`;
  if (by === "month") return `${byName(by)} ${p2(d.getMonth() + 1)}/${d.getFullYear()}`;
  const e = after(d, by); e.setDate(e.getDate() - 1); return `${byName(by)} ${day(d)}–${date(e)}`;
}
let chart = null;
function timeline(calls, lines) {
  const newest = calls[0].atb, oldest = calls[calls.length - 1].atb, days = (newest - oldest) / 864e5, by = BY.includes(S.by) ? S.by : days <= 45 ? "day" : days <= 200 ? "week" : "month", map = new Map();
  for (let d = slot(oldest, by), end = slot(newest, by); d <= end; d = after(d, by)) map.set(+d, { d, calls: new Set(), held: new Set(), moves: 0, gross: 0, net: 0, driving: 0 });
  for (const x of lines) {
    const b = map.get(+slot(x.c.atb, by));
    if (!x.stat) { b.held.add(x.c.id); continue; }
    b.calls.add(x.c.id); for (const k of ["moves", "gross", "net", "driving"]) b[k] += x.stat[k];
  }
  return { by, list: [...map.values()] };
}

function drawChart(root) {
  const box = root.querySelector(".plot"); if (!box || !chart) return;
  const { by, list } = chart, LINES = lineNames(), W = box.clientWidth, H = innerWidth > 768 ? 216 : 190, left = 34, right = 20, top = 10, bottom = 26, join = by === "day" || by === "week";
  const val = (b, k) => b.calls.size ? b.moves * 3600 / b[k] : null, vals = list.flatMap(b => LINES.map(([k]) => val(b, k))).filter(v => v != null);
  let lo = Math.min(...vals), hi = Math.max(...vals); const step = [1, 2, 5, 10, 20, 50, 100].find(n => (hi - lo) / n <= 4) || 200;
  lo = Math.max(0, Math.floor(lo / step) * step); hi = Math.ceil(hi / step) * step; if (hi === lo) hi += step;
  const x = i => list.length === 1 ? (left + W - right) / 2 : left + i * (W - left - right) / (list.length - 1), y = v => top + (hi - v) * (H - top - bottom) / (hi - lo), some = list.filter(b => b.calls.size).length;
  let g = "";
  for (let v = lo; v <= hi; v += step) g += `<line class="grid" x1="${left}" x2="${W - right}" y1="${y(v)}" y2="${y(v)}"/><text x="${left - 7}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
  const years = join && list[0].d.getFullYear() !== list[list.length - 1].d.getFullYear(), every = Math.ceil(list.length / Math.max(1, Math.floor((W - left - right) / (years ? 70 : 54))));
  list.forEach((b, i) => { if (i % every === 0) g += `<text x="${x(i)}" y="${H - 6}" text-anchor="middle">${slotTick(b.d, by)}${years ? "/" + p2(b.d.getFullYear() % 100) : ""}</text>`; });
  for (const [k, , c] of LINES) {
    let path = "", pen = false, dots = "";
    list.forEach((b, i) => {
      const v = val(b, k); if (v == null) { if (!join) pen = false; return; }
      path += `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`; pen = true;
      if (some <= 32 || (!join && !list[i - 1]?.calls.size && !list[i + 1]?.calls.size)) dots += `<circle class="${c}" cx="${x(i)}" cy="${y(v)}" r="4"/>`;
    });
    g += `<path class="${c}" d="${path}"/>${dots}`;
  }
  box.innerHTML = `<svg width="${W}" height="${H}" aria-hidden="true">${g}<line class="cross" y1="${top}" y2="${H - bottom}" hidden/></svg><div class="tip" role="status" hidden></div>`;
  const tip = box.querySelector(".tip"), cross = box.querySelector(".cross"), ok = list.map((b, i) => b.calls.size ? i : -1).filter(i => i >= 0); let at = -1;
  const show = i => {
    at = i; const b = list[i]; cross.removeAttribute("hidden"); cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); tip.hidden = false;
    tip.innerHTML = `<b>${slotName(b.d, by)}</b>${LINES.map(([k, v, c]) => `<span><i class="${c}"></i>${v}<strong>${speed(b, k)}</strong></span>`).join("")}<small>${nf(b.calls.size)} ${L("chuyến", "calls")} · ${nf(b.moves)} moves${b.held.size ? ` · ${b.held.size} ${L("chuyến chưa tính", "calls left out")}` : ""}</small>`;
    tip.style.left = Math.max(0, Math.min(W - tip.offsetWidth, x(i) > W / 2 ? x(i) - tip.offsetWidth - 12 : x(i) + 12)) + "px";
  };
  const hide = () => { at = -1; tip.hidden = true; cross.setAttribute("hidden", ""); };
  box.onpointermove = box.onpointerdown = e => { const px = e.clientX - box.getBoundingClientRect().left; show(ok.reduce((m, i) => Math.abs(x(i) - px) < Math.abs(x(m) - px) ? i : m, ok[0])); };
  box.onpointerleave = e => { if (e.pointerType === "mouse") hide(); }; box.onblur = hide;
  box.onkeydown = e => {
    const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (!d) return;
    e.preventDefault(); const p = ok.indexOf(at); show(p < 0 ? ok[ok.length - 1] : ok[Math.max(0, Math.min(ok.length - 1, p + d))]);
  };
}
