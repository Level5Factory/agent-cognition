"""How often chance alone makes a difference as large as the one that was seen."""

import random
from collections.abc import Sequence
from statistics import fmean

REAL = 0.05  # a difference counts as real if chance makes one of its size less often than this
NOTHING = "no difference that chance can't explain"
SHUFFLES = 10_000
LITTLE = 1e-12  # so that rounding does not make equal numbers differ


def of_groups(one: Sequence[float], two: Sequence[float]) -> float:
    """Deal the values of two groups into two groups at random, many times."""
    values, size, dice = [*one, *two], len(one), random.Random(0)
    seen = abs(fmean(one) - fmean(two)) - LITTLE
    times = 0
    for _ in range(SHUFFLES):
        dice.shuffle(values)
        times += abs(fmean(values[:size]) - fmean(values[size:])) >= seen
    return (times + 1) / (SHUFFLES + 1)


def of_pairs(differences: Sequence[float]) -> float:
    """Swap the two sides of each pair at random, many times."""
    dice = random.Random(0)
    seen = abs(sum(differences)) - LITTLE
    times = sum(abs(sum(one if dice.random() < 0.5 else -one for one in differences)) >= seen for _ in range(SHUFFLES))
    return (times + 1) / (SHUFFLES + 1)
