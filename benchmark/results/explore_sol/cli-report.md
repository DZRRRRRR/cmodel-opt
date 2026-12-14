# Exploration report for matf-arch

Phase audited. Completed rounds 3 / 3.
Baseline cost 63847.
Holdout seed commitment `4b331843bae8ff26ce1499fb3c444bc3ae481bb19d5a9205eb1ddc4f2778fa91`.

| Round | Slot | Candidate | Parent | Category | Cost | Develop MAE |
|---:|---:|---|---|---|---:|---:|
| 1 | 1 | c001 | original | exact | 49615 | 0 |
| 1 | 2 | c002 | original | bounded | 50575 | 0.17223 |
| 2 | 1 | c003 | c001 | error | — | — |
| 2 | 2 | c004 | c001 | error | — | — |
| 3 | 1 | c005 | c001 | exact | 48983 | 0 |
| 3 | 2 | c006 | c001 | bounded | 47734 | 0.14155 |

Locked c005 at cost 48983 by exact-preferred.

Audit retained c005 at cost 48983. Savings 23.28%.

Audit covered 80 pairs. Sample-exact result True.
