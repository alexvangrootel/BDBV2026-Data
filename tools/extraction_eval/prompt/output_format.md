# Output format

You must produce TWO sections, in this order.

## Section 1 — extracted rows (fenced CSV block)

Emit exactly one fenced code block tagged `csv`, containing a header row
`metric,nom,date,value,evidence` followed by one row for every (metric, zone)
cell you would append to the processed CSVs for THIS sitrep's report date.

```
metric,nom,date,value,evidence
new_confirmed_cases,Bunia,2026-05-19,0,"zone table p2, Bunia row, col 'Nouveaux cas confirmés': 0"
...
```

Rules:

1. `metric` must be one of the 30 metric tokens below (these are the filename
   tokens of the processed CSVs — use the token, not the value-column name):

   Zone-level (one row per tracked health zone):
   - new_suspected_cases, cumulative_suspected_cases
   - new_confirmed_cases, cumulative_confirmed_cases
   - new_suspected_deaths, cumulative_suspected_deaths
   - cumulative_confirmed_deaths
   - new_contacts_listed, cumulative_contacts_traced
   - new_contacts_isolated, cumulative_contacts_isolated, contacts_seen
   - hospitalised, in_bed_previous_day, new_hosp_admissions,
     new_hosp_detainees, new_hosp_other, hosp_escaped
   - total_poe_screened, total_poe_passed, total_poe_sanitised,
     total_poe_hand_washing, total_poe_refused_screening,
     total_poe_refused_hand_washing

   National banner metrics (exactly one row, with `nom` = `DRC`):
   - national_cumulative_suspected_cases
   - national_cumulative_confirmed_cases
   - national_cumulative_suspected_deaths
   - national_cumulative_confirmed_deaths
   - national_suspected_cases_under_investigation (only if printed; added in sitrep 16)
   - national_suspected_cases_in_isolation (only if printed; added in sitrep 16)

2. `nom`: write health-zone names EXACTLY AS PRINTED in the PDF (e.g.
   "Mongbwalu", "Nyankunde"). Do not canonicalize spellings — the harness
   maps spellings to canonical names afterwards. Use `DRC` for the national
   banner rows. `Sans Fiche` / `NA` roll-up rows from the PDF tables keep
   those labels.

3. `date`: the report date ("Date de rapportage") of this sitrep, ISO
   `YYYY-MM-DD`, identical on every row. The user message tells you the
   report date to use.

4. `value`: an integer, or the literal string `ND`.
   - Use `ND` exactly as the protocol prescribes (zone tracked but blank /
     "ND" / absent from the table this sitrep). Never write 0 where the
     protocol says ND, and never write ND where the table prints 0.
   - Apply the carry-forward rules for cumulative metrics using the
     "current CSV state" provided in the user message (the rows already
     digitised from earlier sitreps), exactly as the protocol describes.
   - **Do not infer or guess a number you cannot ground in the source or
     derive by a protocol rule.** If a cell is illegible or ambiguous, write
     `ND` and flag it in the decision log instead of inventing a plausible
     value.

5. `evidence`: the provenance of the value, for the human-reviewer workflow.
   Wrap the field in CSV double quotes whenever it contains commas.
   - Transcribed values: the verbatim source text the number came from (the
     table-row fragment or banner text). When working from page images, give
     page + region + what you read, e.g.
     `"p4 zone table, Bunia row, col 'Nouveaux cas suspects': 29"`.
   - Derived values: a brief rule citation prefixed `derived:`, e.g.
     `"derived: carry-forward of 2026-05-18 value 12"` or
     `"derived: sum of zone new_confirmed 16+0"`.
   - Never leave evidence empty: an empty evidence field marks the value as
     unverifiable for review.

6. Emit a row for every (metric, zone) pair that the protocol says should be
   tracked at this date — including carried-forward cumulatives and ND rows —
   and for no others. If a metric block (e.g. hospitalisation, PoE) does not
   appear in this sitrep and has no tracked history requiring ND rows, omit
   that metric entirely.

## Section 2 — decision log

After the CSV block, write a markdown section starting with the exact
heading `## Decision log`. For each metric (or group of metrics) note the
judgment calls you made, mirroring the style of the worked sitrep-015
digitisation report: which source you used (banner vs zone table vs
carry-forward), ambiguities in the PDF, disagreements between zone sums and
national totals, illegible cells, etc. This section is stored for review and
is not scored (yet) — be candid about uncertainty.
