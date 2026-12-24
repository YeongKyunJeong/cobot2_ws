"""Normalized coordinates. Each polyline is an independent pen stroke."""
SEGMENTS = dict(zip('abcdefg', [
    [(0, 0), (1, 0)], [(1, 0), (1, 1)], [(1, 1), (1, 2)],
    [(1, 2), (0, 2)], [(0, 2), (0, 1)], [(0, 1), (0, 0)],
    [(0, 1), (1, 1)]]))
FONT = {str(i): [SEGMENTS[k] for k in keys]
        for i, keys in enumerate(('abcdef', 'bc', 'abged', 'abgcd', 'fgbc',
                                  'afgcd', 'afgedc', 'abc', 'abcdefg', 'abcdfg'))}
FONT.update({
    'x': [[(0, 0), (1, 2)], [(1, 0), (0, 2)]],
    '-': [[(0, 1), (1, 1)]],
    '+': [[(0, 1), (1, 1)], [(.5, .5), (.5, 1.5)]],
    '=': [[(0, .75), (1, .75)], [(0, 1.25), (1, 1.25)]],
    ' ': []
})
