# Verify an offline delivery

Run the verifier against the finished delivery directory. It reads the published bundle and uses no model, compiler, adapter instance, raw holdout or private ledger.

```bash
python3 -m ispopt.workflow verify /path/to/run-delivery
python3 -m ispopt.workflow verify /path/to/run-delivery --format markdown
python3 -m ispopt.workflow verify /path/to/run-delivery --require-improvement --expected-sha256 TRUSTED_DIGEST
python3 -m ispopt.workflow verify /path/to/run-delivery --require-pilot --expected-sha256 TRUSTED_DIGEST
```

Supply the published **SHA-256 of the bytes of `SHA256SUMS`** through a trusted channel. The file contains separate hashes of the delivery's contents. To publish the outer digest from a trusted source, run `shasum -a 256 /path/to/run-delivery/SHA256SUMS`. The command accepts upper- or lowercase hex.

Without a trusted digest, verification checks internal consistency and detects accidental or partial alteration. Someone who controls the entire bundle can rewrite both the evidence and the checksums. A trusted digest binds the inspected bytes to the copy the trusted source identified. The checksum mechanism provides neither a digital signature nor independent measurement, and the recorded savings are in the task's cost-proxy unit.

Studio verification parses the HTML and compares its embedded data with the checked Studio JSON. It rejects additional scripts and certain active markup, without executing the bundled viewer or assessing what its code might render. Use the CLI result or the verified Markdown report as the independent decision display. Use a trusted digest when you need to identify the original distributable viewer.

## JSON and exit status

The JSON result includes `valid` for bundle verification, `passed` for the requested gate, `decision`, `improved`, `groups`, `comparison` and an `errors` list with stable codes. The Markdown format displays the same decision. Errors omit archive content and local filenames supplied by the caller.

| Exit | Meaning |
| --- | --- |
| 0 | The bundle verifies and meets the requested gate. |
| 1 | Verification failed. Inspect `errors[0].code`. |
| 2 | The command-line arguments are invalid. |
| 3 | The bundle verifies and at least one requested gate was unmet. |

A valid exploratory run records an improvement when at least one cheaper candidate was retained after passing independent acceptance. Each group shows its actual retained version, acceptance outcome, effective cost, and any recorded percent savings. A rollback records the original baseline and zero savings. If independent evaluation of the original is unavailable, its effective cost and savings are reported as null. Smoke runs still exercise the verification path and exit 3 when asked to demonstrate exploration improvement. Comparison status is independent of a per-group improvement. An unavailable comparison supplies no A/B conclusion.

`--require-pilot` checks engineering integration eligibility. It requires a verified v2 bundle, an external digest match, all frozen readiness checks met, and passing independent acceptance in every group. All groups must report the same valid digest identifying the samples actually used for independent acceptance, including when there is only one group. A seed commitment alone does not identify the measured sample set. Comparison runs also require complete pairs. A qualifying run may retain the original. Combine both flags to require engineering eligibility and a retained-cost improvement. The JSON `pilot` object and Markdown output name unmet conditions, readiness gaps, affected groups, and reasons for unpaired repeats. Hardware signoff requires its own evidence.

## Evidence covered

The read-only `calibration_queue` reports verified candidate measurements that exceed the frozen relative cost uncertainty limit. Each entry has the group, candidate ID, graph hash, optional structure hash, uncertainty method, observed relative uncertainty, and limit. These candidates cannot enter cost ranking with the recorded measurements. An entry identifies evidence for calibration and does not change the delivery or run another evaluation.

JSON reports `{"status":"not_configured"}` for legacy deliveries or a missing uncertainty limit, and `{"status":"configured","candidates":[]}` when a verified delivery had a limit and no verified exceedance. An invalid delivery reports `null`. The Markdown report shows the same queue and states.

- Exact v1 file set or the v2 file set with `nodes.json`, stable checksum records, safe file types and optional external digest match.
- Agreement of the delivery and card identity, group strategy and baseline, rounds and slots, attempt classifications, lock policy, independent sample and error evidence, final retention and recomputed savings.
- Recomputed pair coverage and comparisons. Per-group acceptance stays inspectable when the pair evidence is insufficient.
- Agreement of the Studio case, card, attempt positions, recorded acceptance, and HTML dataset with the structured evidence. V2 also checks the proposal graph topology and the node evidence.
- Markdown review and task-card evidence rendered from the published data.

Common fixed error codes include `invalid_file_set`, `unsafe_file`, `file_digest_mismatch`, `trusted_digest_mismatch`, `invalid_json`, `budget_mismatch`, `invalid_lock`, `invalid_acceptance`, `invalid_comparison`, `invalid_studio`, `studio_embedding_mismatch`, `invalid_node_evidence`, and `no_improvement`.
