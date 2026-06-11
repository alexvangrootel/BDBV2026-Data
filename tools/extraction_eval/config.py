"""Central configuration for the sitrep-extraction eval harness.

All filesystem paths live here and are relative to the repository root.
Nothing else in the harness hardcodes paths.

HOLDOUT RULE (do not weaken):
  SitReps 016-025 are a sealed test set for this evaluation. The harness
  must never read, hydrate, rasterize, or print anything from
    data/insp_sitrep/raw/SitRep_MVE_016* .. 025*
  or from data/insp_sitrep/reports/ for sitreps >= 016.
  Gold CSV rows dated after HOLDOUT_AFTER_DATE may pass through generic
  slicing code but must never appear in dev outputs.
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path

# ---------------------------------------------------------------------------
# Repository layout (this file lives at tools/extraction_eval/config.py)
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[2]

RAW_DIR = REPO_ROOT / "data" / "insp_sitrep" / "raw"
PROCESSED_DIR = REPO_ROOT / "data" / "insp_sitrep" / "processed"
REPORTS_DIR = REPO_ROOT / "data" / "insp_sitrep" / "reports"
ALIASES_CSV = REPO_ROOT / "data" / "aliases.csv"
PROTOCOL_README = REPO_ROOT / "data" / "insp_sitrep" / "README.md"
REPORT_015 = REPORTS_DIR / "SitRep_MVE_015-2026.md"  # ONLY report we may read

# Kept for prepare.py's `git lfs pull` working directory.
BDBV_REPO = REPO_ROOT

# ---------------------------------------------------------------------------
# Harness layout
# ---------------------------------------------------------------------------
HARNESS_ROOT = Path(__file__).resolve().parent
GOLD_DIR = HARNESS_ROOT / "eval" / "gold"
MOCK_DIR = HARNESS_ROOT / "eval" / "mock"
PROMPT_DIR = HARNESS_ROOT / "prompt"
RESULTS_DIR = HARNESS_ROOT / "results"
MANIFEST_PATH = HARNESS_ROOT / "dev_manifest.json"
SYSTEM_PROMPT_PATH = PROMPT_DIR / "system_prompt.md"
OUTPUT_FORMAT_PATH = PROMPT_DIR / "output_format.md"

# ---------------------------------------------------------------------------
# Holdout
# ---------------------------------------------------------------------------
HOLDOUT_AFTER_SITREP = 15
HOLDOUT_AFTER_DATE = _dt.date(2026, 5, 29)  # report date of SitRep 015

# Dev sitreps: 001-015, minus 003 (never published).
DEV_SITREPS = [n for n in range(1, 16) if n != 3]


def assert_dev_sitrep(n: int) -> None:
    """Hard gate: refuse to touch anything past the holdout boundary."""
    if n > HOLDOUT_AFTER_SITREP:
        raise SystemExit(
            f"HOLDOUT VIOLATION: sitrep {n:03d} is in the sealed test set "
            f"(016-025). This harness only operates on sitreps <= "
            f"{HOLDOUT_AFTER_SITREP:03d}."
        )
    if n not in DEV_SITREPS:
        raise SystemExit(f"sitrep {n:03d} is not a dev sitrep (003 was never published)")


def pdf_path(n: int) -> Path:
    """Path to the (latest version of the) dev sitrep PDF. Holdout-gated."""
    assert_dev_sitrep(n)
    if n == 12:
        return RAW_DIR / "SitRep_MVE_012-2026_v2.pdf"  # protocol: use latest version
    return RAW_DIR / f"SitRep_MVE_{n:03d}-2026.pdf"


# ---------------------------------------------------------------------------
# PDF handling
# ---------------------------------------------------------------------------
TEXT_YIELD_THRESHOLD = 1000  # chars of pdftotext output below which a PDF is a scan
RASTER_DPI = 150
LFS_POINTER_MAX_BYTES = 2000  # un-hydrated LFS pointer files are ~130 bytes

# ---------------------------------------------------------------------------
# Name canonicalization (mirrors data/insp_sitrep/process.R and tools/lib/schema.py)
# ---------------------------------------------------------------------------
NON_GEOGRAPHIC_NOMS = frozenset({"Sans Fiche", "NA"})
NATIONAL_ROLLUP_NOM = "DRC"

# PDF spellings observed in dev sitreps that are missing from data/aliases.csv.
# (aliases.csv covers Mongbwalu/Nyankunde/etc.; these are additional variants.)
EXTRA_ALIASES = {
    "Mungbwalu": "Mongbalu",       # spelling used in sitrep 005/006 zone tables
    "Mungwalu": "Mongbalu",        # further variant in scanned zone tables
    "Karissibi": "Karisimbi",      # variant mentioned in the protocol README
    "RDC": "DRC",                  # national rollup as printed in the banner
    "National": "DRC",
    "Total": "DRC",
    "Sans fiche": "Sans Fiche",            # casing variant of the roll-up label
    "Echantillons sans fiche": "Sans Fiche",  # lab-table roll-up wording
}

# ---------------------------------------------------------------------------
# Model defaults
# ---------------------------------------------------------------------------
DEFAULT_MODEL = "claude-opus-4-8"
DEFAULT_GEMINI_MODEL = "gemini-2.5-pro"
MAX_OUTPUT_TOKENS = 64000  # adaptive thinking shares this budget; dense scan
                           # sitreps (~200 rows + decision log) overran 32k

# USD per 1M tokens (input, output) — list prices, used for run_meta cost.
PRICES_PER_MTOK = {
    "claude-opus-4-8": (5.00, 25.00),
    "claude-fable-5": (10.00, 50.00),
    "gemini-2.5-pro": (1.25, 10.00),
}

# Agentic mode (--mode agentic)
AGENTIC_THUMB_DPI = 72      # low-res thumbnails sent up front
AGENTIC_ZOOM_DPI = 300      # zoom()/get_page() detail renders
AGENTIC_MAX_TURNS = 60      # hard cap on tool-loop iterations
