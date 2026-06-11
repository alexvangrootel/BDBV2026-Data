# INSP sitrep vs HDX/OCHA reconciliation — 2026-06-11

- Repo side: `data/insp_sitrep/processed/insp_sitrep__cumulative_*__daily.csv`
- HDX side: `data/external/hdx/raw/drc_ebola_cases_consolidated.csv`
- Join key: (pcode, reference_date) via `data/zone_crosswalk.csv` (shapefile `ZSCode` = OCHA admin3 pcode)

## Summary

- Matching (pcode, date, metric) observations: **296**
- Discrepancies: **59**
  - value-differs: 16
  - date-gap: 27
  - hdx-missing: 16

## Value differences (same zone, same date, different number)

| metric | zone | pcode | date | repo | HDX | delta |
|---|---|---|---|---:|---:|---:|
| cumulative_suspected_cases | Mongbalu | CD5405ZS10 | 2026-05-20 | 317 | 8 | +309 |
| cumulative_suspected_cases | Rwampara | CD5402ZS06 | 2026-05-20 | 179 | 25 | +154 |
| cumulative_suspected_cases | Bunia | CD5402ZS02 | 2026-05-20 | 125 | 35 | +90 |
| cumulative_suspected_deaths | Mongbalu | CD5405ZS10 | 2026-05-20 | 80 | 3 | +77 |
| cumulative_suspected_deaths | Rwampara | CD5402ZS06 | 2026-05-20 | 44 | 1 | +43 |
| cumulative_suspected_deaths | Bunia | CD5402ZS02 | 2026-05-20 | 31 | 8 | +23 |
| cumulative_confirmed_cases | Rwampara | CD5402ZS06 | 2026-05-20 | 24 | 3 | +21 |
| cumulative_suspected_cases | Nyakunde | CD5402ZS05 | 2026-05-20 | 28 | 9 | +19 |
| cumulative_confirmed_cases | Mongbalu | CD5405ZS10 | 2026-05-20 | 13 | 0 | +13 |
| cumulative_suspected_cases | Katwa | CD6110ZS02 | 2026-05-24 | 0 | 13 | -13 |
| cumulative_confirmed_cases | Bunia | CD5402ZS02 | 2026-05-20 | 11 | 5 | +6 |
| cumulative_suspected_deaths | Nyakunde | CD5402ZS05 | 2026-05-20 | 5 | 0 | +5 |
| cumulative_confirmed_cases | Nyakunde | CD5402ZS05 | 2026-05-20 | 5 | 3 | +2 |
| cumulative_confirmed_cases | Bambu | CD5405ZS01 | 2026-05-24 | 2 | 0 | +2 |
| cumulative_confirmed_cases | Miti-Murhesa | CD6202ZS04 | 2026-06-08 | 1 | 3 | -2 |
| cumulative_suspected_cases | Bambu | CD5405ZS01 | 2026-05-20 | 2 | 1 | +1 |

## Date gaps (zone covered by both, date only in HDX)

- `cumulative_confirmed_cases` Karisimbi [CD6101ZS02] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_cases` Karisimbi [CD6101ZS02] 2026-05-25: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_cases` Kyondo [CD6107ZS03] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_cases` Kyondo [CD6107ZS03] 2026-05-27: repo —, HDX 0  (no repo observation on this HDX date; nearest earlier repo: 1 on 2026-05-26)
- `cumulative_confirmed_deaths` Aru [CD5409ZS04] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Aru [CD5409ZS04] 2026-05-25: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Aru [CD5409ZS04] 2026-05-27: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Bambu [CD5405ZS01] 2026-05-20: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Butembo [CD6110ZS01] 2026-05-19: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Goma [CD6101ZS01] 2026-05-19: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Karisimbi [CD6101ZS02] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Karisimbi [CD6101ZS02] 2026-05-25: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Katwa [CD6110ZS02] 2026-05-19: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Katwa [CD6110ZS02] 2026-05-20: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Kyondo [CD6107ZS03] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_confirmed_deaths` Nizi [CD5405ZS11] 2026-05-25: repo —, HDX 0  (no repo observation on this HDX date; nearest earlier repo: 0 on 2026-05-24)
- `cumulative_suspected_cases` Kalunguta [CD6107ZS01] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_cases` Karisimbi [CD6101ZS02] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_cases` Kyondo [CD6107ZS03] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_deaths` Bambu [CD5405ZS01] 2026-05-20: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_deaths` Butembo [CD6110ZS01] 2026-05-19: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_deaths` Goma [CD6101ZS01] 2026-05-19: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_deaths` Kalunguta [CD6107ZS01] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_deaths` Karisimbi [CD6101ZS02] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_deaths` Katwa [CD6110ZS02] 2026-05-19: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_deaths` Kyondo [CD6107ZS03] 2026-05-24: repo —, HDX 0  (no repo observation on this HDX date)
- `cumulative_suspected_deaths` Kyondo [CD6107ZS03] 2026-05-25: repo —, HDX 0  (no repo observation on this HDX date)

## Zones in the repo series but not in HDX

- `cumulative_confirmed_cases` Fataki [CD5405ZS04] 2026-05-27: repo 0, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_confirmed_cases` Manguredjipa [CD6105ZS05] 2026-05-30: repo 0, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_confirmed_cases` Tchomia [CD5405ZS13] 2026-06-09: repo 2, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_confirmed_deaths` Jiba [CD5405ZS05] 2026-05-30: repo 0, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_confirmed_deaths` Tchomia [CD5405ZS13] 2026-06-09: repo 0, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_cases` Damas [CD5405ZS02] 2026-05-30: repo 1, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_cases` Fataki [CD5405ZS04] 2026-05-26: repo 1, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_cases` Gethy [CD5402ZS03] 2026-05-30: repo 3, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_cases` Jiba [CD5405ZS05] 2026-05-30: repo 2, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_cases` Mambasa [CD5403ZS02] 2026-05-26: repo 5, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_cases` Oicha [CD6107ZS06] 2026-05-30: repo 0, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_cases` Rimba [CD5407ZS07] 2026-05-26: repo 14, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_deaths` Damas [CD5405ZS02] 2026-05-30: repo 0, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_deaths` Fataki [CD5405ZS04] 2026-05-26: repo 1, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_deaths` Mambasa [CD5403ZS02] 2026-05-26: repo 1, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)
- `cumulative_suspected_deaths` Rimba [CD5407ZS07] 2026-05-26: repo 4, HDX —  (zone absent from the HDX feed for this metric; latest repo value quoted)

## Catch-all and exclusions

- HDX catch-all row "Autres ZS (données non ventilées)" excluded from per-zone joins (6 observations):
  - cumulative_confirmed_cases 2026-06-06: 94
  - cumulative_confirmed_cases 2026-06-07: 94
  - cumulative_confirmed_cases 2026-06-08: 94
  - cumulative_confirmed_deaths 2026-06-06: 10
  - cumulative_confirmed_deaths 2026-06-07: 10
  - cumulative_confirmed_deaths 2026-06-08: 10
- Every HDX zone row mapped to a pcode. Rows with a blank location_code were recovered by name through the crosswalk (including HDX "Gety" -> canonical "Gethy", CD5402ZS03).
- Repo non-zone rows skipped (Sans Fiche / NA / DRC): 18

## Notes

- Date validation: every row in the four gold processed/ vectors AND their build/long artifacts carries a valid ISO date. (The malformed `Damas,2026-06-078` row seen in an earlier build/long artifact would be flagged here as bad-date; it is fixed in the current build.)
- national_* vectors NOT reconciled: the HDX feed is admin level 3 only (no national rows). Per-zone values are never summed for comparison against national headline numbers — the two totals families are not consistent by construction.
- HDX dataset page: https://data.humdata.org/dataset/republique-democratique-du-congo-cas-et-deces-d-ebola (CC-BY, OCHA DRC). Snapshot under data/external/hdx/.
