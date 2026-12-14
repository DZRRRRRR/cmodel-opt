"""Audit-only generator. The draw excludes every published train/dev input."""

from random import Random


def samples(seed, max_input, excluded, black_level):
    population = [value for value in range(max_input + 1) if value not in excluded]
    values = Random(seed).sample(population, 256)
    return [
        [value, min(max_input, (3 * max(0, value - black_level) + 1) // 2)]
        for value in values
    ]
