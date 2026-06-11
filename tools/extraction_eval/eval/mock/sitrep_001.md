```csv
metric,nom,date,value
contacts_seen,Mongbwalu,2026-05-14,ND
cumulative_confirmed_cases,Mongbwalu,2026-05-14,0
cumulative_confirmed_deaths,Mongbwalu,2026-05-14,ND
cumulative_contacts_isolated,Mongbwalu,2026-05-14,ND
cumulative_contacts_traced,Mongbwalu,2026-05-14,82
cumulative_suspected_cases,Mongbwalu,2026-05-14,ND
cumulative_suspected_deaths,Mongbwalu,2026-05-14,57
national_cumulative_confirmed_cases,RDC,2026-05-14,8
national_cumulative_confirmed_deaths,DRC,2026-05-14,4
national_cumulative_suspected_cases,DRC,2026-05-14,246
national_cumulative_suspected_deaths,DRC,2026-05-14,0
new_confirmed_cases,Mongbwalu,2026-05-14,0
new_contacts_isolated,Mongbwalu,2026-05-14,ND
new_contacts_listed,Mongbwalu,2026-05-14,82
new_suspected_deaths,Mongbwalu,2026-05-14,57
new_suspected_cases,Bunia,2026-05-14,5
```

## Decision log

Mock output for harness verification. Deliberate deviations from gold:

- Zone name written as the PDF spelling "Mongbwalu" everywhere — the scorer
  must canonicalize it to "Mongbalu" via aliases.csv.
- One national row uses "RDC" instead of "DRC" — must canonicalize via
  EXTRA_ALIASES.
- `national_cumulative_suspected_deaths` = 0 where gold has ND — must score
  as a VALUE ERROR (ND never matches 0).
- `new_suspected_cases,Mongbalu` row omitted — must count as a recall miss.
- Spurious `new_suspected_cases,Bunia` row added — must count as a precision
  miss.

Expected: 15 matched keys, 14 value-correct (one ND/0 error), 1 false
positive, 1 false negative.
