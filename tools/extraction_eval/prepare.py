"""Prepare the dev evaluation set.

Steps:
  1. Hydrate dev sitrep PDFs (001-015 only) via `git lfs pull` with EXPLICIT
     per-file --include filters. Never touches sitreps >= 016 (sealed holdout).
  2. Probe each PDF: text yield (pdftotext), page count (pdfinfo), report date
     ("Date de rapportage" header where text is extractable).
  3. Derive the sitrep -> report-date mapping (see derive_dates() docstring)
     and write dev_manifest.json.
  4. Slice the 30 gold CSVs into per-sitrep ground-truth files:
     eval/gold/sitrep_NNN.csv  (tidy: metric,nom,date,value).
  5. Assemble prompt/system_prompt.md from the digitisation-protocol README
     (verbatim) + prompt/output_format.md + the sitrep-015 digitisation report
     (the ONLY few-shot report allowed).

Usage:  python -m tools.extraction_eval.prepare [--skip-lfs]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

from tools.extraction_eval import config as C

FRENCH_MONTHS = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4,
    "mai": 5, "juin": 6, "juillet": 7, "aout": 8, "août": 8,
    "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
}

DATE_RE = re.compile(r"Date\s+de\s+rapportage\s+(\d{1,2})\s+([A-Za-zéûôî]+)\s+(\d{4})", re.I)


def run(cmd: list[str], cwd: Path | None = None) -> str:
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {res.stderr.strip()}")
    return res.stdout


def is_hydrated(p: Path) -> bool:
    return p.exists() and p.stat().st_size > C.LFS_POINTER_MAX_BYTES


def hydrate_dev_pdfs() -> None:
    """git lfs pull with explicit includes for dev sitreps only."""
    missing = [n for n in C.DEV_SITREPS if not is_hydrated(C.pdf_path(n))]
    if not missing:
        print("All dev PDFs already hydrated.")
        return
    includes = []
    for n in missing:
        C.assert_dev_sitrep(n)  # belt and braces
        rel = C.pdf_path(n).relative_to(C.BDBV_REPO)
        includes.append(str(rel))
    # Final guard: no include pattern may reference a holdout sitrep.
    for inc in includes:
        m = re.search(r"SitRep_MVE_(\d{3})", inc)
        assert m and int(m.group(1)) <= C.HOLDOUT_AFTER_SITREP, f"holdout leak: {inc}"
    print(f"Hydrating {len(includes)} PDFs via git lfs pull (explicit includes)...")
    run(["git", "lfs", "pull", f"--include={','.join(includes)}"], cwd=C.BDBV_REPO)
    still = [n for n in missing if not is_hydrated(C.pdf_path(n))]
    if still:
        raise SystemExit(f"Failed to hydrate sitreps: {still}")


def pdf_text(p: Path) -> str:
    return run(["pdftotext", "-layout", str(p), "-"])


def pdf_pages(p: Path) -> int:
    out = run(["pdfinfo", str(p)])
    m = re.search(r"Pages:\s+(\d+)", out)
    return int(m.group(1)) if m else 0


def parse_text_date(text: str) -> dt.date | None:
    m = DATE_RE.search(text)
    if not m:
        return None
    day, month_name, year = int(m.group(1)), m.group(2).lower(), int(m.group(3))
    month = FRENCH_MONTHS.get(month_name)
    return dt.date(year, month, day) if month else None


def gold_dates() -> set[dt.date]:
    """All distinct dates present in the gold CSVs, dev range only (<= holdout)."""
    dates: set[dt.date] = set()
    for f in sorted(C.PROCESSED_DIR.glob("insp_sitrep__*__daily.csv")):
        with open(f, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                try:
                    d = dt.date.fromisoformat(row["date"].strip())
                except ValueError:
                    continue  # ignore malformed dates (one typo exists in gold)
                if d <= C.HOLDOUT_AFTER_DATE:
                    dates.add(d)
    return dates


def derive_dates(text_dates: dict[int, dt.date | None]) -> dict[int, dict]:
    """Derive sitrep -> report date.

    Method (documented in README):
      * Sitreps 001 and 002 have text-extractable "Date de rapportage" headers
        (2026-05-14 and 2026-05-17); used directly.
      * Sitreps 004-015 form a contiguous daily run. Each text anchor n with
        date d implies the run offset d - n days. We take the MAJORITY offset
        across anchors (PDF 004 prints "19 mai" but four other anchors -- 005,
        006, 012v2, 013, 015 -- agree on an offset that puts 004 on 2026-05-18,
        which is also confirmed by the gold banner totals: national cumulative
        confirmed = 33 on 05-18 matches sitrep 004's banner, 51 on 05-19
        matches sitrep 005's).
      * Scan PDFs (007-011, 014) are interpolated from the majority offset.
      * Every derived date must exist in the gold CSV date set and the
        sequence must be strictly increasing.
    """
    out: dict[int, dict] = {}
    # Direct anchors for the pre-gap sitreps.
    for n in (1, 2):
        d = text_dates.get(n)
        if d is None:
            raise SystemExit(f"sitrep {n:03d}: expected text-extractable report date")
        out[n] = {"report_date": d, "date_source": "pdf_text"}

    # Majority offset over the contiguous 004-015 run.
    run_sitreps = [n for n in C.DEV_SITREPS if n >= 4]
    offsets = Counter()
    for n in run_sitreps:
        d = text_dates.get(n)
        if d is not None:
            offsets[d - dt.timedelta(days=n)] += 1
    if not offsets:
        raise SystemExit("No text anchors in the 004-015 run; cannot derive dates")
    offset, votes = offsets.most_common(1)[0]
    for n in run_sitreps:
        derived = offset + dt.timedelta(days=n)
        td = text_dates.get(n)
        entry = {"report_date": derived}
        if td == derived:
            entry["date_source"] = "pdf_text"
        elif td is not None:
            entry["date_source"] = "majority_offset_override"
            entry["pdf_text_date"] = td.isoformat()
            entry["note"] = (
                "PDF header disagrees with the majority-offset chain; gold banner "
                "values confirm the derived date."
            )
        else:
            entry["date_source"] = "interpolated"
        out[n] = entry

    # Validation.
    gd = gold_dates()
    prev = None
    for n in sorted(out):
        d = out[n]["report_date"]
        if d not in gd:
            raise SystemExit(f"sitrep {n:03d}: derived date {d} not present in gold CSVs")
        if prev is not None and d <= prev:
            raise SystemExit(f"sitrep {n:03d}: dates not strictly increasing")
        prev = d
    anchor_total = sum(offsets.values())
    print(f"Date derivation: majority offset won {votes}/{anchor_total} anchors.")
    return out


def metric_files() -> dict[str, Path]:
    """metric token -> processed CSV path (metric = filename token)."""
    out = {}
    for f in sorted(C.PROCESSED_DIR.glob("insp_sitrep__*__daily.csv")):
        m = re.fullmatch(r"insp_sitrep__(.+)__daily\.csv", f.name)
        out[m.group(1)] = f
    return out


def write_gold_slices(manifest: dict[int, dict]) -> dict[int, int]:
    """Per-sitrep tidy gold slices. Only rows dated <= HOLDOUT_AFTER_DATE ever
    leave this function."""
    counts = {}
    metrics = metric_files()
    for n, info in manifest.items():
        date = info["report_date"]
        assert date <= C.HOLDOUT_AFTER_DATE
        rows = []
        for metric, path in metrics.items():
            with open(path, newline="", encoding="utf-8") as fh:
                reader = csv.reader(fh)
                header = next(reader)
                # files are nom,date,<value-col>; value col name can differ
                # from the metric token (e.g. new_all_admissions) -- we key on
                # the metric token everywhere.
                for r in reader:
                    if len(r) >= 3 and r[1].strip() == date.isoformat():
                        rows.append((metric, r[0].strip(), r[1].strip(), r[2].strip()))
        rows.sort()
        outp = C.GOLD_DIR / f"sitrep_{n:03d}.csv"
        with open(outp, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["metric", "nom", "date", "value"])
            w.writerows(rows)
        counts[n] = len(rows)
    return counts


def assemble_system_prompt() -> None:
    protocol = C.PROTOCOL_README.read_text(encoding="utf-8")
    output_format = C.OUTPUT_FORMAT_PATH.read_text(encoding="utf-8")
    report15 = C.REPORT_015.read_text(encoding="utf-8")
    prompt = f"""You are replicating the manual digitisation step performed by the
Oxford/INRB team on INSP Ebola situation-report PDFs (SitRep MVE, DRC 2026
BDBV outbreak). You will be given one sitrep (extracted text when available,
plus page images) together with the current state of the processed CSVs
before this sitrep. Your job is to produce exactly the rows a careful human
digitiser would append for this sitrep's report date, following the protocol
below to the letter.

==============================================================================
PART 1 -- THE DIGITISATION PROTOCOL (verbatim from data/insp_sitrep/README.md)
==============================================================================

{protocol}

==============================================================================
PART 2 -- OUTPUT FORMAT (harness contract)
==============================================================================

{output_format}

==============================================================================
PART 3 -- WORKED EXAMPLE OF JUDGMENT LOGGING (SitRep 015 digitisation report,
written by the human digitisers; the only report you are shown)
==============================================================================

{report15}
"""
    C.SYSTEM_PROMPT_PATH.write_text(prompt, encoding="utf-8")
    print(f"Wrote {C.SYSTEM_PROMPT_PATH} ({len(prompt)} chars)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-lfs", action="store_true", help="skip git lfs pull")
    args = ap.parse_args()

    if not args.skip_lfs:
        hydrate_dev_pdfs()

    text_dates: dict[int, dt.date | None] = {}
    probes: dict[int, dict] = {}
    for n in C.DEV_SITREPS:
        p = C.pdf_path(n)
        if not is_hydrated(p):
            raise SystemExit(f"sitrep {n:03d}: {p} not hydrated; run without --skip-lfs")
        text = pdf_text(p)
        yield_chars = len(text.strip())
        text_dates[n] = parse_text_date(text)
        probes[n] = {
            "pdf": str(p),
            "pages": pdf_pages(p),
            "text_chars": yield_chars,
            "text_extractable": yield_chars >= C.TEXT_YIELD_THRESHOLD,
        }

    dates = derive_dates(text_dates)
    manifest = {
        n: {
            **probes[n],
            "report_date": dates[n]["report_date"].isoformat(),
            "date_source": dates[n]["date_source"],
            **{k: v for k, v in dates[n].items() if k not in ("report_date", "date_source")},
        }
        for n in C.DEV_SITREPS
    }
    # gold slices need date objects
    counts = write_gold_slices({n: {"report_date": dates[n]["report_date"]} for n in C.DEV_SITREPS})
    for n in C.DEV_SITREPS:
        manifest[n]["gold_rows"] = counts[n]

    C.MANIFEST_PATH.write_text(
        json.dumps({f"{n:03d}": manifest[n] for n in sorted(manifest)}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {C.MANIFEST_PATH}")
    for n in sorted(manifest):
        m = manifest[n]
        print(
            f"  sitrep {n:03d}: {m['report_date']} ({m['date_source']}), "
            f"{m['pages']}p, text={'yes' if m['text_extractable'] else 'NO (scan)'}, "
            f"gold_rows={m['gold_rows']}"
        )

    assemble_system_prompt()


if __name__ == "__main__":
    sys.exit(main())
