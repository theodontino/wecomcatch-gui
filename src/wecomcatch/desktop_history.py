"""Page alignment for both desktop archives. An anchor must reach the old tail."""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import NamedTuple


class Anchor(NamedTuple):
    start: int
    end: int
    length: int


def tail_anchor(left, right, *, key, compatible, minimum=4, boundary_only=False):
    """Locate an unambiguous contiguous suffix, optionally strictly at a page seam."""
    if min(len(left), len(right)) < minimum:
        return None
    old = [key(m) for m in left]
    new = [key(m) for m in right]
    candidates = []
    for end, last in enumerate(new, 1):
        if last != old[-1] or end < minimum:
            continue
        length = 0
        for i in range(1, min(len(old), end) + 1):
            if old[-i] != new[end - i] or not compatible(left[-i], right[end - i]):
                break
            length = i
        if length < minimum or (boundary_only and end != length):
            continue
        if len(set(old[-length:])) < 2:
            continue
        candidates.append(Anchor(end - length, end, length))
    if not candidates:
        return None
    best = max(candidates, key=lambda a: a.length)
    pattern = old[-best.length :]
    for seq in (old, new):
        positions = (
            i for i, x in enumerate(seq) if x == pattern[0] and seq[i : i + best.length] == pattern
        )
        if next(positions, None) is None or next(positions, None) is not None:
            return None
    return best


def stable_rounds(previous, changed):
    return 0 if changed else previous + 1


def walk_history(max_rounds, required_stable, advance):
    """Own the page budget and settling rule. The adapter verifies each UI read."""
    stable = 0
    for index in range(max_rounds):
        page, changed = advance(index, stable)
        stable = stable_rounds(stable, changed)
        settled = stable >= required_stable
        yield index, page, changed, stable, settled
        if settled:
            break


def checkpoint_start(baseline, window, *, key, compatible):
    """Return a unique, fully verified page position within the stored history."""
    if len(window) < 4 or len(window) > len(baseline):
        return None
    match = tail_anchor(window, baseline, key=key, compatible=compatible)
    if match and match.length == len(window):
        return match.start
    return None


def snapshot_mapping(existing_keys, snapshot_keys):
    """Map snapshot positions to existing positions in canonical order."""
    matcher = SequenceMatcher(a=existing_keys, b=snapshot_keys, autojunk=False)
    return {
        block.b + offset: block.a + offset
        for block in matcher.get_matching_blocks()
        for offset in range(block.size)
    }


class CheckpointIndex:
    """Index unique four-row starts without joining separate historical pieces."""

    def __init__(self, segments, *, key, compatible):
        self.key = key
        self.compatible = compatible
        self.positions = {}
        for segment in segments:
            keys = [key(m) for m in segment]
            for index in range(len(segment) - 3):
                start = tuple(keys[index : index + 4])
                self.positions[start] = None if start in self.positions else (segment, index)

    def locate(self, window):
        if len(window) < 4:
            return None
        start = tuple(self.key(m) for m in window[:4])
        if len(set(start)) < 4:
            return None
        found = self.positions.get(start)
        if not found:
            return None
        segment, index = found
        if index + len(window) > len(segment):
            return None
        if all(
            self.key(m) == self.key(segment[index + i]) and self.compatible(m, segment[index + i])
            for i, m in enumerate(window)
        ):
            return found
        return None
