"""Sinh lại hai bộ dữ liệu giả lon.json.gz và kho.json.gz từ du-lieu.js. Cần Node.

    python -B sinh_lai.py

Chỉ chạy khi sửa du-lieu.js. Bộ kiểm trang đọc hai tệp .gz đã sinh sẵn, nên chạy bộ kiểm không cần Node.
Dữ liệu hoàn toàn tự tạo: tên tàu DEMO, hãng LNA đến LND, mốc thời gian cố định từ 03/01/2025.
"""

import gzip
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def big(hard):
    """Chạy du-lieu.js bằng node rồi thêm các trường mà /api/data của ứng dụng có."""
    code = f"""const fs=require('fs');globalThis.location={{search:{json.dumps('?ca=cu' if hard else '')}}};
const z=n=>String(n).padStart(2,'0'),loc=d=>d&&`${{d.getFullYear()}}-${{z(d.getMonth()+1)}}-${{z(d.getDate())}}T${{z(d.getHours())}}:${{z(d.getMinutes())}}:${{z(d.getSeconds())}}`;
const T=new Function(fs.readFileSync({json.dumps(str(HERE / 'du-lieu.js'))},'utf8')+';return TDR')();
Date.prototype.toJSON=function(){{return loc(this)}};
for(const c of T.calls){{c.reportId='bc-'+c.id;c.shipKey=c.name;c.source='TDR_'+c.name.replace(/ /g,'_')+'_V'+c.voyage+'.xlsx';c.primary=true;c.compare=false;c.craneCount=c.qc.length||null;c.qcIssue=c.qc.length?'':'empty';
 c.gmph=c.gross?c.conts/c.gross:null;c.vmph=c.stay?c.conts/c.stay:null;c.nmph=c.net?c.conts/c.net:null;if(c.net==null)c.gross=null,c.gmph=null;for(const x of c.qc){{x.review=x.review||'';delete x.nmh}}delete c.badDate}}
const L=T.lastReport;process.stdout.write(JSON.stringify({{version:T.version,readAt:T.readAt,total:T.calls.length+1,unchanged:0,kpi:T.kpi,ops:T.ops,berths:T.berths,ships:T.ships,calls:T.calls,held:{'L.refused.concat(L.held)' if hard else '[]'},lastBatch:{{at:L.at,processed:1,skipped:0,held:[],reports:['bc-'+L.id]}},events:[]}}))"""
    out = subprocess.run(
        ["node", "-e", code],
        capture_output=True,
        check=True,
        env={**os.environ, "TZ": "Asia/Ho_Chi_Minh"},
    ).stdout
    return json.loads(out.decode("utf-8"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for name, hard in (("lon", False), ("kho", True)):
        raw = json.dumps(big(hard), ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        # mtime=0 để cùng dữ liệu luôn cho cùng tệp, dễ thấy thay đổi thật khi xem lại
        (HERE / f"{name}.json.gz").write_bytes(gzip.compress(raw, 9, mtime=0))
        print(
            name, len(raw), "byte, nén còn", (HERE / f"{name}.json.gz").stat().st_size
        )
