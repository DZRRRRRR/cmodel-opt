"""Verify the archived exploration ledger without running an evaluator or using a seed."""

from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
# Support invocation by file path from a checkout without an editable install.
sys.path.insert(0, str(ROOT.parents[2]))

from benchmark.matf_arch.graph import validate  # noqa: E402
from ispopt.explore.decode import decode, dump  # noqa: E402


def read(name):
    return json.loads((ROOT / name).read_text())


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def fingerprint(value):
    return sha256(dump(value).encode()).hexdigest()


def verify():
    ledger = read("ledger.json")
    baseline = read("baseline.json")
    assert fingerprint(baseline) == ledger["baseline"]["hash"]
    assert sum(ledger["baseline"]["resource_components"].values()) == ledger["baseline"]["cost"]
    by_id = {a["id"]: a for a in ledger["attempts"]}
    known = {"original": baseline}
    eligible = {"exact": [], "bounded": []}
    assert len(ledger["rounds"]) == ledger["limits"]["rounds"]
    for index, rnd in enumerate(ledger["rounds"], 1):
        assert rnd["round"] == index
        proposal = ROOT / rnd["proposal"]
        assert file_hash(proposal) == rnd["proposal_source_sha256"]
        candidates = read(rnd["proposal"])["candidates"]
        assert len(candidates) == len(rnd["attempts"]) == ledger["limits"]["batch"]
        earlier = dict(known)
        for slot, (ident, candidate) in enumerate(zip(rnd["attempts"], candidates, strict=True), 1):
            row = by_id[ident]
            assert (row["round"], row["slot"]) == (index, slot)
            parent, hypothesis, graph = decode(candidate, earlier)
            assert parent == row["parent"] and hypothesis == row["hypothesis"]
            known[ident] = validate(graph)
            assert fingerprint(known[ident]) == row["hash"]
            if "evaluation" in row:
                e = row["evaluation"]
                assert sum(row["diagnostics"]["resource_components"].values()) == e["cost"]
                if e["passes"]:
                    assert row["category"] == ("exact" if e["exact"] else "bounded")
                    eligible[row["category"]].append((e["cost"], e["error"]["mae"], ident))
            else:
                assert row["category"] == "error" and row["reason"]
        observed = {k: min(v)[2] if v else None for k, v in eligible.items()}
        assert observed == rnd["leaders_after"]
    assert len(known) - 1 == len(by_id)
    lock = ledger["locked"]
    assert lock["policy"] == "exact-preferred" and lock["require_exact"] is True
    assert min(eligible["exact"]) == (lock["cost"], 0, lock["id"])
    graph = read("locked-c005.json")
    assert graph == known[lock["id"]] and fingerprint(graph) == lock["hash"]
    audit = ledger["audit"]
    assert audit["locked"] == lock and audit["retained"] == lock["id"]
    assert audit["retained_cost"] == audit["evaluation"]["cost"] == lock["cost"]
    assert audit["status"] == "complete" and audit["evaluation"]["passes"] and audit["evaluation"]["exact"]
    assert audit["frame_pairs"] == 80 and all(x == 0 for x in audit["evaluation"]["error"].values())
    assert abs(audit["fraction_savings"] - (1 - lock["cost"] / ledger["baseline"]["cost"])) < 1e-12
    for line in (ROOT / "SHA256SUMS").read_text().splitlines():
        digest, name = line.split("  ", 1)
        assert file_hash(ROOT / name) == digest
    print(f"Verified {len(by_id)} graph hashes, three round leaders, lock {lock['id']} and reported audit summary.")


if __name__ == "__main__":
    verify()
