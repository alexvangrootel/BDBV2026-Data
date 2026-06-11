"""Error browser: render scored-run discrepancies to a filterable HTML page.

For each (metric, zone) cell, compares gold vs prediction and classifies:
  missing-row      gold has the cell, prediction lacks it
  spurious-row     prediction has the cell, gold lacks it
  value-mismatch   both present, values differ
  ND-vs-0          subclass of mismatch where one side is ND and the other 0
  name-resolution  spurious row whose zone name failed canonicalization

Each row carries the model's evidence snippet and, best-effort, an embedded
source image: for born-digital PDFs a 300-dpi band crop around the zone name
(located via pdfplumber text search); for scans the full page named in the
row's evidence (e.g. "p4 zone table ..."), at readable resolution. Images are
deduplicated and capped so the page stays loadable.

With multiple --runs, a cross-arm section lists cells where arms disagree.

All dynamic data is embedded via JSON with '</' escaped (no </script>
breakout); the page is fully self-contained (no CDN, plain JS).

Usage:
  python inspect.py --runs results/baseline_opus[,results/agentic_opus,...]
                    [--out results/baseline_opus/errors.html]
                    [--publish path/to/publish/dir]
"""

from __future__ import annotations

import argparse
import base64
import html as html_mod
import io
import json
import re
import subprocess
import tempfile
from collections import defaultdict
from pathlib import Path

from tools.extraction_eval import config as C
from tools.extraction_eval.score import Canonicalizer, load_tidy, norm_value

MAX_CROPS = 250
MAX_FULL_PAGES = 30
CROP_DPI = 300
PAGE_DPI = 110


def safe_json(obj) -> str:
    """JSON for embedding inside <script>: '</' cannot terminate the block."""
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def metric_family(metric: str) -> str:
    if metric.startswith("national_"):
        return "national"
    if "poe" in metric:
        return "poe"
    if metric in ("hospitalised", "in_bed_previous_day", "hosp_escaped",
                  "new_hosp_admissions", "new_hosp_detainees", "new_hosp_other"):
        return "hospitalisation"
    if "contact" in metric:
        return "contacts"
    return "cases_deaths"


# ---------------------------------------------------------------------------
# Image location (best effort)
# ---------------------------------------------------------------------------

class ImageBank:
    def __init__(self):
        self.images: dict[str, str] = {}   # key -> data URI
        self.crops = 0
        self.pages = 0
        self._plumber: dict[int, object] = {}

    def _open(self, n: int):
        if n not in self._plumber:
            import pdfplumber
            self._plumber[n] = pdfplumber.open(C.pdf_path(n))
        return self._plumber[n]

    def crop_for_nom(self, n: int, nom: str,
                     candidates: list[str] | None = None) -> str | None:
        """Band crop around the first text match of `nom` (born-digital only).

        `candidates` are alternate spellings (PDFs print variants like
        'Mongbwalu' for canonical 'Mongbalu').
        """
        if self.crops >= MAX_CROPS:
            return None
        names = [nom] + [c for c in (candidates or []) if c != nom]
        key = None
        try:
            pdf = self._open(n)
            for pi, page in enumerate(pdf.pages, 1):
                hits = None
                for cand in names:
                    hits = page.search(re.escape(cand), case=False)
                    if hits:
                        break
                if not hits:
                    continue
                h = hits[0]
                frac_top = max(0.0, h["top"] / page.height - 0.03)
                frac_bot = min(1.0, h["bottom"] / page.height + 0.03)
                key = f"crop:{n:03d}:{pi}:{frac_top:.2f}"
                if key in self.images:
                    return key
                png = render_page_band(C.pdf_path(n), pi, frac_top, frac_bot)
                self.images[key] = "data:image/png;base64," + \
                    base64.standard_b64encode(png).decode()
                self.crops += 1
                return key
        except Exception:
            return None
        return key

    def full_page(self, n: int, page: int) -> str | None:
        if self.pages >= MAX_FULL_PAGES:
            return None
        key = f"page:{n:03d}:{page}"
        if key in self.images:
            return key
        try:
            png = render_page(C.pdf_path(n), page, PAGE_DPI)
        except Exception:
            return None
        self.images[key] = "data:image/png;base64," + \
            base64.standard_b64encode(png).decode()
        self.pages += 1
        return key


def render_page(pdf: Path, page: int, dpi: int) -> bytes:
    with tempfile.TemporaryDirectory() as td:
        prefix = Path(td) / "p"
        subprocess.run(["pdftoppm", "-r", str(dpi), "-f", str(page), "-l",
                        str(page), "-png", str(pdf), str(prefix)],
                       check=True, capture_output=True)
        outs = sorted(Path(td).glob("p-*.png"))
        if not outs:
            raise ValueError("page out of range")
        return outs[0].read_bytes()


def render_page_band(pdf: Path, page: int, frac_top: float, frac_bot: float) -> bytes:
    from PIL import Image
    full = Image.open(io.BytesIO(render_page(pdf, page, CROP_DPI)))
    w, h = full.size
    crop = full.crop((0, int(frac_top * h), w, int(frac_bot * h)))
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    return buf.getvalue()


EVID_PAGE_RE = re.compile(r"\bp(?:age)?\s*\.?\s*(\d{1,2})\b", re.I)


# ---------------------------------------------------------------------------
# Discrepancy extraction
# ---------------------------------------------------------------------------

def run_label(run_dir: Path) -> str:
    meta_path = run_dir / "run_meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        bits = [str(meta.get("model", run_dir.name))]
        if meta.get("mode") and meta["mode"] != "single":
            bits.append(meta["mode"])
        if meta.get("input_mode") and meta["input_mode"] != "hybrid":
            bits.append(meta["input_mode"])
        return " / ".join(bits) + f" [{run_dir.name}]"
    return run_dir.name


def collect(run_dir: Path, canon: Canonicalizer, manifest: dict,
            bank: ImageBank) -> tuple[list[dict], dict]:
    """Returns (discrepancy rows, all-cells map for cross-arm view)."""
    rows: list[dict] = []
    cells: dict[tuple, str] = {}  # (sitrep, metric, nom) -> value
    sitreps = sorted(int(m.group(1)) for f in run_dir.glob("sitrep_*_pred.csv")
                     if (m := re.match(r"sitrep_(\d{3})_pred\.csv", f.name)))
    for n in sitreps:
        C.assert_dev_sitrep(n)
        info = manifest[n]
        report_date = info["report_date"]
        gold = {}
        for r in load_tidy(C.GOLD_DIR / f"sitrep_{n:03d}.csv"):
            gold[(r["metric"].strip(), canon.resolve(r["nom"]))] = norm_value(r["value"])
        pred, evidence, raw_nom = {}, {}, {}
        for r in load_tidy(run_dir / f"sitrep_{n:03d}_pred.csv"):
            if r.get("date", "").strip() != report_date:
                continue
            nom = canon.resolve(r["nom"])
            k = (r["metric"].strip(), nom)
            pred[k] = norm_value(r["value"])
            evidence[k] = (r.get("evidence") or "").strip()
            raw_nom[k] = r["nom"].strip()
        unresolved = set(canon.unresolved)

        for k in sorted(set(gold) | set(pred)):
            metric, nom = k
            cells[(n, metric, nom)] = pred.get(k, "<absent>")
            g, p = gold.get(k), pred.get(k)
            if g == p:
                continue
            if p is None:
                cls = "missing-row"
            elif g is None:
                cls = ("name-resolution"
                       if raw_nom.get(k, "") in unresolved else "spurious-row")
            elif {g, p} == {"ND", "0"}:
                cls = "ND-vs-0"
            else:
                cls = "value-mismatch"
            ev = evidence.get(k, "")
            img = None
            if info["text_extractable"] and nom != "DRC":  # banner is graphical
                cands = [raw_nom[k]] if k in raw_nom else []
                cands += [a for a, c in canon.alias.items() if c == nom]
                img = bank.crop_for_nom(n, nom, cands)
            else:
                m = EVID_PAGE_RE.search(ev)
                if m and 1 <= int(m.group(1)) <= info["pages"]:
                    img = bank.full_page(n, int(m.group(1)))
            rows.append({
                "sitrep": f"{n:03d}", "metric": metric,
                "family": metric_family(metric), "nom": nom,
                "gold": g if g is not None else "<absent>",
                "pred": p if p is not None else "<absent>",
                "cls": cls, "evidence": ev, "img": img,
            })
    return rows, cells


# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

PAGE_TMPL = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
 body{font:14px/1.45 system-ui,sans-serif;margin:0;background:#f6f5f2;color:#222}
 header{background:#1f2937;color:#eee;padding:14px 22px}
 header h1{margin:0;font-size:18px} header p{margin:4px 0 0;color:#9ca3af;font-size:12px}
 .bar{display:flex;gap:10px;flex-wrap:wrap;padding:10px 22px;background:#fff;
      border-bottom:1px solid #ddd;position:sticky;top:0;z-index:5;align-items:center}
 .bar label{font-size:12px;color:#555}
 select{font:13px system-ui;padding:3px}
 .count{margin-left:auto;font-size:12px;color:#666}
 main{padding:10px 22px 60px}
 table{border-collapse:collapse;width:100%;background:#fff}
 th,td{border:1px solid #e2e0db;padding:5px 8px;text-align:left;vertical-align:top;font-size:13px}
 th{background:#efece6;position:sticky;top:52px}
 td.v{font-family:ui-monospace,monospace}
 .cls{font-size:11px;padding:1px 7px;border-radius:9px;white-space:nowrap;color:#fff}
 .cls-missing-row{background:#b45309}.cls-spurious-row{background:#7c3aed}
 .cls-value-mismatch{background:#dc2626}.cls-ND-vs-0{background:#0e7490}
 .cls-name-resolution{background:#65a30d}
 .ev{color:#555;font-size:12px;max-width:340px}
 .imgbtn{cursor:pointer;color:#2563eb;font-size:12px;background:none;border:none;padding:0}
 .imgrow td{background:#fafaf7}
 .imgrow img{max-width:100%;border:1px solid #ccc}
 h2{margin:28px 0 8px;font-size:16px}
 .arm{font-size:11px;color:#444;background:#e5e7eb;border-radius:8px;padding:1px 6px;white-space:nowrap}
 .note{font-size:12px;color:#666;margin:6px 0}
</style></head><body>
<header><h1>__TITLE__</h1><p>__SUBTITLE__</p></header>
<div class="bar">
 <label>arm <select id="f-arm"><option value="">all</option></select></label>
 <label>sitrep <select id="f-sitrep"><option value="">all</option></select></label>
 <label>metric family <select id="f-family"><option value="">all</option></select></label>
 <label>error class <select id="f-cls"><option value="">all</option></select></label>
 <span class="count" id="count"></span>
</div>
<main>
<table id="tbl"><thead><tr>
<th>arm</th><th>sitrep</th><th>metric</th><th>nom</th><th>gold</th><th>pred</th>
<th>class</th><th>evidence</th><th>src</th></tr></thead><tbody></tbody></table>
__CROSSARM__
<p class="note">Images are best-effort source locations (band crop around the
zone name for born-digital PDFs at 300&nbsp;dpi; the evidence-cited page for
scans). Caps: __CAPS__. Generated by inspect.py; evidence column verbatim
from model output.</p>
</main>
<script>
var DATA=__DATA__;
var IMAGES=__IMAGES__;
var CROSS=__CROSS__;
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
function fill(sel,vals){var s=document.getElementById(sel);vals.forEach(function(v){
  var o=document.createElement('option');o.value=v;o.textContent=v;s.appendChild(o);});}
function uniq(k){var m={};DATA.forEach(function(r){m[r[k]]=1;});return Object.keys(m).sort();}
fill('f-arm',uniq('arm'));fill('f-sitrep',uniq('sitrep'));
fill('f-family',uniq('family'));fill('f-cls',uniq('cls'));
function render(){
 var fa=document.getElementById('f-arm').value,fs=document.getElementById('f-sitrep').value,
     ff=document.getElementById('f-family').value,fc=document.getElementById('f-cls').value;
 var tb=document.querySelector('#tbl tbody');tb.innerHTML='';
 var shown=0;
 DATA.forEach(function(r,i){
  if((fa&&r.arm!==fa)||(fs&&r.sitrep!==fs)||(ff&&r.family!==ff)||(fc&&r.cls!==fc))return;
  shown++;
  var tr=document.createElement('tr');
  tr.innerHTML='<td><span class="arm">'+esc(r.arm)+'</span></td><td>'+esc(r.sitrep)+
   '</td><td>'+esc(r.metric)+'</td><td>'+esc(r.nom)+'</td><td class="v">'+esc(r.gold)+
   '</td><td class="v">'+esc(r.pred)+'</td><td><span class="cls cls-'+esc(r.cls)+'">'+
   esc(r.cls)+'</span></td><td class="ev">'+esc(r.evidence)+'</td><td>'+
   (r.img&&IMAGES[r.img]?'<button class="imgbtn" data-i="'+i+'">show</button>':'—')+'</td>';
  tb.appendChild(tr);
 });
 document.getElementById('count').textContent=shown+' / '+DATA.length+' discrepancies';
}
document.querySelectorAll('.bar select').forEach(function(s){s.addEventListener('change',render);});
document.addEventListener('click',function(e){
 if(!e.target.classList.contains('imgbtn'))return;
 var tr=e.target.closest('tr');
 if(tr.nextSibling&&tr.nextSibling.classList&&tr.nextSibling.classList.contains('imgrow')){
   tr.nextSibling.remove();e.target.textContent='show';return;}
 var r=DATA[+e.target.dataset.i];
 var row=document.createElement('tr');row.className='imgrow';
 var td=document.createElement('td');td.colSpan=9;
 var img=document.createElement('img');
 var src=IMAGES[r.img];
 if(typeof src==='string'&&src.indexOf('data:image/png;base64,')===0){img.src=src;}
 img.alt='source';td.appendChild(img);row.appendChild(td);
 tr.parentNode.insertBefore(row,tr.nextSibling);e.target.textContent='hide';
});
if(CROSS.length){
 var ct=document.querySelector('#crosstbl tbody');
 CROSS.forEach(function(r){
  var tr=document.createElement('tr');
  tr.innerHTML='<td>'+esc(r.sitrep)+'</td><td>'+esc(r.metric)+'</td><td>'+esc(r.nom)+
   '</td><td class="v">'+esc(r.gold)+'</td>'+r.vals.map(function(v){
     return '<td class="v">'+esc(v)+'</td>';}).join('');
  ct.appendChild(tr);
 });
}
render();
</script></body></html>
"""

CROSS_TMPL = """<h2>Cross-arm disagreements</h2>
<p class="note">Cells where at least two arms produced different values
(gold shown for reference).</p>
<table id="crosstbl"><thead><tr><th>sitrep</th><th>metric</th><th>nom</th>
<th>gold</th>__ARMS__</tr></thead><tbody></tbody></table>"""


def build_html(title: str, subtitle: str, rows: list[dict],
               images: dict[str, str], cross: list[dict],
               arm_names: list[str]) -> str:
    cross_html = ""
    if cross:
        cross_html = CROSS_TMPL.replace(
            "__ARMS__", "".join(f"<th>{html_mod.escape(a)}</th>" for a in arm_names))
    return (PAGE_TMPL
            .replace("__TITLE__", html_mod.escape(title))
            .replace("__SUBTITLE__", html_mod.escape(subtitle))
            .replace("__CROSSARM__", cross_html)
            .replace("__CAPS__", f"{MAX_CROPS} crops / {MAX_FULL_PAGES} full pages")
            .replace("__DATA__", safe_json(rows))
            .replace("__IMAGES__", safe_json(images))
            .replace("__CROSS__", safe_json(cross)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True,
                    help="comma-separated scored run dirs (first = primary)")
    ap.add_argument("--out", default=None,
                    help="output html (default <first run>/errors.html)")
    ap.add_argument("--publish", default=None,
                    help="also copy into this directory (plus index.html)")
    args = ap.parse_args()

    manifest = {int(k): v for k, v in
                json.loads(C.MANIFEST_PATH.read_text(encoding="utf-8")).items()}
    run_dirs = []
    for r in args.runs.split(","):
        p = Path(r)
        run_dirs.append(p if p.is_absolute() else C.HARNESS_ROOT / r)

    bank = ImageBank()
    all_rows: list[dict] = []
    arm_cells: dict[str, dict] = {}
    arm_names: list[str] = []
    for rd in run_dirs:
        canon = Canonicalizer()
        label = run_label(rd)
        arm_names.append(label)
        rows, cells = collect(rd, canon, manifest, bank)
        for r in rows:
            r["arm"] = label
        all_rows.extend(rows)
        arm_cells[label] = cells

    cross: list[dict] = []
    if len(run_dirs) > 1:
        canon = Canonicalizer()
        gold_all: dict[tuple, str] = {}
        for f in sorted(C.GOLD_DIR.glob("sitrep_*.csv")):
            n = int(re.search(r"(\d{3})", f.name).group(1))
            for r in load_tidy(f):
                gold_all[(n, r["metric"].strip(), canon.resolve(r["nom"]))] = \
                    norm_value(r["value"])
        keys = sorted(set().union(*(c.keys() for c in arm_cells.values())))
        for key in keys:
            vals = [arm_cells[a].get(key, "<not run>") for a in arm_names]
            ran = [v for v in vals if v != "<not run>"]
            if len(set(ran)) > 1:
                n, metric, nom = key
                cross.append({"sitrep": f"{n:03d}", "metric": metric, "nom": nom,
                              "gold": gold_all.get(key, "<absent>"), "vals": vals})

    title = "Sitrep extraction — error browser"
    subtitle = (f"arms: {', '.join(arm_names)} · dev sitreps only "
                f"(holdout 016–025 sealed) · {len(all_rows)} discrepancies")
    page = build_html(title, subtitle, all_rows, bank.images, cross, arm_names)

    out = Path(args.out) if args.out else run_dirs[0] / "errors.html"
    if not out.is_absolute():
        out = C.HARNESS_ROOT / out
    out.write_text(page, encoding="utf-8")
    print(f"wrote {out} ({len(page) // 1024} KiB, {len(all_rows)} rows, "
          f"{len(bank.images)} images, {len(cross)} cross-arm cells)")

    if args.publish:
        pub = Path(args.publish)
        pub.mkdir(parents=True, exist_ok=True)
        target = pub / "errors.html"
        target.write_text(page, encoding="utf-8")
        index = pub / "index.html"
        index.write_text(
            "<!DOCTYPE html><meta charset='utf-8'><title>eval error reports"
            "</title><h1>Sitrep extraction — error reports</h1><ul>"
            "<li><a href='errors.html'>latest error browser</a> — "
            + html_mod.escape(", ".join(arm_names)) + "</li></ul>\n",
            encoding="utf-8")
        print(f"published to {target}")


if __name__ == "__main__":
    main()
