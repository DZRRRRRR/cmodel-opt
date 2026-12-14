# Equal-budget MATF exploration experiment

Each stage has four independent groups, direct1, system1, direct2 and system2. The comparisons pair groups with the same number. Every group uses the released graph evaluator, port and integer C rules, development corpus, resource proxy, quality gates, graph decoder, duplicate detection and cheapest passing lock policy. There are three rounds with two proposals submitted as a batch per round. Duplicates, invalid proposals, compiler errors and failed development quality gates consume their slots. Each group locks one graph. If a locked graph fails holdout, the original is retained with zero savings.

Each model may read this file, the public source and resource rules in benchmark/matf_arch, its own requests and returned feedback, and its own group folder. It may write proposal files only in its group folder and use the commands below for its assigned group. It must avoid other groups, private evaluator ledgers, historical experiments and their outputs, unapproved evaluation or compiler runs, and historical or current holdout data. The private wrapper ledger lives outside all group folders and retains supporting diagnostics for the independent audit. Workspace access is governed by this blind-test protocol.

The system arm gets the released exploration plan and structured development evidence. The direct arm designs from the same public material and receives its own candidates' status, raw errors, aggregate development MAE/P99/max, pass/fail, and total cost. Its request has no planner strategy or structured diagnosis. Both arms receive the same original graph and public original resource components.

## Assigned group commands

Run from repository root. Replace GROUP with the assigned group. The wrapper constrains filenames to the group's directory .runs/explore_ab/A/GROUP/. The request and complete graph are JSON data.

```sh
python3 -m benchmark.explore_ab ask A GROUP --output ask1.json
python3 -m benchmark.explore_ab graph A GROUP original --output original.json
python3 -m benchmark.explore_ab sample A GROUP train
python3 -m benchmark.explore_ab sample A GROUP dev
# Write both proposals into .runs/explore_ab/A/GROUP/proposal1.json.
python3 -m benchmark.explore_ab tell A GROUP proposal1.json
# Repeat ask and tell with new filenames for rounds 2 and 3.
python3 -m benchmark.explore_ab status A GROUP
python3 -m benchmark.explore_ab graph A GROUP c001 --output parent.json
python3 -m benchmark.explore_ab lock A GROUP
```

One proposal entry contains parent, hypothesis and either a complete graph or structural edits. The ask payload shows the exact response contract. The graph command can retrieve any valid earlier graph for the assigned group by ID, irrespective of the strategy's parent suggestions. Use resume A GROUP only after interruption of an accepted batch. The lock command requires all six slots and returns the original when no candidate both passed development and reduced cost.

The independent operator prepares A once and commits the released source baseline and the new stage seed before any group runs. All groups are locked before the operator uses the shared 80-pair holdout. The exact development frontier is recorded separately, without extra holdout evaluation. B requires a completed A audit and an independently frozen planner revision and seed. It uses new groups, the same evaluator and the same budget.
