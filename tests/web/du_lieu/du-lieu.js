/* Dữ liệu GIẢ cho bản mẫu phương án A. Cỡ lấy theo số đếm trên bộ Excel thật (do_400.py, xet_400.py): 397 chuyến trong 19 tháng, 16 tàu, 4 hãng, 5 cầu bến,
   tên tàu dài nhất 19 ký tự, số chuyến 13 ký tự, 1 đến 7 cẩu, tới 12 lần delay, 7 chuyến thiếu số liệu QC, chuyến nằm cầu dài nhất 383,6 giờ (chờ hàng qua Tết).
   Thêm ?ca=cu để có các ca khó: trùng báo cáo, sai năm ATB, chưa tính được năng suất, mã cẩu ngoài 7 cẩu của cảng, giờ ngưng ghi sau ATD.
   breaks[] là từng khoảng ngưng của cả tàu, bảng Break Time: {side: "dis" | "load" | "both", from, to, hours, outside, group: 1 | 2 | 3 | null, kind, basis: "code" | "text" | "crane" | ""}. hours là phần nằm trong giờ làm hàng, cộng lại bằng stop. Cách xếp group ở ngung_tau.py.
   Các trường lastReport, recheck, flags[].kind, wait là ĐỀ XUẤT, máy chủ chưa trả. */
const TDR = (() => {
  let s = 20261223; const rnd = () => (s = (s * 1103515245 + 12345) % 2147483648) / 2147483648;
  const pick = a => a[Math.floor(rnd() * a.length)], between = (a, b) => a + rnd() * (b - a), old = new URLSearchParams(location.search).get("ca") === "cu";
  const ships = [["DEMO NORTHERN LIGHT", "LNA"], ["DEMO PACIFIC HOPE", "LNA"], ["DEMO EAST BRIDGE", "LNB"], ["DEMO GOLDEN RIVER", "LNB"], ["DEMO SILVER COAST", "LNC"], ["DEMO BLUE HORIZON", "LNC"], ["DEMO GREEN ISLAND", "LNA"], ["DEMO RED LANTERN", "LNB"],
    ["DEMO WHITE PEARL", "LND"], ["DEMO OCEAN TRADER", "LNA"], ["DEMO SOUTH STAR", "LNB"], ["DEMO LOTUS", "LNC"], ["DEMO BAMBOO", "LNA"], ["DEMO MORNING TIDE", "LNB"], ["DEMO CORAL BAY", "LND"], ["DEMO JADE", "LNC"]];
  const berths = ["B-1", "B-02", "B-03", "B-04", "B-04A"], cranes = ["GC01", "GC02", "GW01", "GW02", "GW03", "GW04", "GW05"];
  const calls = []; let t = new Date(2025, 0, 3, 6, 0).getTime();
  for (let i = 0; i < 397; i++) {
    const [name, op] = ships[(i * 7) % 16];
    t += between(20, 47.2) * 3600e3; const atb = new Date(Math.round(t / 3e5) * 3e5), yy = String(atb.getFullYear()).slice(2), wk = String(Math.ceil((atb - new Date(atb.getFullYear(), 0, 1)) / 6048e5)).padStart(2, "0");
    const stay = i % 23 === 7 ? between(38, 58) : between(10, 21), net = stay * between(.55, .78);
    const conts = Math.round(between(395, i % 9 === 4 ? 1121 : 760)), nmph = Math.round(between(i % 5 < 2 ? 29 : 45, i % 5 < 2 ? 44.5 : 62) * 10) / 10;
    const n = i % 97 === 50 ? 7 : i % 6 === 0 ? 4 : i % 10 === 3 ? 2 : i % 40 === 21 ? 1 : 3, start = (i * 2) % 7;
    const qc = Array.from({ length: n }, (_, k) => ({ crane: cranes[(start + k) % 7], conts: Math.round(conts / n + between(-25, 25)), gross: +(net * between(.7, .95)).toFixed(1), nmh: +(nmph / n * between(.9, 1.15) + 12).toFixed(1) }));
    const delays = Array.from({ length: i === 390 ? 12 : i % 10 === 3 ? 0 : 1 + Math.floor(rnd() * 4) }, (_, k) => ({ crane: qc[k % n].crane, kind: pick(["Kỹ thuật cảng", "Chờ hàng và tàu", "Thời tiết", "Thao tác cẩu"]), hours: +between(.2, 2.4).toFixed(1) }));
    // Chỉ cho bản minh họa. Từng lần ngưng đã được xác định nguyên nhân từ trước.
    for (const d of delays) d.group = d.kind === "Thời tiết" ? 3 : d.kind === "Chờ hàng và tàu" ? 2 : 1;
    calls.push({ id: "r" + i, name, op, berth: berths[i % 5], voyage: i % 20 === 6 ? `${yy}${wk}1S-${yy}${wk}2N` : i % 6 === 2 ? `${yy}${wk}S-${yy}${wk}N` : `${yy}${wk}${i % 2 ? "N" : "S"}`, atb, atd: new Date(atb.getTime() + stay * 3600e3),
      stay: +stay.toFixed(1), net: +net.toFixed(1), conts, teu: Math.round(conts * between(1.5, 1.72)), nmph, qc, delays, flags: [], wait: null });
  }
  const long = (c, stay, wait, why, conts, net) => { c.stay = stay; c.atd = new Date(c.atb.getTime() + stay * 3600e3); c.wait = { hours: wait, why }; c.conts = conts; c.teu = Math.round(conts * 1.6); c.net = net; c.nmph = +(conts / net).toFixed(1); const k = conts / c.qc.reduce((s, x) => s + x.conts, 0); for (const x of c.qc) { x.conts = Math.round(x.conts * k); x.gross = +(net * .9).toFixed(1); x.nmh = +(x.conts / x.gross).toFixed(1); } };
  const near = (y, m, d) => calls.reduce((x, c) => !c.wait && Math.abs(c.atb - new Date(y, m, d)) < Math.abs(x.atb - new Date(y, m, d)) ? c : x);
  // Nằm cầu dài có lý do ghi trong báo cáo: vẫn tính bình thường, chỉ ghi chú
  long(near(2025, 0, 25), 383.6, 363.9, "Chờ kế hoạch xuất, qua Tết", 383, 17.8); long(near(2025, 1, 3), 152.6, 136.9, "Chờ kế hoạch xuất", 678, 12.9);
  long(near(2026, 1, 10), 139, 119.3, "Chờ hàng xuất của hãng tàu", 599, 18.4); const slow = near(2026, 5, 15); long(slow, 187, 148.9, "Chờ hàng (mã m trong báo cáo)", 31, 3.1);
  // Tàu dỡ xong, rời cầu đi sửa chữa rồi quay lại nhận hàng xuất: chủ dự án quyết là MỘT chuyến (23/12/2026). Có lý do nên không phải việc cần kiểm tra
  const back = near(2026, 1, 16); long(back, 88, 71.8, "Rời cầu đi sửa chữa, rồi quay lại nhận hàng xuất", 457, 14.3); back.wait.short = "Đi sửa chữa";
  // 7 chuyến thiếu số liệu QC
  for (const c of [slow, calls[394], calls[371], calls[330], calls[262], calls[171], calls[60]]) { c.qc = []; c.flags.push({ kind: "missing_qc", text: "Thiếu số liệu QC", detail: "Chưa đọc được dòng cẩu nào trong báo cáo, nên chưa có năng suất từng cẩu. Sản lượng và năng suất tàu vẫn tính." }); }
  for (const c of calls) if (c.qc.length) {
    const sum = c.qc.reduce((s,x) => s+x.conts,0);
    let seen=0, assigned=0;
    for (const x of c.qc) {
      seen += x.conts;
      x.conts = Math.round(seen*c.conts/sum) - assigned;
      assigned += x.conts;
    }
  }
  // Khoảng ngưng của cả tàu. Dùng dãy số riêng để các số khác của bản mẫu giữ nguyên
  let z = 77; const r2 = () => (z = (z * 1103515245 + 12345) % 2147483648) / 2147483648, WHY = [[1, "Sự cố cẩu QC (a)"], [2, "Chờ hàng (m)"], [2, "Chờ hàng (m)"], [1, "Kế hoạch khai thác cảng (g)"], [3, "Thời tiết xấu (w)"], [2, "Theo yêu cầu của tàu (i)"], [null, ""]];
  calls.forEach((c, i) => {
    const add = (from, hours, group, kind, side) => c.breaks.push({ side, from: new Date(from), to: new Date(+from + hours * 36e5), hours, outside: 0, group, kind, basis: group ? "code" : "" }); c.breaks = [];
    if (c.wait) add(+c.atb + 15e5, c.wait.hours, 2, c.wait.short === "Đi sửa chữa" ? "Đi sửa chữa" : "Chờ hàng (m)", "load");
    else for (let k = 0, n = i % 4 === 1 ? 0 : i % 11 === 5 ? 2 : 1; k < n; k++) { const [group, kind] = WHY[Math.floor(r2() * WHY.length)], hours = Math.round((.25 + r2() * .7) * 12) / 12; add(+c.atb + (3 + k * 4) * 36e5, hours, group, kind, k ? "load" : "dis"); }
    if (i % 40 === 10 && !c.wait) Object.assign(c.breaks[0], i % 80 === 50 ? { group: 1, kind: "Đổi ca", basis: "crane" } : { group: 2, kind: "", basis: "crane" });  // tàu không ghi mã, bảng cẩu cùng phút đó chỉ có một nhóm
    if (i === 387) c.breaks.unshift({ side: "dis", from: new Date(+c.atb + 3e5), to: new Date(+c.atb + 48e5), hours: 0, outside: 1.25, group: 1, kind: "Sự cố cẩu QC (a)", basis: "code" });  // ngưng trước khi bắt đầu làm hàng
    c.stop = +c.breaks.reduce((s, x) => s + x.hours, 0).toFixed(2); c.gross = +(c.net + c.stop).toFixed(2);
  });
  // Hàng hóa từng chuyến: dỡ, xếp, đảo chuyển, có hàng hay rỗng, cỡ. Dãy số riêng thứ ba, cộng lại đúng bằng conts và teu
  let h = 4099; const r3 = () => (h = (h * 1103515245 + 12345) % 2147483648) / 2147483648, FULL = { LNA: .86, LNB: .78, LNC: .82, LND: .7 };
  calls.forEach((c, i) => {
    const twenty = Math.max(0, 2 * c.conts - c.teu), big = i % 9 === 0 && c.conts > 200 ? 1 + i % 3 : 0, left = [twenty, c.conts - twenty - big, big], shift = i % 7 === 3 ? 2 * Math.round(4 + r3() * 22) : 0, dis = Math.round((c.conts - shift) * (.4 + r3() * .2));
    const part = (n, full) => { const rest = left[0] + left[1], out = [0, 0, left[2] && n > 60 ? left[2] : 0]; left[2] -= out[2]; out[0] = Math.min(left[0], Math.round((n - out[2]) * left[0] / (rest || 1))); out[1] = n - out[2] - out[0]; left[0] -= out[0]; left[1] -= out[1]; const f = out.map(v => Math.round(v * full)); return { full: f, empty: out.map((v, k) => v - f[k]) }; };
    c.cargo = { shift: part(shift, .9), dis: part(dis, FULL[c.op] - .1 + r3() * .1), load: null }; c.cargo.load = part(c.conts - shift - dis, Math.min(.97, FULL[c.op] + r3() * .1));
  });
  if (old) {  // các ca khó của dữ liệu cũ
    const b = calls[388], twin = { ...b, id: "r388b", atd: new Date(b.atd.getTime() - 36e5), stay: +(b.stay - 1).toFixed(1), flags: [] }; calls.splice(389, 0, twin);
    for (const x of [b, twin]) x.flags.push({ kind: "revision", group: "r388", text: "Trùng báo cáo", detail: "Có hai báo cáo cho cùng chuyến tàu, nên sản lượng đang tính 2 lần. Mở ứng dụng TDR để chọn báo cáo đúng." });
    const c = calls[392]; c.atb = new Date(c.atb); c.atb.setFullYear(c.atb.getFullYear() - 1); c.stay = Math.round((c.atd - c.atb) / 36e5); c.badDate = true;
    c.flags.push({ kind: "date", text: "Kiểm tra ngày ATB", detail: "ATB cách lúc bắt đầu làm hàng khoảng một năm. Có thể ghi sai năm. Đối chiếu ATB và Gangway secured với báo cáo gốc." });
    const bad = calls[385], wrong = bad.qc[0].crane; bad.qc[0].crane = "GG02"; for (const x of bad.delays) if (x.crane === wrong) x.crane = "GG02";  // mã ghi sai, không phải cẩu thứ tám
    calls[380].qc[0].review = "Giờ ngưng ghi sau khi tàu rời cầu (ATD). Kiểm tra ngày của lần ngưng";
    calls[376].cargo = null; calls[352].cargo = { ...calls[352].cargo, shift: { full: [2, 2, 0], empty: [0, 0, 0] } };  // không có chi tiết hàng, và chi tiết không bằng Grand Total
    const d = calls[391]; d.nmph = null; d.net = null; d.stop = null; d.breaks = [{ side: "dis", from: new Date(+d.atb + 108e5), to: null, hours: null, group: 1, outside: 0, kind: "Sự cố cẩu QC (a)", basis: "code" }]; d.flags.push({ kind: "net", text: "Kiểm tra giờ ngưng", detail: "Một lần ngưng của tàu thiếu giờ kết thúc, nên chưa tính giờ Net và chưa xếp chuyến này đạt hay dưới KPI." });
  }
  // Hằng ngày: một lần nhập là một tệp, một tàu
  const newest = calls.reduce((x, y) => y.atb > x.atb ? y : x), at = new Date(newest.atd.getTime() + 5 * 36e5);
  const lastReport = { id: newest.id, at, held: [
    { ship: "DEMO PACIFIC HOPE · 2502S", file: "TDR_DEMO_PACIFIC_HOPE_V2502S.xlsx", reason: "Ngày không khớp nhau", next: "ATB 15/06/2026 nhưng giờ làm hàng ở 07/01/2025. Chưa tính vào số liệu. Kiểm tra lại báo cáo, sửa trong Excel rồi nhập lại, hoặc mở ứng dụng TDR để xác nhận là đúng." }], refused: [
    { ship: "DEMO NORTHERN LIGHT · 2628N", file: "TDR_DEMO_NORTHERN_LIGHT_V2628N_BERTH_B-04A_14.07.2026_REV.xlsx", reason: "Thiếu ATD", next: "Điền ATD (giờ tàu rời cầu) vào báo cáo rồi nhập lại." }] };
  // Thỉnh thoảng: chọn cả thư mục để kiểm tra lại một khoảng thời gian dài
  const recheck = { total: 28, span: "01/06–30/06/2026", same: 26, replaced: 1, refused: [
    { ship: "DEMO GREEN ISLAND · 2608S", file: "TDR_DEMO_GREEN_ISLAND_V2620S.xlsx", reason: "Trùng số chuyến", next: "Số chuyến này đã có ở lần cập cầu 26/02/2026. Tên tệp ghi 2620S, kiểm lại ô Voyage trong báo cáo." }] };
  const ago = (days, hour) => new Date(newest.atd.getFullYear(), newest.atd.getMonth(), newest.atd.getDate() - days, hour, 12), prev = [...calls].sort((a, b) => b.atb - a.atb);
  const events = [{ at, text: `Đã nhập báo cáo ${newest.name} · ${newest.voyage}` }, { at: ago(1, 15), text: `Đã nhập báo cáo ${prev[1].name} · ${prev[1].voyage}` }, { at: ago(1, 14), warn: true, text: "Tệp Excel kết quả đang mở, chưa ghi được. Đã ghi lại sau khi đóng tệp" }, { at: ago(3, 9), text: `Đã nhập báo cáo ${prev[2].name} · ${prev[2].voyage}` }, { at: ago(4, 16), warn: true, text: "Báo cáo DEMO NORTHERN LIGHT · 2628N thiếu ATD, chưa nhập được" }];
  return { version: "3.1.0", events, calls, lastReport, recheck, readAt: new Date(at.getTime() + 27 * 6e4), kpi: 45, ops: ["LNA", "LNB", "LNC", "LND"], berths, ships: ships.map(x => x[0]).sort() };
})();
