# DRAFT — NOT FOR POSTING YET

> Internal draft of a GitHub issue for the Oxford maintainers. Review wording
> and numbers against the latest `tools/reconciliation_report_*.md` before
> posting anything.

---

## Proposal: key zone joins on pcodes (ZSCode) alongside names

First off: this repo has been enormously useful to us — the canonical-`nom` +
aliases.csv contract is already far cleaner than most outbreak data pipelines
we work with. This proposal is offered in that spirit: a small additive change
that we think buys a lot, plus working tooling for it.

### Motivation: name drift is real, and it crosses institutions

Joining on zone names works, but only because aliases.csv keeps absorbing
spelling drift. Evidence from the current data:

- **8 aliases already**, from four different sources (flowminder, epi,
  insp_sitrep, WHO sitrep): `Mongbwalu→Mongbalu`, `Nyankunde→Nyakunde`,
  `Gety→Gethy`, `Rwmapara→Rwampara`, `Manguripa→Manguredjipa`, …
- **Mixed spellings mid-series in the same gold file**: today
  `insp_sitrep__cumulative_confirmed_cases__daily.csv` contains both `Gethy`
  and `Gety`, both `Mongbalu` and `Mongbwalu`, and both `Nyakunde` and
  `Nyankunde` as `nom` values for the same zones, depending on which sitrep
  the row came from.
- **The disagreement is cross-institution, not just internal**: OCHA's HDX
  feed spells the zone `Gety` where the shapefile's canonical `Nom` is
  `Gethy` — and HDX ships that row with a *blank* pcode. In the current feed,
  10 of 26 zone rows have blank `location_code`s. Anyone joining by name
  alone silently drops or misassigns them.

Every new data partner multiplies this. Names are for humans; joins want a
stable key.

### The good news: the stable key is already in the repo

`data/shapefiles/DRC_Health_zones.shp` carries a `ZSCode` attribute for all
519 zones — and it **is** the official OCHA admin3 pcode, byte-identical to
the codes in HDX/OCHA feeds (e.g. Bunia = `CD5402ZS02`). No new reference
data is needed; the repo has been sitting on the join key all along.

### What we built (happy to PR any/all of it)

1. **`tools/build_crosswalk.py` → `data/zone_crosswalk.csv`** — one flat CSV:
   `nom, canonical_nom, pcode, province, kind` for all 519 zones, with the 8
   aliases folded in (observed name → same pcode) and the `DRC` / `Sans
   Fiche` / `NA` labels classified (`kind` = zone | alias | rollup |
   non_geographic). External consumers can resolve any legal `nom` from this
   one file without touching pyshp.
2. **`tools/reconcile_hdx.py`** — joins the four cumulative gold vectors
   against OCHA's HDX feed on `(pcode, reference_date)` and emits a
   discrepancy report (markdown + CSV), with the catch-all row ("Autres ZS
   (données non ventilées)") and blank-pcode recovery handled explicitly, and
   per-zone vs national totals never mixed.

### Immediate payoff: the first reconciliation run

Against the 2026-06-10 HDX snapshot: **296 (zone, date, metric) observations
agree exactly; 59 do not** (16 value differences, 27 date gaps, 16 zones
present here but absent from HDX). Real examples worth chasing:

- `cumulative_suspected_cases`, **Katwa** (CD6110ZS02), 2026-05-24: repo
  **0** vs HDX **13**.
- `cumulative_confirmed_cases`, **Miti-Murhesa** (CD6202ZS04), 2026-06-08:
  repo **1** vs HDX **3**.
- A systematic 2026-05-20 cluster where HDX is far below the sitrep
  cumulatives (e.g. **Mongbalu** suspected cases: repo **317** vs HDX **8**)
  — likely a snapshot-timing or definition difference, but worth a note in
  both directions.

None of this is findable by name-joins alone: the blank-pcode `Gety` rows and
spelling drift would contaminate the comparison before it started.

### Migration sketch (strictly additive)

1. Commit `data/zone_crosswalk.csv` (generated, with a `--check` mode for CI
   staleness).
2. Add a `pcode` column to the long/build outputs, populated from the
   crosswalk. **Names stay exactly as they are** — nothing downstream breaks;
   pcode-aware consumers just get a free join key.
3. Optionally let QA warn when a vector `nom` only resolves via an alias, so
   drift is visible at ingest instead of accumulating.
4. Keep `tools/reconcile_hdx.py` as a recurring check against OCHA — cheap
   early warning when the two pipelines diverge.

We're happy to adapt any of this to your preferences (naming, file locations,
whether the crosswalk is generated-on-build vs committed). Thanks again for
maintaining this — it's a model of what outbreak data sharing should look
like.
