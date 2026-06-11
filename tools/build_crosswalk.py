"""Build data/zone_crosswalk.csv: zone name -> OCHA pcode crosswalk.

The shapefile attribute table (data/shapefiles/DRC_Health_zones.shp) already
carries the official OCHA admin3 pcode for every health zone in its `ZSCode`
column (e.g. Bunia = CD5402ZS02, byte-identical to the codes used by HDX/OCHA
feeds). This tool materialises that mapping as a single flat CSV so that any
consumer — internal or external — can join repo outputs against pcode-keyed
datasets without re-reading the shapefile.

Output columns:
    nom            observed name (canonical Nom, or an alias observed_name)
    canonical_nom  canonical Nom the row resolves to ('' for rollup/non-geo)
    pcode          shapefile ZSCode = OCHA admin3 pcode ('' for rollup/non-geo)
    province       shapefile PROVINCE ('' for rollup/non-geo)
    kind           zone | alias | rollup | non_geographic

Row inventory:
    - one `zone` row per shapefile feature (canonical Nom, in sorted order);
    - one `alias` row per data/aliases.csv entry that resolves to a current
      zone (observed_name -> same pcode as its canonical zone);
    - the national roll-up label (`DRC`, kind=rollup) and the permitted
      non-geographic sitrep labels (`Sans Fiche`, `NA`, kind=non_geographic),
      both with empty pcode, so a consumer can classify every legal vector
      `nom` from this one file.

CLI:
    python -m tools.build_crosswalk            # writes data/zone_crosswalk.csv
    python -m tools.build_crosswalk --check    # exit 1 if the file is stale
"""

from __future__ import annotations

import argparse
import csv
import io
import sys
from pathlib import Path

from tools.lib.schema import (
    ALIASES_CSV,
    NATIONAL_ROLLUP_NOM,
    NON_GEOGRAPHIC_NOMS,
    REPO_ROOT,
    load_zones,
    to_canonical,
)

OUTPUT_CSV = REPO_ROOT / "data" / "zone_crosswalk.csv"

FIELDNAMES = ("nom", "canonical_nom", "pcode", "province", "kind")


def build_rows() -> list[dict[str, str]]:
    """Return crosswalk rows: zones, aliases, rollup, non-geographic labels."""
    zones = load_zones()
    by_canonical = {z.canonical_nom: z for z in zones}

    rows: list[dict[str, str]] = []
    for z in sorted(zones, key=lambda z: z.canonical_nom):
        rows.append(
            {
                "nom": z.canonical_nom,
                "canonical_nom": z.canonical_nom,
                "pcode": z.zscode,
                "province": z.province,
                "kind": "zone",
            }
        )

    if ALIASES_CSV.exists():
        with ALIASES_CSV.open(newline="", encoding="utf-8-sig") as f:
            alias_rows = sorted(
                csv.DictReader(f), key=lambda r: (r.get("observed_name") or "")
            )
        for raw in alias_rows:
            observed = (raw.get("observed_name") or "").strip()
            canonical = to_canonical((raw.get("canonical_nom") or "").strip())
            if not observed or canonical is None:
                # Same policy as schema._alias_index: aliases pointing at a
                # vanished zone are dropped, not propagated.
                continue
            zone = by_canonical[canonical]
            rows.append(
                {
                    "nom": observed,
                    "canonical_nom": canonical,
                    "pcode": zone.zscode,
                    "province": zone.province,
                    "kind": "alias",
                }
            )

    rows.append(
        {
            "nom": NATIONAL_ROLLUP_NOM,
            "canonical_nom": "",
            "pcode": "",
            "province": "",
            "kind": "rollup",
        }
    )
    for label in sorted(NON_GEOGRAPHIC_NOMS):
        rows.append(
            {
                "nom": label,
                "canonical_nom": "",
                "pcode": "",
                "province": "",
                "kind": "non_geographic",
            }
        )
    return rows


def render_csv(rows: list[dict[str, str]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDNAMES, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--check",
        action="store_true",
        help="Do not write; exit 1 if data/zone_crosswalk.csv is missing or stale",
    )
    ap.add_argument(
        "--output",
        type=Path,
        default=OUTPUT_CSV,
        help=f"Output path (default: {OUTPUT_CSV.relative_to(REPO_ROOT)})",
    )
    args = ap.parse_args(argv)

    rows = build_rows()
    content = render_csv(rows)

    counts: dict[str, int] = {}
    for r in rows:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1

    if args.check:
        if not args.output.exists():
            print(f"STALE: {args.output} does not exist", file=sys.stderr)
            return 1
        if args.output.read_text(encoding="utf-8") != content:
            print(
                f"STALE: {args.output} does not match the shapefile/aliases; "
                "re-run python -m tools.build_crosswalk",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {args.output} is current ({len(rows)} rows, {counts})")
        return 0

    args.output.write_text(content, encoding="utf-8")
    missing_pcode = [r["nom"] for r in rows if r["kind"] == "zone" and not r["pcode"]]
    print(f"Wrote {args.output} ({len(rows)} rows: {counts})")
    if missing_pcode:
        print(f"WARNING: zones without pcode: {missing_pcode}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
