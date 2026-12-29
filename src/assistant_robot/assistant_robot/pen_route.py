"""Minimize board travel while preserving character order and board entry."""
from math import cos, dist, radians, sin
from .math_font import write_math
from .writing_planner import glyphs, plan


def drag(stroke, clock):
    """직선으로만 된 획을 펜촉이 끌리는 방향으로 긋게 뒤집는다. 밀면 펜촉이 걸려 선이 떨린다.

    펜 윗부분이 기운 쪽으로 움직이면 끌기다. 곡선이 있는 획은 글자 모양을 위해 그대로 둔다.
    """
    if any(len(section) > 2 for section in stroke):
        return stroke
    turn = radians(90-30*clock)
    (x0, y0), (x1, y1) = stroke[0][0], stroke[-1][-1]
    # 페이지 y는 아래로 증가한다.
    pull = -(x1-x0)*cos(turn)+(y1-y0)*sin(turn)
    return stroke if pull >= -1e-6 else [section[::-1] for section in stroke[::-1]]


def pen_strokes(lines, cfg):
    """설정한 글씨체의 획을 구간 목록으로 반환한다. 점이 둘이면 직선, 더 많으면 곡선 구간이다."""
    font = cfg.get('font', 'block')
    if font == 'math':
        strokes = write_math(lines, float(cfg['font_size']), float(cfg['font_min_size']),
                             right=float(cfg.get('page_right', 285)))
        clock = cfg.get('pen_tip_clock')
        return strokes if clock is None else [drag(stroke, float(clock)) for stroke in strokes]
    if font != 'block':
        raise ValueError(f'font는 math 또는 block이어야 함: {font}')
    strokes = [[[a, b] for a, b in zip(s, s[1:])] for s in optimize(lines)]
    if max(p[0] for s in strokes for section in s for p in section) > float(cfg.get('page_right', 285)):
        raise ValueError('OUT_OF_BOARD')
    return strokes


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
                        # 5 mm each way as its cost.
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
            f'write {travel(raw, 10):.1f} → {travel(route, 10):.1f} mm')
