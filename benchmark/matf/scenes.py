"""Reproducible independent short synthetic sequences with known clean targets."""

from dataclasses import dataclass

import numpy as np


SEEDS = {"train": 13071073, "dev": 33098203}
SCENES = ("read_noise", "static_texture", "translation", "reveal", "local_motion", "flash", "scene_cut", "border")
COUNTS = {"train": 2, "dev": 3, "holdout": 5}


@dataclass
class Frame:
    scene: str
    sequence: int
    current: np.ndarray
    reference: np.ndarray
    clean: np.ndarray
    moving: np.ndarray
    previous_clean: np.ndarray


def sequence(scene, index, rng):
    h, w = rng.integers([27, 33], [40, 47])
    y, x = np.indices((h, w))
    dx, dy = (int(k) for k in rng.integers(1, 4, 2))
    phase = rng.uniform(0, 6)
    level = int(rng.integers(280, 500))
    read_noise = float(rng.uniform(9, 17))
    cy, cx = int(h//2) + int(rng.integers(-3, 4)), int(w//2) + int(rng.integers(-4, 5))

    def background(py, px):
        return level + 38*np.cos(0.3*px + phase) + 22*np.sin(0.51*py + phase) + (px > w//2)*85

    def make(n):
        shown_object = np.zeros((h, w), dtype=bool)
        base = background(y, x)
        if scene == "read_noise":
            base = np.full_like(base, level)
        elif scene == "static_texture":
            base += 23*np.sin(1.41*x + 0.97*y + phase)
        elif scene == "translation":
            base = background(y - dy*n, x - dx*n)
        elif scene in ("reveal", "local_motion"):
            offset = 0 if scene == "reveal" else (n-1)*(dx+1)
            left = cx + offset - w//7
            shown_object = (abs(y - cy) < h//5) & (x >= left) & (x < left + w//4)
            if scene == "reveal" and n > 0:
                shown_object &= x > cx + dx*n
            base = np.where(shown_object, 760 + 29*np.sin(0.63*y), base)
        elif scene == "flash":
            base += 200 if n == 1 else 0
        elif scene == "scene_cut":
            if n > 0:
                base = 715 - 52*np.cos(0.39*y + phase) + 53*(x > 2*w//3)
        elif scene == "border":
            base = np.where((x < 3) | (y >= h-3), 1018, base)
            base = np.where((x > w-4) | (y < 2), 5, base)
            base[:1, :2] = 1023
        return np.rint(base).clip(0, 1023).astype(np.int64), shown_object

    clean = [make(n) for n in range(3)]
    noisy = [np.rint(frame + rng.normal(0, read_noise, frame.shape)).clip(0, 1023).astype(np.int64)
             for frame, _ in clean]
    result = []
    for n in (1, 2):
        cur, cur_obj = clean[n]
        prev, prev_obj = clean[n-1]
        moving = np.abs(cur-prev) >= 32
        if scene in ("reveal", "local_motion"):
            moving = prev_obj & ~cur_obj if scene == "reveal" else cur_obj ^ prev_obj
        if scene == "border":
            moving = np.zeros_like(moving)
        result.append(Frame(scene, index, noisy[n], noisy[n-1], cur, moving, prev))
    return result


def samples(split, holdout_seed=None):
    if split == "holdout":
        if holdout_seed is None:
            raise ValueError("holdout requires the auditor's committed seed")
        seed = holdout_seed
    else:
        seed = SEEDS[split]
    roots = np.random.SeedSequence(seed).spawn(len(SCENES)*COUNTS[split])
    return [frame for k, root in enumerate(roots)
            for frame in sequence(SCENES[k//COUNTS[split]], k, np.random.default_rng(root))]
