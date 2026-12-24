"""Minimize board travel while preserving character order and board entry."""
from math import dist
from .writing_planner import glyphs, plan


def optimize(lines):
    groups = glyphs(lines)
    if not groups:
        raise ValueError('no strokes')
    entry = groups[0][0][0]
    # Each glyph has at most seven edges. The cheapest prefix ending at
    # a given point dominates other prefixes with the same visited edges.
    frontier = {entry: (0., ())}
    for group in groups:
        states = [{} for _ in range(1 << len(group))]
        states[0] = frontier
        for mask, ends in enumerate(states[:-1]):
            for last, (cost, path) in ends.items():
                for i, edge in enumerate(group):
                    bit = 1 << i
                    if mask & bit:
                        continue
                    dest = states[mask | bit]
                    for segment in (edge, edge[::-1]):
                        a, b = segment[0], segment[-1]
                        if not path and a != entry:
                            continue
                        # A disjoint stroke needs a lift and descent. Use
                        # the air trial's shorter 5 mm each way in both modes.
                        join = bool(path) and last == a
                        extra = 0 if join or not path else 10 + dist(last, a)
                        if b in dest and dest[b][0] <= cost + extra:
                            continue
                        route = (path[:-1] + (path[-1]+segment[1:],)
                                 if join else path + (segment,))
                        dest[b] = cost + extra, route
        frontier = states[-1]
    end = min(frontier, key=lambda pt: frontier[pt][0]+dist(pt, entry))
    return list(frontier[end][1])


def travel(strokes, lift):
    """Board-local mm from 20 mm above entry back to the same point."""
    ink = sum(dist(a, b) for s in strokes for a, b in zip(s, s[1:]))
    gaps = sum(dist(a[-1], b[0]) for a, b in zip(strokes, strokes[1:]))
    return ink + gaps + dist(strokes[-1][-1], strokes[0][0]) + 20 + 2*lift*len(strokes)


def report(lines):
    raw, route = plan(lines), optimize(lines)
    return (f'보드 구간 예상값 | 획 {len(raw)} → {len(route)} | '
            f'air {travel(raw, 5):.1f} → {travel(route, 5):.1f} mm | '
            f'write {travel(raw, 10):.1f} → {travel(route, 10):.1f} mm')
