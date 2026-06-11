"""Join multiple scored runs into one comparison table.

Usage:
  python -m tools.extraction_eval.compare --runs results/baseline_opus,results/agentic_opus \
                    [--out results/comparison.md]

Each run must already contain scorecard.json (run score.py first). Emits a
markdown comparison: overall + per-path (text/scan) row F1, value accuracy,
cells-correct, total cost and mean latency; plus a per-sitrep cost/latency
table.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from tools.extraction_eval import config as C


def load(run: str) -> dict:
    p = Path(run)
    if not p.is_absolute():
        p = C.HARNESS_ROOT / run
    sc = json.loads((p / "scorecard.json").read_text(encoding="utf-8"))
    sc["_dir"] = p
    return sc


def fmt(x, nd=3):
    return f"{x:.{nd}f}" if isinstance(x, (int, float)) else "—"


def label(sc: dict) -> str:
    bits = [str(sc.get("model") or "?")]
    if sc.get("mode") and sc["mode"] != "single":
        bits.append(sc["mode"])
    if sc.get("input_mode") and sc["input_mode"] != "hybrid":
        bits.append(sc["input_mode"])
    return " / ".join(bits) + f" ({sc['run']})"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True, help="comma-separated run dirs")
    ap.add_argument("--out", default=None, help="write markdown here too")
    args = ap.parse_args()

    cards = [load(r) for r in args.runs.split(",")]

    L = ["# Run comparison", ""]
    L.append("| run | sitreps | row P | row R | row F1 | value acc | cells correct | total $ | mean s/sitrep |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for sc in cards:
        o = sc["overall"]
        costs = [s.get("cost_usd") for s in sc["sitreps"].values()]
        secs = [s.get("seconds") for s in sc["sitreps"].values()]
        total_cost = sum(c for c in costs if c) if any(costs) else None
        mean_s = (sum(s for s in secs if s) / len([s for s in secs if s])
                  if any(secs) else None)
        rc = o["row_coverage"]
        L.append(f"| {label(sc)} | {o['sitreps']} | {fmt(rc['precision'])} "
                 f"| {fmt(rc['recall'])} | {fmt(rc['f1'])} "
                 f"| {fmt(o['value_exact_match'])} | {fmt(o['cells_correct_of_gold'])} "
                 f"| {fmt(total_cost, 2)} | {fmt(mean_s, 1)} |")

    for path in ("text", "scan"):
        L += ["", f"## {path}-path sitreps", "",
              "| run | sitreps | row F1 | value acc | cells correct |",
              "|---|---|---|---|---|"]
        for sc in cards:
            a = sc.get("by_path", {}).get(path)
            if not a:
                continue
            L.append(f"| {label(sc)} | {a['sitreps']} | {fmt(a['row_coverage']['f1'])} "
                     f"| {fmt(a['value_exact_match'])} | {fmt(a['cells_correct_of_gold'])} |")

    L += ["", "## Per-sitrep cost / latency", "",
          "| sitrep | " + " | ".join(f"{label(sc)} $ / s" for sc in cards) + " |",
          "|---|" + "|".join("---" for _ in cards) + "|"]
    all_keys = sorted({k for sc in cards for k in sc["sitreps"]})
    for k in all_keys:
        cells = []
        for sc in cards:
            s = sc["sitreps"].get(k)
            cells.append(f"{fmt(s.get('cost_usd'), 2)} / {fmt(s.get('seconds'), 0)}"
                         if s else "—")
        L.append(f"| {k} | " + " | ".join(cells) + " |")

    text = "\n".join(L) + "\n"
    print(text)
    if args.out:
        outp = Path(args.out)
        if not outp.is_absolute():
            outp = C.HARNESS_ROOT / args.out
        outp.write_text(text, encoding="utf-8")
        print(f"(written to {outp})")


if __name__ == "__main__":
    main()
