# Sitrep extraction eval — can a model replicate the digitisation?

Benchmarks whether a multimodal LLM can replicate the manual digitisation
step documented in `data/insp_sitrep/README.md`: **INSP SitRep PDF in →
processed-CSV rows out**, scored cell-by-cell against the repository's own
committed CSVs as ground truth.

The model receives exactly what a human digitiser has — the sitrep PDF, the
digitisation protocol, and the prior state of the processed CSVs — and must
emit the rows it would append for that report date, plus a decision log and
a per-row provenance ("evidence") field for human review.

------------------------------------------------------------------------

## Dev / sealed-test split

| Split | SitReps | Use |
|-------|---------|-----|
| Dev | **001–015** (003 was never published; 012 is evaluated on `_v2`) | prompt design, debugging, reported numbers |
| Sealed test | **016–025** | untouched until an agreed evaluation moment |

Why: numbers on the dev set are tuned numbers. A later run on 016–025 is a
genuine generalization test only if no prompt was tuned on them and no
digitisation report from them was read. The banner format also changed at
sitrep 016 (suspected cases split into "under investigation" / "in
isolation"), so the sealed set additionally tests adaptation to a protocol
change described only in prose.

**The holdout is enforced in code**, not by convention:
`config.HOLDOUT_AFTER_SITREP = 15` gates every entry point
(`assert_dev_sitrep()`), LFS hydration uses explicit per-file `--include`
filters asserted ≤ 015, gold slicing asserts
`report_date <= 2026-05-29`, and the only digitisation report ever read is
`reports/SitRep_MVE_015-2026.md` (the worked example in the prompt).
`tests/test_extraction_eval.py` checks the gate.

------------------------------------------------------------------------

## Layout

| Path | Description |
|------|-------------|
| `config.py` | all paths (repo-relative) + holdout constants |
| `prepare.py` | hydrate dev PDFs, derive `dev_manifest.json`, slice gold truth, assemble the system prompt |
| `run_eval.py` | runner: Anthropic / Gemini / mock adapters, single-shot and agentic modes |
| `score.py` | zone-name canonicalization + cell-level scoring → `scorecard.json/.md` |
| `compare.py` | join several scored runs into one comparison table |
| `inspect_errors.py` | self-contained HTML error browser with source-image crops |
| `dev_manifest.json` | sitrep → report date, page count, text-extractability |
| `prompt/` | output contract (`output_format.md`) + assembled `system_prompt.md` |
| `eval/gold/` | per-sitrep ground-truth slices (tidy `metric,nom,date,value`) |
| `eval/mock/` | canned model outputs with known errors (offline scorer tests) |
| `results/` | run outputs (gitignored) |

------------------------------------------------------------------------

## How to run

From the repository root:

```bash
pip install -r tools/extraction_eval/requirements.txt   # plus poppler-utils

# 1. one-time: hydrate dev PDFs (explicit LFS includes <= 015), build the
#    manifest, gold slices and system prompt
python -m tools.extraction_eval.prepare

# 2. run a model (ANTHROPIC_API_KEY, or GEMINI_API_KEY for --adapter gemini)
python -m tools.extraction_eval.run_eval --sitreps 1,8 --out results/run1
python -m tools.extraction_eval.run_eval --sitreps 8 --mode agentic --out results/ag8
python -m tools.extraction_eval.run_eval --sitreps 15 --adapter mock --out results/mock  # no API

# 3. score / compare / browse errors
python -m tools.extraction_eval.score --run results/run1
python -m tools.extraction_eval.compare --runs results/run1,results/ag8
python -m tools.extraction_eval.inspect_errors --runs results/run1
```

Offline tests: `pytest tests/test_extraction_eval.py`.

### Runner options

- `--input-mode {hybrid,text,pixels,native,code}` — what the model sees:
  pdftotext layer and/or 150-dpi page images (`hybrid` default), the raw PDF
  as a provider document block (`native`), or pdfplumber-parsed tables with
  no pixels (`code`, born-digital PDFs only).
- `--mode agentic` — tool loop (Anthropic adapter): starts from the text
  layer + 72-dpi thumbnails; the model requests detail via `get_page`,
  `zoom` (300-dpi region crops) and `check_prior` (prior-state lookup for
  carry-forward verification).
- `--self-consistency N` — N independent runs, cell-wise majority vote,
  with every vote split logged to `sitrep_NNN_disagreements.csv`.
- `--workers W` — run sitreps concurrently.

------------------------------------------------------------------------

## Scoring

Predicted rows are filtered to the sitrep's report date, zone names mapped
to canonical `nom` via `data/aliases.csv` (plus observed PDF variants and a
normalized/fuzzy fallback; gold noms pass through the same mapping), then
compared per metric:

- **row precision / recall / F1** — zone coverage;
- **value exact-match** on matched cells — `ND` matches only `ND`, never 0,
  per the protocol's missing-data semantics;
- **cells correct of gold** — fraction of all gold cells reproduced exactly
  (the headline number);
- **evidence coverage** — fraction of rows carrying non-empty provenance
  (reported for review, never scored).

Aggregates are reported overall and split by **text-path** (born-digital)
vs **scan-path** (image-only) sitreps, with cost and latency per sitrep.

------------------------------------------------------------------------

## Known caveats

- Some gold rows (e.g. sitrep 001/002 zone data) came to INRB directly from
  INSP and do not appear in the PDFs at all — a model reading only the PDF
  cannot recover them, so recall has a ceiling there.
- PDF 004 prints "Date de rapportage 19 mai 2026"; the manifest assigns
  2026-05-18, which the majority of date anchors and the gold banner totals
  confirm (see `prepare.py:derive_dates`).
- Scanned sitreps (007–011, 014) are evaluated from page images only;
  `text`-mode numbers degenerate there by design.
