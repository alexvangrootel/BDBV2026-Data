"""HDX reconciliation: join classification, Gety recovery, catch-all handling."""

import textwrap

from tools.reconcile_hdx import (
    CATCH_ALL_LABEL,
    ReconcileResult,
    load_repo_metric,
    parse_hdx_rows,
    reconcile,
    render_markdown,
)

HDX_HEADER = (
    "location_country,location_level,location_name,location_code,"
    "location_code_type,reference_date,measure,case_classification,"
    "time_period,value\n"
)

# Real pcodes from the shapefile so name/pcode resolution stays honest.
BUNIA = "CD5402ZS02"   # Bunia
GETHY = "CD5402ZS03"   # Gethy (HDX spells it "Gety", with a blank pcode)
RWAMPARA = "CD5402ZS06"


def hdx_text(rows):
    return HDX_HEADER + "".join(
        f"COD,3,{name},{code},pcode,{date},{measure},{cls},cumulative,{value}\n"
        for name, code, date, measure, cls, value in rows
    )


def test_parse_hdx_recovers_gety_via_alias_and_excludes_catch_all():
    result = ReconcileResult()
    text = hdx_text([
        ("Bunia", BUNIA, "2026-05-19", "cases", "confirmed", 6),
        ("Gety", "", "2026-05-19", "cases", "confirmed", 2),
        (CATCH_ALL_LABEL, "", "2026-06-06", "cases", "confirmed", 94),
        ("Nowhere Zone", "", "2026-05-19", "cases", "confirmed", 1),
        ("Bunia", BUNIA, "2026-05-19", "cases", "recovered", 0),  # unmapped pair
        ("Bunia", BUNIA, "2026-05-19", "contacts", "contacts", 9),  # unmapped pair
    ])
    parsed = parse_hdx_rows(text, result)
    confirmed = parsed["cumulative_confirmed_cases"]
    assert confirmed[(BUNIA, "2026-05-19")] == 6
    # Blank-pcode "Gety" lands on Gethy's pcode through the alias machinery.
    assert confirmed[(GETHY, "2026-05-19")] == 2
    # Catch-all is excluded from the join but retained for the report.
    assert all(pc != "" for pc, _ in confirmed)
    assert result.catch_all_rows == [
        ("cumulative_confirmed_cases", "2026-06-06", "94")
    ]
    # Unmappable names are recorded, not silently dropped.
    assert result.unmapped_hdx_names == ["Nowhere Zone"]
    # recovered/contacts rows are outside the metric mapping.
    assert len(confirmed) == 2


def test_reconcile_classifies_all_four_ways():
    result = ReconcileResult()
    repo = {
        "cumulative_confirmed_cases": {
            (BUNIA, "2026-05-19"): 6,      # match
            (BUNIA, "2026-05-20"): 11,     # value-differs (hdx says 5)
            (GETHY, "2026-05-19"): 2,      # date-gap on 05-24 (hdx-only date)
            (RWAMPARA, "2026-05-19"): 13,  # hdx-missing (zone absent in hdx)
        },
    }
    hdx = {
        "cumulative_confirmed_cases": {
            (BUNIA, "2026-05-19"): 6,
            (BUNIA, "2026-05-20"): 5,
            (GETHY, "2026-05-24"): 3,
            ("CD6101ZS01", "2026-05-19"): 1,  # Goma: repo-missing
        },
    }
    reconcile(repo, hdx, result)
    assert result.matches == 1
    by_class = {f.classification: f for f in result.findings}
    assert set(by_class) == {
        "value-differs", "date-gap", "repo-missing", "hdx-missing",
    }

    differs = by_class["value-differs"]
    assert (differs.zone, differs.repo_value, differs.hdx_value, differs.delta) \
        == ("Bunia", 11, 5, 6)

    gap = by_class["date-gap"]
    assert gap.zone == "Gethy" and gap.hdx_value == 3
    assert "nearest earlier repo: 2 on 2026-05-19" in gap.note

    assert by_class["repo-missing"].zone == "Goma"

    missing = by_class["hdx-missing"]
    assert (missing.zone, missing.repo_value, missing.date) \
        == ("Rwampara", 13, "2026-05-19")


def test_load_repo_metric_flags_bad_dates_and_skips_non_zones(tmp_path):
    metric = "cumulative_confirmed_cases"
    csv_path = tmp_path / f"insp_sitrep__{metric}__daily.csv"
    csv_path.write_text(textwrap.dedent(f"""\
        nom,date,{metric}
        Bunia,2026-05-19,6
        Gety,2026-05-19,2
        Damas,2026-06-078,3
        Sans Fiche,2026-05-19,1
        NA,2026-05-19,1
        DRC,2026-05-19,99
        Bunia,2026-05-20,ND
    """), encoding="utf-8")
    result = ReconcileResult()
    out = load_repo_metric(metric, result, path=csv_path)
    # Alias-spelled Gety keyed under Gethy's pcode.
    assert out == {(BUNIA, "2026-05-19"): 6, (GETHY, "2026-05-19"): 2}
    assert result.skipped_non_zone_rows == 3
    bad = [f for f in result.findings if f.classification == "bad-date"]
    assert len(bad) == 1
    assert (bad[0].zone, bad[0].date) == ("Damas", "2026-06-078")


def test_render_markdown_mentions_catch_all_and_national_skip():
    result = ReconcileResult()
    result.catch_all_rows.append(
        ("cumulative_confirmed_cases", "2026-06-06", "94")
    )
    result.notes.append("national_* vectors NOT reconciled: admin3-only feed.")
    md = render_markdown(result, "`test.csv`", "2026-06-11")
    assert CATCH_ALL_LABEL in md
    assert "national_* vectors NOT reconciled" in md
    assert "Gety" in md  # exclusion section explains the blank-pcode recovery
