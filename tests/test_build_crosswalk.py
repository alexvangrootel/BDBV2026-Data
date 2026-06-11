"""Crosswalk completeness: 519 zones, alias folding, rollup/non-geo rows."""

import csv
import io
import re

from tools.build_crosswalk import OUTPUT_CSV, build_rows, render_csv
from tools.lib.schema import ALIASES_CSV, load_zones, to_canonical

PCODE_RE = re.compile(r"^CD\d{4}ZS\d{2}$")


def rows_by_kind():
    rows = build_rows()
    by_kind: dict[str, list[dict[str, str]]] = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    return rows, by_kind


def test_every_shapefile_zone_present_with_pcode():
    _, by_kind = rows_by_kind()
    zones = by_kind["zone"]
    assert len(zones) == len(load_zones()) == 519
    assert all(PCODE_RE.match(r["pcode"]) for r in zones)
    assert all(r["nom"] == r["canonical_nom"] for r in zones)
    assert all(r["province"] for r in zones)


def test_zone_pcodes_match_shapefile_exactly():
    _, by_kind = rows_by_kind()
    expected = {z.canonical_nom: z.zscode for z in load_zones()}
    actual = {r["nom"]: r["pcode"] for r in by_kind["zone"]}
    assert actual == expected
    # Spot-check against the official OCHA admin3 pcode for Bunia.
    assert actual["Bunia"] == "CD5402ZS02"


def test_all_aliases_fold_in_with_canonical_pcode():
    _, by_kind = rows_by_kind()
    alias_rows = {r["nom"]: r for r in by_kind.get("alias", [])}
    zone_pcode = {z.canonical_nom: z.zscode for z in load_zones()}
    with ALIASES_CSV.open(newline="", encoding="utf-8-sig") as f:
        observed = [row["observed_name"].strip() for row in csv.DictReader(f)]
    assert observed, "aliases.csv unexpectedly empty"
    for name in observed:
        canonical = to_canonical(name)
        assert canonical is not None, f"alias {name!r} does not resolve"
        row = alias_rows[name]
        assert row["canonical_nom"] == canonical
        assert row["pcode"] == zone_pcode[canonical]


def test_gety_alias_maps_to_gethy_pcode():
    _, by_kind = rows_by_kind()
    gety = next(r for r in by_kind["alias"] if r["nom"] == "Gety")
    gethy = next(r for r in by_kind["zone"] if r["nom"] == "Gethy")
    assert gety["canonical_nom"] == "Gethy"
    assert gety["pcode"] == gethy["pcode"] == "CD5402ZS03"


def test_rollup_and_non_geographic_rows():
    _, by_kind = rows_by_kind()
    assert [r["nom"] for r in by_kind["rollup"]] == ["DRC"]
    assert sorted(r["nom"] for r in by_kind["non_geographic"]) == ["NA", "Sans Fiche"]
    for r in by_kind["rollup"] + by_kind["non_geographic"]:
        assert r["pcode"] == ""
        assert r["province"] == ""
        assert r["canonical_nom"] == ""


def test_nom_column_is_unique():
    rows, _ = rows_by_kind()
    noms = [r["nom"] for r in rows]
    assert len(noms) == len(set(noms))


def test_committed_artifact_is_current():
    assert OUTPUT_CSV.exists(), "run python -m tools.build_crosswalk"
    assert OUTPUT_CSV.read_text(encoding="utf-8") == render_csv(build_rows())


def test_render_csv_round_trips():
    rows = build_rows()
    parsed = list(csv.DictReader(io.StringIO(render_csv(rows))))
    assert parsed == rows
