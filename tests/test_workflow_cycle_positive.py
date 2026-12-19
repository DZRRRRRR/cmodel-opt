"""Drive the qualification grid through the real controller with synthetic sealed outcomes."""

from copy import deepcopy
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_workflow_promotion as fixtures

from ispopt.workflow import autonomous, cycle, evolution, promotion, verification
from ispopt.workflow.assurance import readiness
from ispopt.workflow.project import ASSETS, Project, digest, protocol_hash


SOURCE = "a" * 64
SOURCE_LINEAGE = {
    "complete": True,
    "families": ["b" * 64],
    "originals": ["c" * 64],
    "baselines": ["d" * 64],
}
HISTORY = [
    (
        SOURCE,
        "system-01",
        [
            {
                "round": 1,
                "records": [
                    {
                        "id": "r1a1",
                        "proposal": {
                            "action": "program",
                            "purpose": "A synthetic point law.",
                            "target": {
                                "kind": "node",
                                "node": "point",
                                "bindings": {"x": "p[0]"},
                                "variables": {"x": [0, 3]},
                            },
                            "tolerance": 0,
                            "code": "result = x",
                        },
                        "evidence": {
                            "status": "supported",
                            "checked": 4,
                            "max_error": 0,
                            "violating_rows": 0,
                            "witness": None,
                        },
                    }
                ],
                "engineering": [],
            }
        ],
        SOURCE_LINEAGE,
    )
]


def write(path, data):
    path.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")


class PositiveCycleTest(unittest.TestCase):
    def test_reference_grid_qualifies_activates_and_resumes(self):
        with TemporaryDirectory(prefix="qualified-cycle-") as directory:
            self.run_grid(Path(directory).resolve())

    def run_grid(self, root):
        sizes = (
            (1280, 720, "primary"),
            (1920, 1088, "primary"),
            (1919, 1081, "unaligned"),
        )
        points = list(product(("denoise", "sharpen"), (8, 10), sizes))
        evaluations = []
        declared = {}
        for module, depth, (width, height, category) in points:
            owner = root / f"{module}-{depth}-{width}"
            owner.mkdir()
            (owner / "adapter.py").write_text(
                "raise AssertionError('no adapter execution in this fixture')\n"
            )
            assets = {role: f"{role}.txt" for role in ASSETS}
            for role, name in assets.items():
                (owner / name).write_text(
                    f"synthetic {module} {depth} {width} {role}\n"
                )
            declared[owner] = fixtures.profile(module, depth, width, height, category)
            config = {
                "version": 1,
                "mode": "comparison",
                "intent": "exploration",
                "adapter": "trusted:adapter.py:create",
                "assets": assets,
                "strategy": "research",
                "budget": {"rounds": 1, "batch": 2, "repeats": 1},
                "selection": "exact-preferred",
                "leadResearch": {
                    "version": 2,
                    "brief": f"Synthetic {module} point law.",
                    "lead": "openai-compatible",
                    "reviewer": "openai-compatible",
                    "maxActionsPerRound": 6,
                },
            }
            for repeat in (1, 2):
                fallback = owner / f"fallback-{repeat}.json"
                write(fallback, config)
                evaluations.append({"fallback": fallback.relative_to(root).as_posix()})

        (root / "previous").mkdir()
        workspace, plan = root / "workspace", root / "cycle.json"
        write(
            plan,
            {
                "version": 1,
                "provider": "openai-compatible",
                "activation": "active.json",
                "sources": [{"run": "previous", "sha256": SOURCE}],
                "evaluations": evaluations,
            },
        )
        env = {
            f"ISPOPT_{scope}OPENAI_{key}": val
            for scope in ("", "LEAD_", "REVIEWER_")
            for key, val in {
                "URL": "http://127.0.0.1:1/unused",
                "MODEL": f"{scope}fixed-fixture",
                "API_KEY": "local-test-placeholder",
            }.items()
        }
        generated = {}
        receipts = {}
        stop_at = "evaluation-03-candidate"
        interrupted = False
        prepare_stop = "evaluation-03-fallback"
        prepare_interrupted = False
        prepare_log = []
        dispatches = []
        substituted_baseline = None
        fixture = fixtures.PromotionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)

        def seal(destination, data):
            files = verification._FILES | {"nodes.json"}
            destination.mkdir()
            for name in files:
                write(destination / name, data.get(name, {}))
            checksum = destination / "SHA256SUMS"
            checksum.write_text(
                "".join(
                    f"{digest(destination / name)}  {name}\n" for name in sorted(files)
                ),
                encoding="ascii",
            )
            receipts[destination] = digest(checksum)
            return receipts[destination]

        def read_fixture_delivery(run, manifest, provider, trust, **options):
            nonlocal interrupted, prepare_interrupted
            self.assertTrue(trust and options["require_pilot"])
            self.assertEqual(options["isolation"], "sandbox")
            project = Project.load(manifest)
            identity = autonomous.preview_identity(project, provider)
            role = "candidate" if run.name.endswith("candidate") else "fallback"
            lead = autonomous._research_card(project.config["leadResearch"])
            source_hashes = project.frozen()
            protocol = protocol_hash(project.config, source_hashes)
            runtime = {
                key: digest(Path(autonomous.__file__).parent / key)
                for key in autonomous.STRATEGY_SOURCES
            }
            implementation = autonomous.strategy_implementation_hash(
                project.config, {**source_hashes, **runtime}
            )
            self.assertEqual(
                identity["strategyHash"],
                autonomous.lead_strategy_hash(implementation, lead),
            )

            def task_identity(card):
                card["protocolHash"] = protocol
                card["leadResearch"] = lead
                card["provider"]["fingerprint"] = identity["providerFingerprint"]
                card["identity"]["strategyImplementationHash"] = implementation
                card["identity"]["sources"].update(
                    {key: source_hashes[key] for key in ASSETS}
                )
                if substituted_baseline and project.directory == next(
                    reversed(declared)
                ):
                    card["identity"]["baselineHash"] = substituted_baseline
                autonomous._admit(card)
                return card

            if options.get("prepare_only"):
                prepare_log.append(run.name)
                if run.name == prepare_stop and not prepare_interrupted:
                    prepare_interrupted = True
                    raise autonomous.Blocked("interrupted")
                return task_identity(
                    fixtures.task_card(
                        declared[project.directory], identity["strategyHash"], "sandbox"
                    )
                )
            destination = run.with_name(run.name + "-delivery")
            if destination not in receipts:
                dispatches.append(run.name)
                if run.name == stop_at and not interrupted:
                    interrupted = True
                    raise autonomous.Blocked("interrupted")
                fixture.data[role]["strategyHash"] = identity["strategyHash"]
                data = fixture.write_ref(
                    role,
                    declared[project.directory],
                    len(generated),
                    delta=12 if role == "candidate" else 9,
                )
                data["nodes.json"]["readiness"] = readiness(
                    task_identity(data["task-card.json"])
                )
                data["delivery.json"]["protocolHash"] = protocol
                run.mkdir()
                seal(destination, data)
                generated[destination] = data
            return {
                "execution": "delivered",
                "sha256sums_sha256": receipts[destination],
            }

        def verified(path, *, expected_sha256):
            files, pin = verification._read_bundle(path, expected_sha256)
            self.assertEqual(pin, receipts[path])
            self.assertEqual(
                json.loads(files["task-card.json"])["intent"], "exploration"
            )
            return {
                "passed": True,
                "version": 2,
                "trust": "external_digest_match",
                "intent": "exploration",
                "comparison": "complete",
            }

        with (
            patch.dict("os.environ", env, clear=True),
            patch.object(evolution, "_histories", return_value=HISTORY) as histories,
            patch.object(autonomous, "execute", side_effect=read_fixture_delivery),
            patch.object(verification, "verify_delivery", side_effect=verified),
            patch.object(promotion, "verify_delivery", side_effect=verified),
        ):
            stopped = cycle.run(plan, workspace, trust=True)
            self.assertEqual(
                (stopped["slot"], stopped["reason"]), (prepare_stop, "interrupted")
            )
            self.assertEqual(dispatches, [])
            checkpoint_path = workspace / "qualification" / "campaign.json"
            checkpoint = json.loads(checkpoint_path.read_text())
            self.assertEqual(checkpoint["reserved"], prepare_log)
            self.assertEqual(list(checkpoint["prepared"]), sorted(prepare_log[:-1]))

            modified = deepcopy(checkpoint)
            modified["prepared"]["evaluation-01-candidate"] = "e" * 64
            write(checkpoint_path, modified)
            with self.assertRaisesRegex(ValueError, "prepared task changed"):
                cycle.run(plan, workspace, trust=True)
            self.assertEqual(dispatches, [])
            write(checkpoint_path, checkpoint)

            stopped = cycle.run(plan, workspace, trust=True)
            self.assertEqual(stopped["reason"], "interrupted")
            self.assertEqual(stopped["slot"], stop_at)
            self.assertEqual(len(generated), 4)
            self.assertEqual(
                len(json.loads(checkpoint_path.read_text())["prepared"]), 48
            )
            self.assertFalse((next(iter(declared)) / "active.json").exists())

            result = cycle.run(plan, workspace, trust=True)
            self.assertEqual(
                result["decision"],
                "promote",
                {k: result[k] for k in ("candidate", "fallback")},
            )
            self.assertEqual(result["proposed"]["entries"], 1)
            for role in ("candidate", "fallback"):
                self.assertTrue(result[role]["qualified"])
                self.assertEqual(result[role]["verified_deliveries"], 24)
                self.assertEqual(len(result[role]["modules"]), 2)
                self.assertTrue(
                    all(not module["gaps"] for module in result[role]["modules"])
                )
                for module in result[role]["modules"]:
                    self.assertEqual(len(module["workpoints"]), 6)
                    self.assertTrue(
                        all(
                            point["delivery_count"] == 2
                            for point in module["workpoints"]
                        )
                    )
            self.assertEqual(len(receipts), 48)
            active = Path(result["activation"]["path"])
            self.assertEqual(active.name, "active.json")
            self.assertEqual(digest(active), result["activation"]["sha256"])
            self.assertEqual(Project.load(active).config["mode"], "single")
            self.assertEqual(
                autonomous.preview_identity(Project.load(active), "openai-compatible"),
                result["selected"],
            )
            self.assertEqual(cycle.run(plan, workspace, trust=True), result)
            self.assertEqual(len(receipts), 48)
            self.assertEqual(len(dispatches), 49)
            self.assertEqual(dispatches.count(stop_at), 2)

            with (
                patch.dict(
                    "os.environ",
                    {"ISPOPT_REVIEWER_OPENAI_URL": "http://127.0.0.1:2/unused"},
                ),
                self.assertRaisesRegex(ValueError, "provider identities changed"),
            ):
                cycle.run(plan, workspace, trust=True)
            self.assertEqual(len(dispatches), 49)

            # A new bundle and holdout commitment do not make reused samples independent.
            matrix = Path(result["matrix"])
            altered = json.loads(matrix.read_text())
            first, second = (
                generated[matrix.parent / item["path"]]
                for item in altered["candidate"]["deliveries"][:2]
            )
            sample_set = first["nodes.json"]["trace"]["audit"][0]["sampleSetHash"]
            for row in second["nodes.json"]["trace"]["audit"]:
                row["sampleSetHash"] = sample_set
            duplicate_delivery = matrix.with_name("reused-samples")
            altered["candidate"]["deliveries"][1] = {
                "path": duplicate_delivery.name,
                "sha256": seal(duplicate_delivery, second),
            }
            altered_path = matrix.with_name("duplicate.json")
            write(altered_path, altered)
            duplicate = promotion.promote(altered_path)
            self.assertEqual(duplicate["decision"], "rollback")
            self.assertIn(
                "reused_holdout_sample_set",
                {item["reason"] for item in duplicate["candidate"]["invalid_evidence"]},
            )
            self.assertIn(
                "workpoint_independent_repeats_insufficient",
                {
                    gap
                    for module in duplicate["candidate"]["modules"]
                    for gap in module["gaps"]
                },
            )

            # A candidate cannot be activated when the fallback has no qualifying matrix.
            altered = json.loads(matrix.read_text())
            altered["fallback"]["deliveries"] = altered["fallback"]["deliveries"][:1]
            write(altered_path, altered)
            blocked = promotion.promote(altered_path)
            self.assertEqual(blocked["decision"], "blocked")
            self.assertIsNone(blocked["selected"])
            self.assertTrue(blocked["candidate"]["qualified"])

            first_owner = next(iter(declared))
            first_profile = declared[first_owner]
            for label, lineage, reason in (
                (
                    "reused-family",
                    {
                        **SOURCE_LINEAGE,
                        "families": [first_profile["originalFamilyHash"]],
                    },
                    "research_evaluation_overlap",
                ),
                (
                    "relabeled-original",
                    {
                        **SOURCE_LINEAGE,
                        "originals": [digest(first_owner / "original.txt")],
                    },
                    "research_evaluation_overlap",
                ),
                (
                    "relabeled-baseline",
                    {
                        **SOURCE_LINEAGE,
                        "baselines": [
                            fixtures.token(first_profile["moduleId"] + "-normalized")
                        ],
                    },
                    "research_evaluation_overlap",
                ),
                (
                    "missing-lineage",
                    {"complete": False, "families": [], "originals": []},
                    "requires_complete_research_lineage",
                ),
            ):
                with self.subTest(lineage=label):
                    history = deepcopy(HISTORY)
                    histories.return_value = [(*history[0][:3], lineage)]
                    excluded = json.loads(plan.read_text())
                    excluded["activation"] = f"{label}.json"
                    excluded_plan = root / f"cycle-{label}.json"
                    write(excluded_plan, excluded)
                    if label in ("reused-family", "relabeled-baseline"):
                        result_excluded = cycle.run(
                            excluded_plan, root / label, trust=True
                        )
                        self.assertEqual(result_excluded["decision"], "blocked")
                        self.assertEqual(result_excluded["reason"], reason)
                    else:
                        with self.assertRaisesRegex(ValueError, reason):
                            cycle.run(excluded_plan, root / label, trust=True)
                    self.assertFalse((first_owner / excluded["activation"]).exists())
                    self.assertEqual(len(dispatches), 49)
            histories.return_value = HISTORY

            for reason, substituted_baseline in (
                (
                    "cross_family_original_or_baseline_reuse",
                    fixtures.token(first_profile["moduleId"] + "-normalized"),
                ),
                ("research_evaluation_overlap", SOURCE_LINEAGE["baselines"][0]),
            ):
                with self.subTest(late_failure=reason):
                    separate = json.loads(plan.read_text())
                    separate["activation"] = f"{reason}.json"
                    alternate_plan = root / f"cycle-{reason}.json"
                    write(alternate_plan, separate)
                    prior_dispatches = list(dispatches)
                    prior_preparations = len(prepare_log)
                    blocked = cycle.run(alternate_plan, root / reason, trust=True)
                    self.assertEqual(blocked["reason"], reason)
                    self.assertEqual(blocked["slot"], "evaluation-23-candidate")
                    self.assertEqual(len(prepare_log) - prior_preparations, 45)
                    self.assertEqual(dispatches, prior_dispatches)
                    self.assertFalse((first_owner / separate["activation"]).exists())
            substituted_baseline = None

            original = active.parent / "original.txt"
            original.write_text("changed frozen input\n")
            with self.assertRaisesRegex(ValueError, "changed"):
                cycle.run(plan, workspace, trust=True)
            self.assertEqual(len(generated), 48)
            self.assertEqual(digest(active), result["activation"]["sha256"])


if __name__ == "__main__":
    unittest.main()
