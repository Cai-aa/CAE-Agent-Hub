"""Render one PeriPilot P1 run directory as a self-contained interactive HTML page.

Shows the damage and Uy fields (averaged through the thickness, on the x-y lattice) with a time slider, the
reaction force and crack tip histories from qoi.json, and the verification verdict from verify.json. Run
`peri result extract` and `peri result verify` on the run first.

    .venv/bin/python scripts/render_run_html.py <ws>/runs/<run_id> -o result.html [--frames 100]

Scope: P1 box runs (one block, points on a regular lattice), the profile the kernel compiles.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from netCDF4 import Dataset

from peripilot import exodus


def _grid(xs, ys, ix, iy, v):
    g = np.zeros(len(xs) * len(ys))
    c = np.zeros_like(g)
    k = iy * len(xs) + ix
    np.add.at(g, k, v)
    np.add.at(c, k, 1)
    return g / np.maximum(c, 1)


def collect(run: Path, frames: int) -> dict:
    with Dataset(str(run / "out.e")) as ds:
        x, y = (np.asarray(ds.variables[k][:]) for k in ("coordx", "coordy"))
        t = np.asarray(ds.variables["time_whole"][:])
        n = len(t)
        steps = sorted(set(np.linspace(0, n - 1, min(frames, n)).round().astype(int).tolist()))
        xs, ys = np.unique(np.round(x, 9)), np.unique(np.round(y, 9))
        ix, iy = np.searchsorted(xs, np.round(x, 9)), np.searchsorted(ys, np.round(y, 9))
        dmg, uy = [], []
        for k in steps:
            el = exodus.read_element(ds, k).get("Damage")
            d = np.concatenate(list(el.values())) if el else np.zeros(len(x))
            dmg.append(_grid(xs, ys, ix, iy, d))
            uy.append(_grid(xs, ys, ix, iy, exodus.read_nodal(ds, k).get("DisplacementY", np.zeros(len(x)))))
    uymax = float(max(np.abs(u).max() for u in uy)) or 1.0
    qoi = json.loads((run / "qoi.json").read_text())["qoi"] if (run / "qoi.json").exists() else {}
    ver = json.loads((run / "verify.json").read_text()) if (run / "verify.json").exists() else {}
    spec = json.loads((run / "spec.json").read_text())
    p = spec["protected"]
    val = lambda leaf: leaf.get("value") if isinstance(leaf, dict) else None
    g, mat = p["geometry"], p["material"]
    dims = "×".join(f"{val(g[k]) * 1e3:g}" for k in ("Lx", "Ly", "Lz") if val(g.get(k, {})) is not None)
    precrack = val(p.get("precrack", {}))
    loads = "; ".join(f"{l['value']['name']}: {l['value']['type']} {l['value']['dir']} = {l['value']['value']}"
                      for l in p.get("loading", []))
    rf = qoi.get("reaction_force", {})
    run_rec = json.loads((run / "run.json").read_text())
    return {
        "nx": len(xs), "ny": len(ys), "Lx": float(xs[-1] - xs[0]), "Ly": float(ys[-1] - ys[0]),
        "t": [float(t[k]) for k in steps], "tAll": t.tolist(), "uymax": uymax,
        "dmg": [np.round(a * 100).astype(int).tolist() for a in dmg],
        "uy": [np.round(a / uymax * 100).astype(int).tolist() for a in uy],
        "rf": [{"name": k, "y": v} for k, v in rf.get("N", {}).items()],
        "tip": qoi.get("crack_tip_history", {}).get("x_tip"),
        "init": qoi.get("crack_initiation_time", {}).get("value"),
        "dmgStats": qoi.get("damage_field"),
        "verdict": ver.get("verdict"), "rules": [[r["id"], r["status"]] for r in ver.get("results", [])],
        "spec": {"precrack": precrack},
        "title": f"{spec['spec_id']} r{spec['revision']} · run {run_rec['run_id']} · {run_rec['np']} rank(s)",
        "subtitle": (f"{dims} mm box · {len(x)} points · E = {val(mat['E']) / 1e9:g} GPa, ν = {val(mat['nu']):g}, "
                     f"G0 = {val(mat['G0']):g} J/m² · horizon {val(p['model']['horizon']) * 1e3:g} mm, "
                     f"s0 = {val(p['model']['s0']):.4g} · {loads}"),
    }


def main(argv=None) -> int:
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("run", type=Path, help="run directory containing out.e, spec.json, run.json")
    a.add_argument("-o", "--out", type=Path, default=None, help="output HTML (default: <run>/result.html)")
    a.add_argument("--frames", type=int, default=100, help="field frames to embed (default 100)")
    args = a.parse_args(argv)
    data = collect(args.run, args.frames)
    out = args.out or args.run / "result.html"
    out.write_text(TEMPLATE.replace("__RUN__", args.run.name).replace("__DATA__", json.dumps(data, separators=(",", ":"))))
    print(out)
    return 0


TEMPLATE = r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PeriPilot run __RUN__</title>
<style>
:root{--bg:#fbfbfa;--fg:#1d1d1f;--mut:#6b6b70;--line:#e4e4e2;--card:#fff;--a:#2f6fdf;--b:#d9822b;--ok:#1f8a4c}
@media(prefers-color-scheme:dark){:root{--bg:#161618;--fg:#ececee;--mut:#9a9aa2;--line:#2c2c30;--card:#1e1e21;--a:#6ea0ff;--b:#f0a35a;--ok:#4cc483}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 -apple-system,"Segoe UI","PingFang SC","Noto Sans CJK SC",sans-serif;padding:20px;max-width:1100px;margin:auto}
h1{font-size:19px;margin:0 0 2px}.sub{color:var(--mut);font-size:13px;margin-bottom:14px}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600;background:color-mix(in srgb,var(--ok) 15%,transparent);color:var(--ok);margin-left:6px;vertical-align:2px}
.grid{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:14px}@media(max-width:760px){.grid{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px}
.card h2{font-size:13px;margin:0 0 8px;color:var(--mut);font-weight:600;letter-spacing:.02em}
canvas{width:100%;display:block}.row{display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap}
button,.seg label{font:inherit;font-size:13px;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:7px;padding:4px 11px;cursor:pointer}
.seg{display:inline-flex}.seg input{display:none}.seg label{border-radius:0}.seg label:first-of-type{border-radius:7px 0 0 7px}.seg label:last-of-type{border-radius:0 7px 7px 0;margin-left:-1px}
.seg input:checked+label{background:var(--fg);color:var(--bg);border-color:var(--fg)}
input[type=range]{flex:1;min-width:120px;accent-color:var(--a)}.tnum{font-variant-numeric:tabular-nums;color:var(--mut);font-size:13px;min-width:110px;text-align:right}
.kv{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px}@media(max-width:760px){.kv{grid-template-columns:repeat(2,1fr)}}
.kv div{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px}.kv b{display:block;font-size:18px;font-variant-numeric:tabular-nums}.kv span{color:var(--mut);font-size:12px}
.rules{display:flex;flex-wrap:wrap;gap:6px}.rules span{font-size:12px;padding:2px 8px;border-radius:6px;border:1px solid var(--line)}.rules span.p{color:var(--ok)}
.legend{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--mut);margin-top:6px}.legend i{flex:1;height:8px;border-radius:4px}
.lg{font-size:12px;color:var(--mut)}.lg i{display:inline-block;width:10px;height:3px;border-radius:2px;margin:0 4px 2px 10px;vertical-align:middle}
</style></head><body>
<h1 id="h1"></h1>
<div class="sub" id="sub"></div>
<div class="kv" id="kv"></div>
<div class="grid">
 <div class="card"><h2 id="fieldTitle"></h2><canvas id="field"></canvas>
  <div class="legend"><span id="lo">0</span><i id="bar"></i><span id="hi">1</span></div>
  <div class="row"><button id="play">▶ Play</button><input type="range" id="sl" min="0" value="0"><span class="tnum" id="tl"></span></div>
  <div class="row"><div class="seg"><input type="radio" name="f" id="fd" checked><label for="fd">Damage</label><input type="radio" name="f" id="fu"><label for="fu">Displacement Uy</label></div></div>
 </div>
 <div style="display:grid;gap:14px">
  <div class="card"><h2>Reaction force vs time <span class="lg" id="rflg"></span></h2><canvas id="rf"></canvas></div>
  <div class="card"><h2>Crack tip x vs time</h2><canvas id="tip"></canvas></div>
  <div class="card"><h2>PeriPilot verification</h2><div class="rules" id="rules"></div></div>
 </div>
</div>
<script>
const D=__DATA__;
const $=id=>document.getElementById(id), css=v=>getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const fmt=(v,d=2)=>Number(v).toPrecision(d);
$('h1').innerHTML=`${D.title}<span class="badge" id="vd"></span>`;
$('vd').textContent=D.verdict||'not verified';if(D.verdict!=='accepted')$('vd').style.filter='grayscale(1)';
const S=D.spec;
$('sub').textContent=D.subtitle;
const kv=[[D.init!=null?`${(D.init*1e6).toFixed(2)} μs`:'–','crack initiation'],[`${(D.tAll.at(-1)*1e6).toFixed(1)} μs`,'simulated time'],[D.dmgStats?`${(D.dmgStats.final_fraction_above_threshold*100).toFixed(1)}%`:'–',`points with damage > ${D.dmgStats?D.dmgStats.threshold:''}`],[D.rf.length?`${Math.max(...D.rf.map(s=>Math.max(...s.y.map(Math.abs)))).toFixed(0)} N`:'–','peak |reaction force|']];
$('kv').innerHTML=kv.map(([a,b])=>`<div><b>${a}</b><span>${b}</span></div>`).join('');
const pal=['--a','--b'];$('rflg').innerHTML=D.rf.map((s,i)=>`<i style="background:var(${pal[i%2]})"></i>${s.name}`).join('');
$('rules').innerHTML=D.rules.map(([i,s])=>`<span class="${s==='PASS'?'p':''}">${i} ${s==='PASS'?'✓':s}</span>`).join('');
// colormaps
const cw=[[59,76,192],[98,130,234],[141,176,254],[184,208,249],[221,221,221],[245,196,173],[244,154,123],[222,96,77],[180,4,38]];
const inf=[[0,0,4],[40,11,84],[101,21,110],[159,42,99],[212,72,66],[245,125,21],[250,193,39],[252,255,164]];
const cm=(m,u)=>{u=Math.min(1,Math.max(0,u))*(m.length-1);const i=Math.min(m.length-2,Math.floor(u)),f=u-i;return m[i].map((c,k)=>Math.round(c+(m[i+1][k]-c)*f))};
let mode='d',k=0;
const fc=$('field'),fx=fc.getContext('2d'),img=document.createElement('canvas');img.width=D.nx;img.height=D.ny;const ix=img.getContext('2d'),id=ix.createImageData(D.nx,D.ny);
function setLegend(){const m=mode==='d'?inf:cw;$('bar').style.background=`linear-gradient(90deg,${m.map(c=>`rgb(${c})`).join(',')})`;
 $('lo').textContent=mode==='d'?'0':`-${(D.uymax*1e6).toFixed(2)} μm`;$('hi').textContent=mode==='d'?'1 (all bonds broken)':`+${(D.uymax*1e6).toFixed(2)} μm`;
 $('fieldTitle').textContent=mode==='d'?'Damage (averaged through thickness)':'Displacement Uy (averaged through thickness)'}
function drawField(){const w=fc.clientWidth,dpr=devicePixelRatio||1;fc.width=w*dpr;fc.height=w*dpr;
 const a=mode==='d'?D.dmg[k]:D.uy[k];
 for(let j=0;j<D.ny;j++)for(let i=0;i<D.nx;i++){const v=a[j*D.nx+i],c=mode==='d'?cm(inf,v/100):cm(cw,(v/100+1)/2),p=((D.ny-1-j)*D.nx+i)*4;id.data[p]=c[0];id.data[p+1]=c[1];id.data[p+2]=c[2];id.data[p+3]=255}
 ix.putImageData(id,0,0);fx.imageSmoothingEnabled=false;fx.drawImage(img,0,0,fc.width,fc.height);
 if(S.precrack){const L=S.precrack.length/(D.Lx+D.Lx/(D.nx-1)),yy=1-(S.precrack.y0+D.Lx/(D.nx-1)/2)/(D.Ly+D.Ly/(D.ny-1));
 fx.strokeStyle='#fff';fx.lineWidth=2*dpr;fx.setLineDash([5*dpr,4*dpr]);fx.beginPath();fx.moveTo(0,yy*fc.height);fx.lineTo(L*fc.width,yy*fc.height);fx.stroke();fx.setLineDash([]);}
 $('tl').textContent=`t = ${(D.t[k]*1e6).toFixed(2)} μs`;}
function chart(cv,series,ylab){const w=cv.clientWidth,h=Math.round(w*.42),dpr=devicePixelRatio||1;cv.width=w*dpr;cv.height=h*dpr;const c=cv.getContext('2d');c.scale(dpr,dpr);
 const pl=46,pr=24,pt=8,pb=24,X=D.tAll,xm=X.at(-1);let lo=Infinity,hi=-Infinity;series.forEach(s=>s.y.forEach(v=>{lo=Math.min(lo,v);hi=Math.max(hi,v)}));const pad=(hi-lo)*.06;lo-=pad;hi+=pad;
 const sx=v=>pl+v/xm*(w-pl-pr),sy=v=>pt+(hi-v)/(hi-lo)*(h-pt-pb);c.font='11px sans-serif';c.fillStyle=css('--mut');c.strokeStyle=css('--line');c.lineWidth=1;
 for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4,y=sy(v);c.beginPath();c.moveTo(pl,y);c.lineTo(w-pr,y);c.stroke();c.textAlign='right';c.fillText(ylab(v),pl-6,y+4)}
 c.textAlign='center';for(let i=0;i<=5;i++){const v=xm*i/5;c.fillText(`${(v*1e6).toFixed(0)} μs`,sx(v),h-6)}
 if(lo<0&&hi>0){c.strokeStyle=css('--mut');c.globalAlpha=.4;c.beginPath();c.moveTo(pl,sy(0));c.lineTo(w-pr,sy(0));c.stroke();c.globalAlpha=1}
 series.forEach(s=>{c.strokeStyle=s.c;c.lineWidth=1.8;c.beginPath();s.y.forEach((v,i)=>i?c.lineTo(sx(X[i]),sy(v)):c.moveTo(sx(X[i]),sy(v)));c.stroke()});
 const tx=sx(D.t[k]);c.strokeStyle=css('--fg');c.globalAlpha=.55;c.setLineDash([3,3]);c.beginPath();c.moveTo(tx,pt);c.lineTo(tx,h-pb);c.stroke();c.setLineDash([]);c.globalAlpha=1;
 const ii=X.findIndex(t=>t>=D.t[k]);series.forEach(s=>{c.fillStyle=s.c;c.beginPath();c.arc(tx,sy(s.y[ii]),3.5,0,7);c.fill()})}
function draw(){drawField();if(D.rf.length)chart($('rf'),D.rf.map((s,i)=>({y:s.y,c:css(pal[i%2])})),v=>v.toFixed(0)+' N');if(D.tip)chart($('tip'),[{y:D.tip.map(v=>v*1e3),c:css('--a')}],v=>v.toFixed(0)+' mm')}
const sl=$('sl');sl.max=D.t.length-1;sl.oninput=()=>{k=+sl.value;draw()};
let timer=null;$('play').onclick=()=>{if(timer){clearInterval(timer);timer=null;$('play').textContent='▶ Play';return}
 if(k>=D.t.length-1)k=0;$('play').textContent='❚❚ Pause';timer=setInterval(()=>{k++;sl.value=k;draw();if(k>=D.t.length-1){clearInterval(timer);timer=null;$('play').textContent='▶ Play'}},90)};
$('fd').onchange=()=>{mode='d';setLegend();draw()};$('fu').onchange=()=>{mode='u';setLegend();draw()};
k=D.t.length-1;sl.value=k;setLegend();draw();addEventListener('resize',draw);matchMedia('(prefers-color-scheme:dark)').addEventListener('change',draw);
</script></body></html>
'''

if __name__ == "__main__":
    raise SystemExit(main())
