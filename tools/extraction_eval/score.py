"""Score a run: predicted tidy CSVs vs gold slices.

Pipeline per sitrep:
  1. Load eval/gold/sitrep_NNN.csv and results/<run>/sitrep_NNN_pred.csv.
  2. Canonicalize predicted `nom` (aliases.csv + EXTRA_ALIASES + normalized /
     fuzzy match against the canonical zone set). DRC and the non-geographic
     labels (Sans Fiche, NA) pass through.
  3. Drop predicted rows whose date != the sitrep report date (counted as
     `off_date_rows`).
  4. Per metric: compare key sets {nom} -> row precision / recall / F1
     (zone coverage), and exact value-match rate on the intersection.
     ND semantics: values compare as normalized strings, so gold ND matches
     only predicted ND -- never 0.
  5. Aggregate micro-averages per sitrep and overall.

Outputs: results/<run>/scorecard.json and scorecard.md.

Usage:  python -m tools.extraction_eval.score --run results/<run> [--sitreps 1,8]
"""

from __future__ import annotations

import argparse
import csv
import difflib
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from tools.extraction_eval import config as C


# ---------------------------------------------------------------------------
# Canonicalization
# ---------------------------------------------------------------------------

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[\s\-_']+", "", s).lower()


class Canonicalizer:
    def __init__(self):
        self.alias: dict[str, str] = {}
        with open(C.ALIASES_CSV, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                self.alias[row["observed_name"].strip()] = row["canonical_nom"].strip()
        self.alias.update(C.EXTRA_ALIASES)
        # Canonical set = alias targets + alias-resolved noms from the dev gold
        # slices. (The gold CSVs themselves contain raw PDF spellings for
        # recent sitreps -- process.R lags appends -- so gold noms must be
        # passed through the alias map before joining the canonical set.)
        self.canon: set[str] = set(self.alias.values())
        for f in sorted(C.GOLD_DIR.glob("sitrep_*.csv")):
            with open(f, newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    nom = row["nom"].strip()
                    self.canon.add(self.alias.get(nom, nom))
        self.canon -= set(self.alias)  # an alias key must never be canonical
        self._norm_map = {_norm(c): c for c in self.canon}
        # case/accent-insensitive alias lookup (PDF tables shout: 'MUNGWALU')
        self._norm_alias = {_norm(k): v for k, v in self.alias.items()}
        self.unresolved: dict[str, int] = defaultdict(int)

    def resolve(self, name: str) -> str:
        name = name.strip()
        if name in C.NON_GEOGRAPHIC_NOMS or name == C.NATIONAL_ROLLUP_NOM:
            return name
        if name in self.alias:  # alias lookup BEFORE canon membership
            return self.alias[name]
        if name in self.canon:
            return name
        n = _norm(name)
        if n in self._norm_map:
            return self._norm_map[n]
        if n in self._norm_alias:
            return self._norm_alias[n]
        close = difflib.get_close_matches(n, list(self._norm_map), n=1, cutoff=0.8)
        if close:
            return self._norm_map[close[0]]
        self.unresolved[name] += 1
        return name


def norm_value(v: str) -> str:
    v = v.strip()
    if v.upper() == "ND":
        return "ND"
    cleaned = v.replace(",", "").replace(" ", "").replace(" ", "")
    try:
        f = float(cleaned)
        return str(int(f)) if f == int(f) else str(f)
    except ValueError:
        return v


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load_tidy(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh)
                if r.get("metric") and r.get("nom") and r.get("value") is not None]


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f, 4)}


def score_sitrep(n: int, run_dir: Path, canon: Canonicalizer, report_date: str) -> dict:
    gold_rows = load_tidy(C.GOLD_DIR / f"sitrep_{n:03d}.csv")
    pred_rows = load_tidy(run_dir / f"sitrep_{n:03d}_pred.csv")

    # Gold noms are canonicalized too: the processed CSVs keep raw PDF
    # spellings until process.R is re-run upstream.
    gold: dict[str, dict[str, str]] = defaultdict(dict)  # metric -> nom -> value
    for r in gold_rows:
        gold[r["metric"]][canon.resolve(r["nom"])] = norm_value(r["value"])

    off_date = 0
    dup = 0
    with_evidence = 0
    scored_rows = 0
    pred: dict[str, dict[str, str]] = defaultdict(dict)
    for r in pred_rows:
        if r.get("date", "").strip() != report_date:
            off_date += 1
            continue
        nom = canon.resolve(r["nom"])
        metric = r["metric"].strip()
        if nom in pred[metric]:
            dup += 1
        pred[metric][nom] = norm_value(r["value"])
        scored_rows += 1
        if (r.get("evidence") or "").strip():
            with_evidence += 1

    per_metric = {}
    tot = {"tp": 0, "fp": 0, "fn": 0, "val_ok": 0}
    for metric in sorted(set(gold) | set(pred)):
        g, p = gold.get(metric, {}), pred.get(metric, {})
        inter = set(g) & set(p)
        tp, fp, fn = len(inter), len(set(p) - set(g)), len(set(g) - set(p))
        val_ok = sum(1 for k in inter if g[k] == p[k])
        per_metric[metric] = {
            **prf(tp, fp, fn),
            "gold_rows": len(g), "pred_rows": len(p),
            "value_exact_match": round(val_ok / tp, 4) if tp else None,
            "value_errors": sorted(
                f"{k}: gold={g[k]} pred={p[k]}" for k in inter if g[k] != p[k]
            ),
        }
        tot["tp"] += tp; tot["fp"] += fp; tot["fn"] += fn; tot["val_ok"] += val_ok

    return {
        "report_date": report_date,
        "gold_rows": len(gold_rows),
        "pred_rows_scored": sum(len(v) for v in pred.values()),
        "off_date_rows": off_date,
        "duplicate_rows": dup,
        "row_coverage": prf(tot["tp"], tot["fp"], tot["fn"]),
        "value_exact_match": round(tot["val_ok"] / tot["tp"], 4) if tot["tp"] else None,
        "cells_correct_of_gold": round(tot["val_ok"] / len(gold_rows), 4) if gold_rows else None,
        # evidence column is ignored for value scoring; coverage is reported
        # for the human-reviewer workflow (fraction of scored rows carrying
        # non-empty provenance).
        "evidence_coverage": round(with_evidence / scored_rows, 4) if scored_rows else None,
        "scored_rows_with_evidence": with_evidence,
        "totals": tot,
        "per_metric": per_metric,
    }


def render_md(score: dict) -> str:
    L = [f"# Scorecard — {score['run']}", "",
         f"Model: `{score.get('model', '?')}` · mode: {score.get('mode') or '?'} "
         f"· input: {score.get('input_mode') or '?'}", "",
         "| sitrep | path | date | gold | pred | row P | row R | row F1 | value acc | cells correct/gold | evid % | off-date | s | $ |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for k, s in score["sitreps"].items():
        rc = s["row_coverage"]
        ev = s.get("evidence_coverage")
        L.append(
            f"| {k} | {s.get('path', '?')} | {s['report_date']} | {s['gold_rows']} | {s['pred_rows_scored']} "
            f"| {rc['precision']:.2f} | {rc['recall']:.2f} | {rc['f1']:.2f} "
            f"| {s['value_exact_match'] if s['value_exact_match'] is not None else '—'} "
            f"| {s['cells_correct_of_gold'] if s['cells_correct_of_gold'] is not None else '—'} "
            f"| {f'{ev:.0%}' if ev is not None else '—'} "
            f"| {s['off_date_rows']} | {s.get('seconds') or '—'} | {s.get('cost_usd') or '—'} |")
    o = score["overall"]
    L += ["",
          f"**Overall**: row P={o['row_coverage']['precision']:.3f} "
          f"R={o['row_coverage']['recall']:.3f} F1={o['row_coverage']['f1']:.3f}; "
          f"value exact-match on matched rows={o['value_exact_match']}; "
          f"gold cells fully correct={o['cells_correct_of_gold']}; "
          f"evidence coverage={o.get('evidence_coverage')}", ""]
    for path, a in score.get("by_path", {}).items():
        L.append(f"- **{path}-path** ({a['sitreps']} sitreps): row F1="
                 f"{a['row_coverage']['f1']:.3f}, value acc={a['value_exact_match']}, "
                 f"cells correct={a['cells_correct_of_gold']}")
    L.append("")
    if score["unresolved_names"]:
        L += ["Unresolved zone names (kept verbatim, scored as-is):",
              ""] + [f"- `{k}` ×{v}" for k, v in score["unresolved_names"].items()] + [""]
    L.append("Per-metric detail in `scorecard.json`.")
    return "\n".join(L) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="results/<run> directory")
    ap.add_argument("--sitreps", help="restrict to these sitreps (default: all preds in run dir)")
    args = ap.parse_args()

    run_dir = Path(args.run)
    if not run_dir.is_absolute():
        run_dir = C.HARNESS_ROOT / args.run
    manifest = {int(k): v for k, v in
                json.loads(C.MANIFEST_PATH.read_text(encoding="utf-8")).items()}

    if args.sitreps:
        sitreps = [int(s) for s in args.sitreps.split(",")]
    else:
        sitreps = sorted(int(m.group(1)) for f in run_dir.glob("sitrep_*_pred.csv")
                         if (m := re.match(r"sitrep_(\d{3})_pred\.csv", f.name)))
    for n in sitreps:
        C.assert_dev_sitrep(n)

    canon = Canonicalizer()
    meta = {}
    meta_path = run_dir / "run_meta.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))

    def finalize(a: dict) -> dict:
        return {
            "row_coverage": prf(a["tp"], a["fp"], a["fn"]),
            "value_exact_match": round(a["val_ok"] / a["tp"], 4) if a["tp"] else None,
            "cells_correct_of_gold": round(a["val_ok"] / a["gold"], 4) if a["gold"] else None,
            "evidence_coverage": round(a["evid"] / a["scored"], 4) if a["scored"] else None,
            "sitreps": a["n"],
        }

    per_sitrep = {}
    aggs = {k: {"tp": 0, "fp": 0, "fn": 0, "val_ok": 0, "gold": 0, "n": 0,
                "evid": 0, "scored": 0}
            for k in ("all", "text", "scan")}
    for n in sitreps:
        s = score_sitrep(n, run_dir, canon, manifest[n]["report_date"])
        s["path"] = "text" if manifest[n]["text_extractable"] else "scan"
        sm = meta.get("sitreps", {}).get(f"{n:03d}", {})
        s["seconds"] = sm.get("seconds")
        s["cost_usd"] = sm.get("usage", {}).get("cost_usd")
        per_sitrep[f"{n:03d}"] = s
        t = s["totals"]
        for key in ("all", s["path"]):
            a = aggs[key]
            a["tp"] += t["tp"]; a["fp"] += t["fp"]; a["fn"] += t["fn"]
            a["val_ok"] += t["val_ok"]; a["gold"] += s["gold_rows"]; a["n"] += 1
            a["evid"] += s["scored_rows_with_evidence"]
            a["scored"] += s["pred_rows_scored"]

    scorecard = {
        "run": run_dir.name,
        "model": meta.get("model"),
        "mode": meta.get("mode"),
        "input_mode": meta.get("input_mode"),
        "sitreps": per_sitrep,
        "overall": finalize(aggs["all"]),
        "by_path": {k: finalize(aggs[k]) for k in ("text", "scan") if aggs[k]["n"]},
        "unresolved_names": dict(canon.unresolved),
    }
    (run_dir / "scorecard.json").write_text(json.dumps(scorecard, indent=2) + "\n",
                                            encoding="utf-8")
    (run_dir / "scorecard.md").write_text(render_md(scorecard), encoding="utf-8")
    print((run_dir / "scorecard.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
