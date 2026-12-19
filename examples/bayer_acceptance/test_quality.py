"""Synthetic acceptance fixtures with explicit Bayer-phase and defect controls."""

import json
from pathlib import Path
import unittest

import numpy as np

from examples.bayer_acceptance.quality import PATTERNS, assess


def policy(**overrides):
    config = json.loads(
        Path(__file__).with_name("quality.json").read_text(encoding="utf-8")
    )
    return {**config, **overrides}


def image(size=128):
    green = np.full((size, size), 300, dtype=np.uint16)
    # Isolated vertical step and horizontal step, plus fine 2D detail.
    green[: size // 3, size // 2 :] = 600
    green[size // 2 :, : size // 3] = 600
    y, x = np.indices(green.shape)
    diagonal_patch = (y < size // 3) & (x < size // 3) & (y + x >= size // 3)
    green[diagonal_patch] = 600
    checkerboard = (y >= size * 2 // 3) & (x >= size * 2 // 3)
    green[checkerboard] += (((x + y) % 2) * 80)[checkerboard].astype(np.uint16)
    return np.repeat(green[..., None], 3, axis=2)


def frame(reference, candidate=None, *, frame_id="fixture", pattern="RGGB"):
    return {
        "id": frame_id,
        "reference": reference,
        "candidate": reference if candidate is None else candidate,
        "pattern": pattern,
        "scene": "steps_and_checkerboard",
    }


class TestBayerQuality(unittest.TestCase):
    def test_exact_one_pass_all_patterns_are_finite_json(self):
        reference = image()
        frames = (
            frame(reference, frame_id=pattern, pattern=pattern) for pattern in PATTERNS
        )
        result = assess(frames, policy())
        self.assertEqual(result["count"], 4)
        self.assertTrue(result["passes"])
        self.assertTrue(result["exact"])
        self.assertEqual(result["error"], {"mae": 0, "p99": 0, "max": 0})
        self.assertEqual(
            result["metrics"]["psnr"],
            {
                "db": None,
                "worst_frame": None,
                "scope": "rgb_joint",
                "exact": True,
                "passes": True,
                "required": True,
            },
        )
        self.assertEqual(list(frames), [])
        json.dumps(result, allow_nan=False)

    def test_minor_interpolated_error_can_pass(self):
        reference = image()
        candidate = reference.copy()
        candidate[31, 64, 0] += 1
        result = assess(iter([frame(reference, candidate)]), policy())
        self.assertTrue(result["passes"])
        self.assertFalse(result["exact"])
        self.assertEqual(result["error"]["max"], 1)
        self.assertEqual(result["error"]["p99"], 0)

    def test_high_psnr_does_not_hide_neutral_edge_false_color(self):
        reference = image()
        candidate = reference.copy()
        candidate[31, 64, 0] += 10
        result = assess(iter([frame(reference, candidate)]), policy())
        self.assertGreater(result["metrics"]["psnr"]["db"], 50)
        self.assertTrue(result["metrics"]["psnr.R"]["passes"])
        self.assertGreater(result["metrics"]["false_color"]["max_10bit"], 6)
        self.assertEqual(result["metrics"]["false_color"]["p99_10bit"], 0)
        self.assertFalse(result["passes"])
        self.assertIn("false_color", result["failures"]["frames"]["fixture"])

    def test_neutral_edge_mask_comes_from_reference(self):
        reference = image()
        candidate = reference.copy()
        candidate[30:33, 63:66, 0] += 20
        result = assess(iter([frame(reference, candidate)]), policy())
        baseline = assess(iter([frame(reference)]), policy())
        self.assertEqual(
            result["frames"][0]["metrics"]["false_color"]["support"],
            baseline["frames"][0]["metrics"]["false_color"]["support"],
        )

    def test_directional_zipper_catches_alternating_edge_error(self):
        reference = image()
        candidate = reference.copy()
        candidate[9:32:2, 64, 0] += 8
        result = assess(iter([frame(reference, candidate)]), policy())
        self.assertGreater(result["metrics"]["psnr"]["db"], 50)
        self.assertIn("zipper.y", result["failures"]["frames"]["fixture"])
        self.assertNotIn("zipper.x", result["failures"]["frames"]["fixture"])
        self.assertNotIn("cfa_site.R.00", result["failures"]["frames"]["fixture"])

    def test_both_diagonal_tangents_detect_alternating_color_error(self):
        y, x = np.indices((128, 128))
        positions = np.arange(30, 50)
        for direction, center in ((1, 80), (-1, 10)):
            with self.subTest(direction=direction):
                reference = np.repeat(
                    np.where(y + direction * x >= center, 600, 300).astype(np.int32)[
                        ..., None
                    ],
                    3,
                    axis=2,
                )
                candidate = reference.copy()
                # Sites have equal row/column parity, so G is interpolated at each.
                candidate[positions, direction * (center - positions), 1] += np.where(
                    positions % 2 == 0, 8, -8
                )
                result = assess(iter([frame(reference, candidate)]), policy())
                self.assertGreater(result["metrics"]["psnr"]["db"], 50)
                self.assertEqual(result["metrics"]["zipper.diagonal"]["max_10bit"], 16)
                self.assertEqual(result["metrics"]["false_color"]["max_10bit"], 8)
                self.assertIn(
                    "zipper.diagonal", result["failures"]["frames"]["fixture"]
                )
                self.assertIn("false_color", result["failures"]["frames"]["fixture"])
                legacy_policy = policy()
                del legacy_policy["diagonal_edges"]
                legacy = assess(iter([frame(reference, candidate)]), legacy_policy)
                self.assertNotIn("zipper.diagonal", legacy["metrics"])
                self.assertEqual(legacy["metrics"]["false_color"]["support"], 0)

    def test_texture_protects_high_frequency_reference_detail(self):
        reference = image()
        candidate = reference.copy()
        candidate[97, 96, 0] += 24
        result = assess(iter([frame(reference, candidate)]), policy())
        self.assertGreater(result["metrics"]["psnr"]["db"], 50)
        self.assertIn("texture", result["failures"]["frames"]["fixture"])
        self.assertNotIn("false_color", result["failures"]["frames"]["fixture"])

    def test_cfa_sites_cover_both_green_phases_for_all_patterns(self):
        reference = image()
        for pattern in PATTERNS:
            with self.subTest(pattern=pattern):
                candidate = reference.copy()
                expected = set()
                for index, site in enumerate(pattern):
                    row, col = divmod(index, 2)
                    candidate[64 + row, 64 + col, "RGB".index(site)] += 1
                    expected.add(f"cfa_site.{site}.{row}{col}")
                result = assess(
                    iter([frame(reference, candidate, pattern=pattern)]), policy()
                )
                self.assertEqual(set(result["failures"]["frames"]["fixture"]), expected)
                self.assertTrue(result["metrics"]["psnr"]["passes"])

    def test_border_defect_counts_once_at_corner(self):
        reference = image()
        candidate = reference.copy()
        candidate[0, 0, 2] += 10
        result = assess(iter([frame(reference, candidate)]), policy())
        self.assertEqual(
            result["frames"][0]["metrics"]["border"]["support"], 4 * 128 - 4
        )
        self.assertIn("border", result["failures"]["frames"]["fixture"])

    def test_exact_strict_psnr_boundary_and_worst_frame(self):
        reference = image(100)[:40] // 4
        # 40*100*3 samples at 8 bits. SSE 7803 gives exactly a 10^5 ratio.
        candidates = []
        for squared_error in (7802, 7803, 7804):
            candidate = reference.copy()
            candidate.reshape(-1)[:squared_error] += 1
            candidates.append(frame(reference, candidate, frame_id=str(squared_error)))
        result = assess(iter(candidates), policy(bit_depth=8))
        reports = [report["metrics"]["psnr"] for report in result["frames"]]
        self.assertEqual([report["passes"] for report in reports], [True, False, False])
        self.assertEqual(reports[1]["db"], 50)
        self.assertEqual([report["samples"] for report in reports], [12000] * 3)
        self.assertEqual([report["sse"] for report in reports], [7802, 7803, 7804])
        self.assertEqual(result["frames"][1]["metrics"]["psnr.G"]["samples"], 4000)
        self.assertEqual(result["frames"][1]["metrics"]["psnr.G"]["sse"], 2601)
        self.assertGreater(reports[0]["db"], 50)
        self.assertLess(reports[2]["db"], 50)
        self.assertEqual(result["metrics"]["psnr"]["db"], reports[2]["db"])

    def test_optional_channel_guard_blocks_below_limit_despite_joint_pass(self):
        reference = image()
        candidate = reference.copy()
        candidate[..., 0] += 4
        permissive_limits = {"p99_limit_10bit": 4, "max_limit_10bit": 4}
        config = policy(
            false_color=permissive_limits,
            cfa_site=permissive_limits,
            border=permissive_limits,
        )
        result = assess(iter([frame(reference, candidate)]), config)
        self.assertTrue(result["metrics"]["psnr"]["passes"])
        self.assertLess(result["metrics"]["psnr.R"]["db"], 50)
        self.assertEqual(set(result["failures"]["frames"]["fixture"]), {"psnr.R"})
        config["require_channel_psnr"] = False
        result = assess(iter([frame(reference, candidate)]), config)
        self.assertTrue(result["passes"])
        self.assertFalse(result["metrics"]["psnr.R"]["required"])

    def test_green_mode_scores_only_green_and_discloses_missing_color(self):
        reference = image()[..., 1]
        result = assess(iter([frame(reference)]), policy(mode="green"))
        self.assertTrue(result["passes"])
        self.assertEqual(result["metrics"]["psnr"]["scope"], "green")
        self.assertEqual(result["frames"][0]["metrics"]["psnr"]["samples"], 128**2)
        self.assertEqual(result["frames"][0]["metrics"]["psnr"]["sse"], 0)
        self.assertEqual(result["metrics"]["false_color"]["status"], "not_applicable")
        self.assertNotIn("psnr.R", result["metrics"])
        self.assertEqual(
            {
                name
                for name in result["frames"][0]["metrics"]
                if name.startswith("cfa_site.")
            },
            {"cfa_site.G.01", "cfa_site.G.10"},
        )
        with self.assertRaisesRegex(ValueError, "shape"):
            assess(iter([frame(reference)]), policy())

    def test_missing_support_blocks_even_exact_frames(self):
        reference = np.full((16, 16, 3), 300, dtype=np.uint16)
        result = assess(iter([frame(reference)]), policy())
        self.assertTrue(result["exact"])
        self.assertFalse(result["passes"])
        self.assertEqual(
            result["failures"]["coverage"]["texture"], ["insufficient support (0 < 8)"]
        )
        self.assertEqual(
            result["frames"][0]["metrics"]["texture"]["coverage"], "no_coverage"
        )
        self.assertTrue(result["frames"][0]["passes"])
        self.assertIsNone(result["metrics"]["texture"]["max_10bit"])
        self.assertEqual(result["metrics"]["zipper.diagonal"]["support"], 0)
        self.assertEqual(
            result["metrics"]["zipper.diagonal"]["coverage"], "insufficient"
        )
        self.assertIn("zipper.diagonal", result["failures"]["coverage"])
        self.assertFalse(assess(iter(()), policy())["passes"])

    def test_support_accumulates_and_unsupported_frame_is_allowed(self):
        reference = image()
        flat = np.full(reference.shape, 300, dtype=np.uint16)
        frames = iter([frame(reference), frame(flat, frame_id="flat")])
        result = assess(frames, policy())
        self.assertTrue(result["passes"])
        self.assertTrue(result["frames"][1]["passes"])
        self.assertEqual(
            result["frames"][1]["metrics"]["false_color"]["coverage"], "no_coverage"
        )
        coverage = result["frames"][0]["metrics"]["zipper.y"]["support"]
        config = policy(min_support=coverage + 1)
        frames = (frame(reference, frame_id=str(index)) for index in range(2))
        result = assess(frames, config)
        self.assertEqual(result["metrics"]["zipper.y"]["support"], 2 * coverage)
        self.assertNotIn("zipper.y", result["failures"].get("coverage", {}))

    def test_invalid_policy_rejected_before_frames(self):
        with self.assertRaisesRegex(ValueError, "unknown quality policy fields"):
            assess(iter(()), policy(bitdepth=12))
        with self.assertRaisesRegex(ValueError, "unknown quality policy limits"):
            assess(iter(()), policy(zipper={"p99_limit": 2}))
        with self.assertRaisesRegex(ValueError, "psnr_gt_db"):
            assess(iter(()), policy(psnr_gt_db=49))
        with self.assertRaisesRegex(ValueError, "diagonal_edges"):
            assess(iter(()), policy(diagonal_edges="true"))

    def test_range_checks_before_signed_arithmetic(self):
        reference = image().astype(np.uint64) * 64
        candidate = reference.copy()
        candidate[31, 64, 0] -= 64
        result = assess(iter([frame(reference, candidate)]), policy(bit_depth=16))
        self.assertTrue(result["passes"])
        self.assertEqual(result["error"]["max"], 64)
        self.assertAlmostEqual(
            result["metrics"]["false_color"]["max_10bit"], 64 * 1023 / 65535
        )
        candidate[0, 0, 0] = 65536
        with self.assertRaisesRegex(ValueError, "input values"):
            assess(iter([frame(reference, candidate)]), policy(bit_depth=16))


if __name__ == "__main__":
    unittest.main()
