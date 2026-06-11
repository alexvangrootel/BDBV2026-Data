"""Offline tests for tools/extraction_eval (no model API calls).

Covers the holdout gate, output parsing, zone-name canonicalization, value
normalization (ND semantics), self-consistency voting, the committed gold
slices, and a mock end-to-end run of the runner + scorer.
"""

import csv
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.extraction_eval import config as C
from tools.extraction_eval.run_eval import majority_vote, parse_output
from tools.extraction_eval.score import Canonicalizer, norm_value

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# Holdout gate
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("n", [16, 20, 25, 999])
def test_holdout_sitreps_are_rejected(n):
    with pytest.raises(SystemExit):
        C.assert_dev_sitrep(n)
    with pytest.raises(SystemExit):
        C.pdf_path(n)


def test_unpublished_sitrep_003_is_rejected():
    with pytest.raises(SystemExit):
        C.assert_dev_sitrep(3)


def test_dev_sitreps_are_001_to_015_without_003():
    assert C.DEV_SITREPS == [1, 2] + list(range(4, 16))
    assert C.HOLDOUT_AFTER_SITREP == 15
    assert C.HOLDOUT_AFTER_DATE == dt.date(2026, 5, 29)


def test_gold_slices_never_cross_the_holdout_date():
    files = sorted(C.GOLD_DIR.glob("sitrep_*.csv"))
    assert files, "gold slices missing; run python -m tools.extraction_eval.prepare"
    for f in files:
        n = int(f.stem.split("_")[1])
        assert n <= C.HOLDOUT_AFTER_SITREP
        with open(f, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                assert dt.date.fromisoformat(row["date"]) <= C.HOLDOUT_AFTER_DATE


# ---------------------------------------------------------------------------
# Output parsing
# ---------------------------------------------------------------------------

def test_parse_output_single_block_with_evidence():
    raw = ("preamble\n```csv\nmetric,nom,date,value,evidence\n"
           "new_confirmed_cases,Bunia,2026-05-19,0,\"table p2\"\n```\n"
           "## Decision log\nnotes\n")
    pred, log = parse_output(raw)
    assert pred.splitlines()[0] == "metric,nom,date,value,evidence"
    assert pred.count("\n") == 2
    assert log.startswith("## Decision log")


def test_parse_output_concatenates_split_blocks():
    raw = ("```csv\nmetric,nom,date,value\na,X,2026-05-20,1\n```\n"
           "interlude\n"
           "```csv\nmetric,nom,date,value\nb,Y,2026-05-20,2\n```\n")
    pred, _ = parse_output(raw)
    lines = pred.strip().splitlines()
    assert lines[0] == "metric,nom,date,value"
    assert len(lines) == 3  # one header, two data rows


def test_parse_output_tolerates_truncated_fence():
    raw = "```csv\nmetric,nom,date,value\na,X,2026-05-20,1\n"  # no closing fence
    pred, _ = parse_output(raw)
    assert "a,X,2026-05-20,1" in pred


# ---------------------------------------------------------------------------
# Canonicalization and value normalization
# ---------------------------------------------------------------------------

def test_canonicalizer_resolves_pdf_spellings():
    canon = Canonicalizer()
    assert canon.resolve("Mongbwalu") == "Mongbalu"
    assert canon.resolve("MUNGWALU") == "Mongbalu"   # case-insensitive alias
    assert canon.resolve("Nyankunde") == "Nyakunde"
    assert canon.resolve("RDC") == "DRC"
    assert canon.resolve("DRC") == "DRC"
    assert canon.resolve("Sans Fiche") == "Sans Fiche"


def test_canonicalizer_keeps_unknown_names_verbatim():
    canon = Canonicalizer()
    weird = "Zone Inconnue Xyz"
    assert canon.resolve(weird) == weird
    assert canon.unresolved[weird] == 1


def test_norm_value_nd_is_not_zero():
    assert norm_value("ND") == "ND"
    assert norm_value("nd") == "ND"
    assert norm_value("0") == "0"
    assert norm_value("ND") != norm_value("0")
    assert norm_value("1,234") == "1234"
    assert norm_value("13.0") == "13"


# ---------------------------------------------------------------------------
# Self-consistency voting
# ---------------------------------------------------------------------------

def test_majority_vote_keeps_modal_value_and_logs_splits():
    runs = [
        "metric,nom,date,value\nm,Bunia,2026-05-20,5\nm,Aru,2026-05-20,1\n",
        "metric,nom,date,value\nm,Bunia,2026-05-20,5\nm,Aru,2026-05-20,2\n",
        "metric,nom,date,value\nm,Bunia,2026-05-20,5\n",
    ]
    merged, disagreements = majority_vote(runs)
    rows = {(r["metric"], r["nom"]): r["value"]
            for r in csv.DictReader(merged.splitlines())}
    assert rows[("m", "Bunia")] == "5"        # unanimous
    assert rows[("m", "Aru")] == "1"          # modal tie -> earliest run
    dis = list(csv.DictReader(disagreements.splitlines()))
    assert len(dis) == 1 and dis[0]["nom"] == "Aru"


def test_majority_vote_drops_minority_presence():
    runs = [
        "metric,nom,date,value\nm,Bunia,2026-05-20,5\n",
        "metric,nom,date,value\nm,Bunia,2026-05-20,5\nm,Kilo,2026-05-20,9\n",
        "metric,nom,date,value\nm,Bunia,2026-05-20,5\n",
    ]
    merged, disagreements = majority_vote(runs)
    assert "Kilo" not in merged               # present in 1/3 runs -> dropped
    assert "Kilo" in disagreements            # but recorded


# ---------------------------------------------------------------------------
# Mock end-to-end (runner + scorer, no API)
# ---------------------------------------------------------------------------

def test_mock_run_and_score_sitrep_015(tmp_path):
    out = tmp_path / "mock_run"
    r = subprocess.run(
        [sys.executable, "-m", "tools.extraction_eval.run_eval",
         "--sitreps", "15", "--adapter", "mock", "--out", str(out)],
        cwd=REPO_ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    r = subprocess.run(
        [sys.executable, "-m", "tools.extraction_eval.score",
         "--run", str(out)],
        cwd=REPO_ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    s = json.loads((out / "scorecard.json").read_text())["sitreps"]["015"]
    t = s["totals"]
    # the committed mock fixture has exactly one dropped row, one spurious
    # row, and one ND-vs-0 value error
    assert (t["tp"], t["fp"], t["fn"], t["val_ok"]) == (220, 1, 1, 219), t
    assert s["evidence_coverage"] == 1.0


# ---------------------------------------------------------------------------
# Provenance guard
# ---------------------------------------------------------------------------

def test_no_internal_mechanism_strings_in_tree():
    """tools/extraction_eval must never carry provider-internal request
    extensions or references to internal-only wrapper modules. This breaks
    mechanically if a migration/copy ever drags them along.

    Needles are built by concatenation so this test never matches itself.
    """
    needles = [
        "ts_" + "interventions",
        "anthropic_" + "internal",
        "internal" + "_only",
        "EBOLA_EVAL_ALLOW" + "_SKIP_TS",
    ]
    tree = REPO_ROOT / "tools" / "extraction_eval"
    leaks = []
    for p in sorted(tree.rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or "results" in p.parts:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for needle in needles:
            if needle in text:
                leaks.append(f"{p.relative_to(REPO_ROOT)}: {needle!r}")
    assert not leaks, "internal-only mechanism leaked into the tree:\n" + "\n".join(leaks)
