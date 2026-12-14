"""Integer multilevel adaptive temporal filter for 10-bit luminance."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from benchmark.resource import cost
from ispopt.intcode import compile_body
from ispopt.kernel import Kernel


LEVEL_NOISE = (14, 8, 5)
BODY = Path(__file__).with_name("original.c")
MAX_PACKED = (128 << 20) | ((1 << 20) - 1)
SHAPE = (5, 5)


@dataclass
class Level:
    current: np.ndarray
    reference: np.ndarray
    confidence: np.ndarray
    inherited: np.ndarray
    temporal_delta: np.ndarray


def round_signed(numerator, denominator):
    return np.sign(numerator) * ((np.abs(numerator) + denominator // 2) // denominator)


def down(image):
    taps = np.array([1, 4, 6, 4, 1], dtype=np.int64)
    horizontal = sliding_window_view(np.pad(image, ((0, 0), (2, 2)), mode="edge"), 5, axis=1)
    weighted = horizontal @ taps
    vertical = sliding_window_view(np.pad(weighted, ((2, 2), (0, 0)), mode="edge"), 5, axis=0)
    return (vertical[::2, ::2] @ taps + 128) // 256


def expand(image, shape):
    y, x = np.indices(shape)
    y0, x0 = y // 2, x // 2
    y1 = np.minimum(y0 + 1, image.shape[0] - 1)
    x1 = np.minimum(x0 + 1, image.shape[1] - 1)
    return round_signed(
        (2-y % 2)*(2-x % 2)*image[y0, x0] + (y % 2)*(2-x % 2)*image[y1, x0]
        + (2-y % 2)*(x % 2)*image[y0, x1] + (y % 2)*(x % 2)*image[y1, x1],
        4,
    )


def patches(current, reference, cut):
    def window(image):
        padded = np.pad(image, 1, mode="edge")
        return sliding_window_view(padded, (3, 3)).reshape(-1, 9)

    inputs = np.zeros((current.size, SHAPE[0] * SHAPE[1]), dtype=np.int32)
    inputs[:, :9] = window(current)
    inputs[:, 9:18] = window(reference)
    inputs[:, 18] = cut
    return inputs


def make_kernel(body):
    header, _ = compile_body(body, *SHAPE)
    return Kernel(header, "candidate(p, arg)", pixels=SHAPE[0] * SHAPE[1], checked=True), header


def resource(header):
    # Packed contiguous features are provided by the fixed wrapper. They aren't image rows.
    header = header.replace("inline int candidate(", "__attribute__((always_inline)) inline int candidate(")
    levels = {}
    for t in LEVEL_NOISE:
        result = cost({"header": header, "entry": "candidate", "threshold": t}, SHAPE[0], bits=0)
        levels[str(t)] = {"total": result["total"], "breakdown": result["breakdown"]}
    return {"unit": "weighted_llvm_ir_proxy", "total": sum(level["total"] for level in levels.values()), "levels": levels}


def pyramid(image):
    fine = image.astype(np.int64)
    middle = down(fine)
    return fine, middle, down(middle)


def run(kernel, current, reference, *, disable=()):
    current, reference = np.asarray(current), np.asarray(reference)
    if current.ndim != 2 or current.shape != reference.shape or not current.size:
        raise ValueError("expected nonempty, equal-shaped two-dimensional frames")
    for image in (current, reference):
        if image.dtype.kind not in "iu" or image.min() < 0 or image.max() > 1023:
            raise ValueError("frames must contain integers in [0, 1023]")
    curr, ref = pyramid(current), pyramid(reference)
    delta_frame = curr[2] - ref[2]
    cut = (np.mean(np.abs(delta_frame)) >= 80 and
           (np.mean(np.abs(delta_frame) >= 64) >= 0.65 or abs(np.mean(delta_frame)) >= 65))
    features = []
    for a, b, t in zip(curr, ref, LEVEL_NOISE):
        packed = kernel(patches(a, b, cut), t).reshape(a.shape)
        if np.any((packed < 0) | (packed > MAX_PACKED)):
            raise ValueError("candidate returned an invalid packed result")
        features.append((packed & 1023, (packed >> 10) & 1023, packed >> 20))

    levels = []
    for level in (2, 1, 0):
        a, b, confidence = features[level]
        if cut or level in disable:
            confidence = np.zeros_like(confidence)
        diff = b - a
        if levels:
            parent = levels[-1]
            pa = expand(parent.current, a.shape)
            pb = expand(parent.reference, a.shape)
            # Replace only the parent's low-frequency contribution. Strong local
            # motion gates inherited history. Full confidence telescopes.
            inherited = np.minimum(256, 4*confidence)
            if level in disable:
                inherited = np.full_like(confidence, 256)
            coarse = round_signed(inherited * expand(parent.temporal_delta, a.shape), 256)
            detail = diff - (pb-pa)
            temporal_delta = coarse + round_signed(confidence * detail, 256)
        else:
            inherited = np.zeros_like(confidence)
            temporal_delta = round_signed(confidence * diff, 256)
        levels.append(Level(a, b, confidence, inherited, temporal_delta))
    final = levels[-1]
    return (final.current + final.temporal_delta).clip(0, 1023), tuple(reversed(levels)), bool(cut)
