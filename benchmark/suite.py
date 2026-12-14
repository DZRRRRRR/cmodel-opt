"""Frozen synthetic ISP task definitions and independent NumPy outputs."""

from pathlib import Path

import numpy as np

TASKS = {
    "gauss5": {
        "size": 5, "max_mae": 1.5, "max_error": 10,
        "description": "5×5 separable binomial low-pass, Q8 rounded once at the output.",
    },
    "bayer-green": {
        "size": 5, "max_mae": 0.75, "max_error": 12,
        "description": "Green interpolation at an R/B Bayer site, with directional gradients and color correction.",
    },
    "median3": {
        "size": 3, "max_mae": 0.4, "max_error": 12,
        "description": "Median of a 3×3 neighborhood, preserving the unsigned 10-bit sample range.",
    },
}
REFS = Path(__file__).resolve().parent / "refs"
BITS = 10
T = 0
TRAIN_DEV_COUNTS = {"train": 768, "dev": 512}
SCENES = (
    "flat_read_noise", "smooth_ramp", "vertical_edge", "horizontal_edge",
    "oblique_edge", "periodic_texture", "sparse_impulse", "dense_impulse",
    "high_contrast", "clipped_gradient",
)
PEAK = 2**BITS - 1


def samples(module, seed, n):
    """Each scene has the same count and its own randomly generated parameters."""
    rng = np.random.default_rng(seed)
    size = TASKS[module]["size"]
    shape = n, size, size
    y, x = np.indices((size, size)) - size // 2
    level = rng.integers(0, PEAK + 1, (n, 1, 1))
    low = rng.integers(0, 512, (n, 1, 1))
    high = rng.integers(512, PEAK + 1, (n, 1, 1))
    offset = rng.uniform(-1.7, 1.7, (n, 1, 1))
    theta = rng.uniform(0, 2 * np.pi, (n, 1, 1))
    signs = rng.choice([-1, 1], (n, 1, 1))
    sloping = x * np.cos(theta) + y * np.sin(theta)
    extreme = rng.choice([0, PEAK], shape)
    noisy_flat = level + rng.normal(0, 2.5, shape)
    smooth = level + 28 * sloping
    edge = lambda pos: np.where(pos > offset, low, high)
    values = [
        noisy_flat,
        smooth,
        edge(x * signs),
        edge(y * signs),
        edge(sloping),
        smooth + 240 * np.sin(sloping * rng.uniform(0.7, 3.1, (n, 1, 1)) + theta),
        np.where(rng.random(shape) < 0.08, extreme, smooth),
        np.where(rng.random(shape) < 0.38, extreme, smooth),
        rng.integers(0, PEAK + 1, shape),
        rng.choice([70, 950], (n, 1, 1)) + 180 * sloping,
    ]
    if module == "bayer-green":
        # Independent offsets/slopes for the non-green color planes on an R/B-site mosaic.
        chroma = rng.integers(-160, 161, (n, 2, 1, 1))
        chroma_slope = rng.integers(-30, 31, (n, 2, 1, 1))
        mask = ((x + y) % 2 == 0)
        c0 = mask & (x % 2 == 0)
        c1 = mask & ~c0
        color = c0 * (chroma[:, 0] + chroma_slope[:, 0] * sloping)
        color += c1 * (chroma[:, 1] + chroma_slope[:, 1] * sloping)
        values = [v + color if i in (1, 2, 3, 4, 5, 9) else v for i, v in enumerate(values)]
    return np.rint(np.concatenate(values)).clip(0, PEAK).astype(np.int64), np.repeat(SCENES, n)


def golden(module, p):
    if module == "gauss5":
        weights = np.array([1, 4, 6, 4, 1])
        return ((p * np.outer(weights, weights)).sum((1, 2)) + 128) // 256
    if module == "median3":
        return np.partition(p.reshape(len(p), 9), 4, axis=1)[:, 4]
    # The arrays' second axis is direction (horizontal, vertical).
    near = np.stack((p[:, 2, (1, 3)], p[:, (1, 3), 2]), axis=1)
    far = np.stack((p[:, 2, (0, 4)], p[:, (0, 4), 2]), axis=1)
    correction = 2 * p[:, 2, 2, None] - far.sum(2)
    gradient = np.abs(np.diff(near, axis=2)[..., 0]) + np.abs(correction)
    lifted = 2 * near.sum(2) + correction
    use = gradient == gradient.min(1, keepdims=True)
    divisor = 4 * use.sum(1)
    return (((lifted * use).sum(1) + divisor // 2) // divisor).clip(0, PEAK)


def dataset(module, split_seeds, split_counts):
    result = {}
    for split, seed in split_seeds.items():
        p, labels = samples(module, seed, split_counts[split])
        result.update({split: p, f"{split}_gold": golden(module, p), f"{split}_scene": labels})
    return result
