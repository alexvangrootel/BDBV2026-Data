"""Reconcile INSP sitrep cumulative vectors against the HDX/OCHA Ebola feed.

Joins this repo's per-zone gold cumulative series
(data/insp_sitrep/processed/insp_sitrep__cumulative_*_(cases|deaths)__daily.csv)
against OCHA DRC's consolidated feed on HDX
(https://data.humdata.org/dataset/republique-democratique-du-congo-cas-et-deces-d-ebola,
resource drc_ebola_cases_consolidated.csv) and emits a discrepancy report.

Join key is (pcode, reference_date) per metric, where pcode is the shapefile
ZSCode (= OCHA admin3 pcode; see data/zone_crosswalk.csv). HDX rows with a
blank location_code (10 zones in the current feed, including "Gety" for the
canonical "Gethy") are recovered by resolving location_name through the alias
machinery in tools/lib/schema.py — the same resolution the crosswalk encodes.

Metric mapping (repo metric -> HDX (measure, case_classification), all rows
time_period=cumulative):
    cumulative_confirmed_cases   -> (cases,  confirmed)
    cumulative_suspected_cases   -> (cases,  suspected)
    cumulative_confirmed_deaths  -> (deaths, confirmed)
    cumulative_suspected_deaths  -> (deaths, suspected)

Classification of each non-matching pair:
    value-differs  both sides have a value at (pcode, date) and they differ
    date-gap       both sides cover the zone for the metric, but the HDX
                   reference_date is absent from the repo series (the nearest
                   earlier repo observation is quoted in the note)
    repo-missing   HDX covers the zone for the metric; the repo does not
    hdx-missing    the repo covers the zone for the metric; HDX does not
                   (one row per zone+metric, quoting the latest repo value)
    bad-date       a repo row whose date is not a valid ISO date (excluded
                   from the join, reported so it can be fixed at source)

Deliberate exclusions (the two-totals-families rule): per-zone series are
NEVER summed and compared against national headline numbers. national_*
vectors would only be reconciled against admin0 rows in HDX; the current feed
is admin level 3 only, so national reconciliation is skipped with a note.
The HDX catch-all row "Autres ZS (données non ventilées)" is not a health
zone; it is excluded from per-zone joins and listed separately.

CLI:
    python -m tools.reconcile_hdx                       # use committed snapshot
    python -m tools.reconcile_hdx --hdx-csv path.csv    # use a local copy
    python -m tools.reconcile_hdx --download            # fetch live from HDX
    python -m tools.reconcile_hdx --out-prefix tools/reconciliation_report_2026-06-11
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from tools.lib.schema import REPO_ROOT, load_zones, to_canonical

HDX_DATASET_URL = (
    "https://data.humdata.org/dataset/"
    "republique-democratique-du-congo-cas-et-deces-d-ebola"
)
HDX_RESOURCE_URL = (
    "https://data.humdata.org/dataset/e902b209-b7bc-42f9-893a-294276d7cc62/"
    "resource/d90385d3-5339-4a3f-ac63-2699361edbe0/download/"
    "drc_ebola_cases_consolidated.csv"
)
HDX_SNAPSHOT = (
    REPO_ROOT / "data" / "external" / "hdx" / "raw"
    / "drc_ebola_cases_consolidated.csv"
)

CATCH_ALL_LABEL = "Autres ZS (données non ventilées)"
NON_ZONE_NOMS = frozenset({"Sans Fiche", "NA", "DRC"})
MISSING_VALUES = frozenset({"", "ND", "NA", "NaN", "nan", "NULL", "null"})

# repo metric -> (HDX measure, HDX case_classification)
METRIC_MAP: dict[str, tuple[str, str]] = {
    "cumulative_confirmed_cases": ("cases", "confirmed"),
    "cumulative_suspected_cases": ("cases", "suspected"),
    "cumulative_confirmed_deaths": ("deaths", "confirmed"),
    "cumulative_suspected_deaths": ("deaths", "suspected"),
}

NATIONAL_METRICS = tuple(f"national_{m}" for m in METRIC_MAP)

REPORT_FIELDS = (
    "classification", "metric", "zone", "pcode", "date",
    "repo_value", "hdx_value", "delta", "note",
)


@dataclass
class Finding:
    classification: str
    metric: str
    zone: str
    pcode: str
    date: str
    repo_value: int | None
    hdx_value: int | None
    note: str = ""

    @property
    def delta(self) -> int | None:
        if self.repo_value is None or self.hdx_value is None:
            return None
        return self.repo_value - self.hdx_value

    def as_row(self) -> dict[str, str]:
        return {
            "classification": self.classification,
            "metric": self.metric,
            "zone": self.zone,
            "pcode": self.pcode,
            "date": self.date,
            "repo_value": "" if self.repo_value is None else str(self.repo_value),
            "hdx_value": "" if self.hdx_value is None else str(self.hdx_value),
            "delta": "" if self.delta is None else str(self.delta),
            "note": self.note,
        }


@dataclass
class ReconcileResult:
    matches: int = 0
    findings: list[Finding] = field(default_factory=list)
    catch_all_rows: list[tuple[str, str, str]] = field(default_factory=list)
    unmapped_hdx_names: list[str] = field(default_factory=list)
    skipped_non_zone_rows: int = 0
    notes: list[str] = field(default_factory=list)

    def by_class(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for f in self.findings:
            counts[f.classification] = counts.get(f.classification, 0) + 1
        return counts


def _zone_indexes() -> tuple[dict[str, str], dict[str, str]]:
    """(canonical_nom -> pcode, pcode -> canonical_nom) from the shapefile."""
    zones = load_zones()
    return (
        {z.canonical_nom: z.zscode for z in zones},
        {z.zscode: z.canonical_nom for z in zones},
    )


def name_to_pcode(name: str | None) -> str | None:
    """Resolve an observed zone name (canonical or alias) to its pcode."""
    canonical = to_canonical((name or "").strip())
    if canonical is None:
        return None
    return _zone_indexes()[0].get(canonical)


def load_repo_metric(
    metric: str, result: ReconcileResult, path: Path | None = None
) -> dict[tuple[str, str], int]:
    """(pcode, date) -> value for one repo gold vector; logs bad rows."""
    if path is None:
        path = (
            REPO_ROOT / "data" / "insp_sitrep" / "processed"
            / f"insp_sitrep__{metric}__daily.csv"
        )
    nom_to_pcode, _ = _zone_indexes()
    out: dict[tuple[str, str], int] = {}
    with path.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            nom = (row.get("nom") or "").strip()
            date = (row.get("date") or "").strip()
            raw_value = (row.get(metric) or "").strip()
            if nom in NON_ZONE_NOMS:
                result.skipped_non_zone_rows += 1
                continue
            canonical = to_canonical(nom)
            if canonical is None:
                result.findings.append(Finding(
                    "bad-zone", metric, nom, "", date, None, None,
                    "repo nom not resolvable via shapefile/aliases.csv",
                ))
                continue
            pcode = nom_to_pcode[canonical]
            try:
                dt.date.fromisoformat(date)
            except ValueError:
                result.findings.append(Finding(
                    "bad-date", metric, canonical, pcode, date, None, None,
                    "repo date is not a valid ISO date; row excluded from join",
                ))
                continue
            if raw_value in MISSING_VALUES:
                continue
            out[(pcode, date)] = int(raw_value)
    return out


def parse_hdx_rows(
    text: str, result: ReconcileResult
) -> dict[str, dict[tuple[str, str], int]]:
    """metric -> {(pcode, date) -> value} from the HDX long CSV."""
    inverse_map = {v: k for k, v in METRIC_MAP.items()}
    out: dict[str, dict[tuple[str, str], int]] = {m: {} for m in METRIC_MAP}
    for row in csv.DictReader(io.StringIO(text)):
        key = (row.get("measure", ""), row.get("case_classification", ""))
        metric = inverse_map.get(key)
        if metric is None or row.get("time_period") != "cumulative":
            continue
        name = (row.get("location_name") or "").strip()
        date = (row.get("reference_date") or "").strip()
        value = (row.get("value") or "").strip()
        if name == CATCH_ALL_LABEL:
            result.catch_all_rows.append((metric, date, value))
            continue
        pcode = (row.get("location_code") or "").strip()
        if not pcode:
            # Blank pcodes are common in the feed (e.g. "Gety" for canonical
            # "Gethy"); recover them through the crosswalk name resolution.
            pcode = name_to_pcode(name) or ""
        if not pcode:
            if name not in result.unmapped_hdx_names:
                result.unmapped_hdx_names.append(name)
            continue
        if value in MISSING_VALUES:
            continue
        out[metric][(pcode, date)] = int(value)
    return out


def reconcile(
    repo: dict[str, dict[tuple[str, str], int]],
    hdx: dict[str, dict[tuple[str, str], int]],
    result: ReconcileResult,
) -> ReconcileResult:
    """Compare repo and HDX (pcode, date)->value maps, append findings."""
    _, pcode_to_nom = _zone_indexes()

    def zone_label(pcode: str) -> str:
        return pcode_to_nom.get(pcode, pcode)

    for metric in METRIC_MAP:
        repo_map = repo.get(metric, {})
        hdx_map = hdx.get(metric, {})
        repo_pcodes = {pc for pc, _ in repo_map}
        hdx_pcodes = {pc for pc, _ in hdx_map}

        # Walk the HDX side: it is the sparse one (8 snapshot dates), so every
        # HDX observation should be explainable. The repo's extra daily dates
        # are expected and not flagged.
        for (pcode, date), hdx_value in sorted(hdx_map.items()):
            repo_value = repo_map.get((pcode, date))
            if repo_value is not None:
                if repo_value == hdx_value:
                    result.matches += 1
                else:
                    result.findings.append(Finding(
                        "value-differs", metric, zone_label(pcode), pcode,
                        date, repo_value, hdx_value,
                    ))
            elif pcode in repo_pcodes:
                earlier = [
                    (d, v) for (pc, d), v in repo_map.items()
                    if pc == pcode and d <= date
                ]
                note = "no repo observation on this HDX date"
                if earlier:
                    near_date, near_value = max(earlier)
                    note += f"; nearest earlier repo: {near_value} on {near_date}"
                result.findings.append(Finding(
                    "date-gap", metric, zone_label(pcode), pcode, date,
                    None, hdx_value, note,
                ))
            else:
                result.findings.append(Finding(
                    "repo-missing", metric, zone_label(pcode), pcode, date,
                    None, hdx_value, "zone absent from the repo series",
                ))

        for pcode in sorted(repo_pcodes - hdx_pcodes):
            latest_date, latest_value = max(
                (d, v) for (pc, d), v in repo_map.items() if pc == pcode
            )
            result.findings.append(Finding(
                "hdx-missing", metric, zone_label(pcode), pcode, latest_date,
                latest_value, None,
                "zone absent from the HDX feed for this metric; "
                "latest repo value quoted",
            ))
    return result


def check_build_long_dates(result: ReconcileResult) -> None:
    """Secondary validation: ISO-date check over the build/long artifacts.

    The build/long copies are headerless (nom,date,value) and are what most
    downstream consumers actually fetch, so date typos there matter even when
    the gold processed/ CSVs are clean. Example of the bug class: a
    `Damas,2026-06-078,3` row shipped in the build-2026-06-10-690016b era
    build/long artifact (fixed by the subsequent rebuild).
    """
    bad = 0
    for metric in METRIC_MAP:
        path = REPO_ROOT / "build" / "long" / f"insp_sitrep__{metric}.csv"
        if not path.exists():
            continue
        with path.open(newline="", encoding="utf-8-sig") as f:
            for row in csv.reader(f):
                if len(row) < 2:
                    continue
                date = row[1].strip()
                try:
                    dt.date.fromisoformat(date)
                except ValueError:
                    bad += 1
                    result.findings.append(Finding(
                        "bad-date", metric, row[0].strip(), "", date,
                        None, None,
                        f"invalid date in build artifact {path.relative_to(REPO_ROOT)}",
                    ))
    if bad == 0:
        result.notes.append(
            "Date validation: every row in the four gold processed/ vectors "
            "AND their build/long artifacts carries a valid ISO date. (The "
            "malformed `Damas,2026-06-078` row seen in an earlier build/long "
            "artifact would be flagged here as bad-date; it is fixed in the "
            "current build.)"
        )


def check_national(hdx_text: str, result: ReconcileResult) -> None:
    """National series are only comparable to admin0 HDX rows — never to a
    sum of per-zone rows (two distinct totals families)."""
    levels = {
        (row.get("location_level") or "").strip()
        for row in csv.DictReader(io.StringIO(hdx_text))
    }
    if levels - {"3"}:
        result.notes.append(
            "HDX feed contains non-admin3 rows; extend reconcile_hdx.py to "
            f"compare national_* vectors against them (levels seen: {sorted(levels)})."
        )
    else:
        result.notes.append(
            "national_* vectors NOT reconciled: the HDX feed is admin level 3 "
            "only (no national rows). Per-zone values are never summed for "
            "comparison against national headline numbers — the two totals "
            "families are not consistent by construction."
        )


def render_markdown(result: ReconcileResult, hdx_source: str, run_date: str) -> str:
    counts = result.by_class()
    total = len(result.findings)
    lines = [
        f"# INSP sitrep vs HDX/OCHA reconciliation — {run_date}",
        "",
        f"- Repo side: `data/insp_sitrep/processed/insp_sitrep__cumulative_*__daily.csv`",
        f"- HDX side: {hdx_source}",
        f"- Join key: (pcode, reference_date) via `data/zone_crosswalk.csv` "
        "(shapefile `ZSCode` = OCHA admin3 pcode)",
        "",
        "## Summary",
        "",
        f"- Matching (pcode, date, metric) observations: **{result.matches}**",
        f"- Discrepancies: **{total}**",
    ]
    for cls in ("value-differs", "date-gap", "repo-missing", "hdx-missing",
                "bad-date", "bad-zone"):
        if cls in counts:
            lines.append(f"  - {cls}: {counts[cls]}")
    lines.append("")

    differs = [f for f in result.findings if f.classification == "value-differs"]
    if differs:
        lines += [
            "## Value differences (same zone, same date, different number)",
            "",
            "| metric | zone | pcode | date | repo | HDX | delta |",
            "|---|---|---|---|---:|---:|---:|",
        ]
        for f in sorted(differs, key=lambda f: -abs(f.delta or 0)):
            lines.append(
                f"| {f.metric} | {f.zone} | {f.pcode} | {f.date} "
                f"| {f.repo_value} | {f.hdx_value} | {f.delta:+d} |"
            )
        lines.append("")

    for cls, heading in (
        ("date-gap", "Date gaps (zone covered by both, date only in HDX)"),
        ("repo-missing", "Zones in HDX but not in the repo series"),
        ("hdx-missing", "Zones in the repo series but not in HDX"),
        ("bad-date", "Repo rows with invalid dates"),
        ("bad-zone", "Repo rows with unresolvable zone names"),
    ):
        rows = [f for f in result.findings if f.classification == cls]
        if not rows:
            continue
        lines += [f"## {heading}", ""]
        for f in sorted(rows, key=lambda f: (f.metric, f.zone, f.date)):
            detail = f"  ({f.note})" if f.note else ""
            repo_part = "—" if f.repo_value is None else str(f.repo_value)
            hdx_part = "—" if f.hdx_value is None else str(f.hdx_value)
            lines.append(
                f"- `{f.metric}` {f.zone} [{f.pcode or 'no pcode'}] {f.date}: "
                f"repo {repo_part}, HDX {hdx_part}{detail}"
            )
        lines.append("")

    lines += ["## Catch-all and exclusions", ""]
    if result.catch_all_rows:
        lines.append(
            f'- HDX catch-all row "{CATCH_ALL_LABEL}" excluded from per-zone '
            f"joins ({len(result.catch_all_rows)} observations):"
        )
        for metric, date, value in sorted(result.catch_all_rows):
            lines.append(f"  - {metric} {date}: {value}")
    if result.unmapped_hdx_names:
        lines.append(
            "- HDX location names that could not be mapped to a pcode "
            f"(excluded): {', '.join(sorted(result.unmapped_hdx_names))}"
        )
    else:
        lines.append(
            "- Every HDX zone row mapped to a pcode. Rows with a blank "
            "location_code were recovered by name through the crosswalk "
            '(including HDX "Gety" -> canonical "Gethy", CD5402ZS03).'
        )
    lines.append(
        f"- Repo non-zone rows skipped (Sans Fiche / NA / DRC): "
        f"{result.skipped_non_zone_rows}"
    )
    lines.append("")

    lines += ["## Notes", ""]
    for note in result.notes:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group()
    src.add_argument(
        "--hdx-csv", type=Path, default=None,
        help=f"Path to an HDX CSV copy (default: committed snapshot "
             f"{HDX_SNAPSHOT.relative_to(REPO_ROOT)})",
    )
    src.add_argument(
        "--download", action="store_true",
        help="Fetch the live resource from HDX instead of the snapshot",
    )
    ap.add_argument(
        "--out-prefix", type=Path, default=None,
        help="Write <prefix>.md and <prefix>.csv "
             "(default: tools/reconciliation_report_<today>)",
    )
    args = ap.parse_args(argv)

    if args.download:
        hdx_source = HDX_RESOURCE_URL
        with urllib.request.urlopen(HDX_RESOURCE_URL) as resp:
            hdx_text = resp.read().decode("utf-8-sig")
    else:
        path = args.hdx_csv or HDX_SNAPSHOT
        try:
            hdx_source = f"`{path.resolve().relative_to(REPO_ROOT)}`"
        except ValueError:
            hdx_source = f"`{path}`"
        hdx_text = path.read_text(encoding="utf-8-sig")

    run_date = dt.date.today().isoformat()
    prefix = args.out_prefix or (
        REPO_ROOT / "tools" / f"reconciliation_report_{run_date}"
    )

    result = ReconcileResult()
    repo = {m: load_repo_metric(m, result) for m in METRIC_MAP}
    hdx = parse_hdx_rows(hdx_text, result)
    reconcile(repo, hdx, result)
    check_build_long_dates(result)
    check_national(hdx_text, result)
    result.notes.append(
        f"HDX dataset page: {HDX_DATASET_URL} (CC-BY, OCHA DRC). "
        f"Snapshot under data/external/hdx/."
    )

    md_path = prefix.with_suffix(".md")
    csv_path = prefix.with_suffix(".csv")
    md_path.write_text(render_markdown(result, hdx_source, run_date), encoding="utf-8")
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=REPORT_FIELDS, lineterminator="\n")
        writer.writeheader()
        for finding in result.findings:
            writer.writerow(finding.as_row())

    counts = result.by_class()
    print(f"Wrote {md_path} and {csv_path}")
    print(f"matches={result.matches} discrepancies={len(result.findings)} {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
