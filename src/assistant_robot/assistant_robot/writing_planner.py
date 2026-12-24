"""Board-local preview in mm. Independent of any robot pose."""
import argparse
from pathlib import Path

from .stroke_font import FONT


def glyphs(lines):
    if not lines or any(not s.strip() for s in lines):
        raise ValueError('EMPTY_LINE')
    groups = []
    for row, line in enumerate(lines):
        y = 15 + 40*row
        x = 15
        line = line.replace('^2', '²')
        baseline = y + (6 if '²' in line else 0)
        for index, ch in enumerate(line):
            if ch == '²':
                if not index or line[index-1] not in '0123456789x':
                    raise ValueError('UNSUPPORTED_GLYPH')
                glyph, size, top, advance = '2', 6, y, 12
            elif ch in FONT:
                glyph, size, top, advance = ch, 12, baseline, 6 if ch == ' ' else 18
            else:
                raise ValueError('UNSUPPORTED_GLYPH')
            if x + size > 285 or top + 2*size > 225:
                raise ValueError('OUT_OF_BOARD')
            if FONT[glyph]:
                groups.append([[(x+size*i, top+size*j) for i, j in stroke]
                               for stroke in FONT[glyph]])
            x += advance
    return groups


def plan(lines):
    return [stroke for group in glyphs(lines) for stroke in group]


def svg(strokes):
    items = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 240">',
             '<rect width="300" height="240" fill="white"/>',
             '<g fill="none" stroke="#164c59" stroke-width="1.6" stroke-linecap="round">']
    for stroke in strokes:
        pts = ' '.join(f'{x:g},{y:g}' for x, y in stroke)
        items.append(f'<polyline points="{pts}"/>')
    return '\n'.join(items + ['</g></svg>'])


def main():
    import yaml
    from ament_index_python.packages import get_package_share_directory
    from .board_calibration import residual
    parser = argparse.ArgumentParser()
    parser.add_argument('lines', nargs='+')
    parser.add_argument('-o', default='board_preview.svg')
    args = parser.parse_args()
    path = Path(get_package_share_directory('assistant_robot'))/'config/teaching_points.yaml'
    print(f'P1 plane residual: {residual(yaml.safe_load(path.read_text())):.2f} mm')
    try:
        strokes = plan(args.lines)
    except ValueError as error:
        parser.error(str(error))
    Path(args.o).write_text(svg(strokes))
    print(f'PREVIEW ONLY: {len(strokes)} strokes -> {Path(args.o).resolve()}')
