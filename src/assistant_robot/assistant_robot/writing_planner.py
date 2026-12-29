"""Board-local preview in mm. Independent of any robot pose."""
import argparse
from pathlib import Path

from .math_font import write_math
from .stroke_font import FONT

SUPERSCRIPT = {'²': '2', '³': '3'}


def glyphs(lines):
    if not lines or any(not s.strip() for s in lines):
        raise ValueError('EMPTY_LINE')
    groups = []
    for row, line in enumerate(lines):
        y = 15 + 40*row
        x = 15
        line = line.replace('^2', '²').replace('^3', '³')
        baseline = y + (6 if set(line) & set(SUPERSCRIPT) else 0)
        for index, ch in enumerate(line):
            if ch in SUPERSCRIPT:
                # 숫자나 문자 바로 뒤에만 거듭제곱을 쓴다.
                if not index or not (line[index-1].isascii() and line[index-1].isalnum()):
                    raise ValueError('UNSUPPORTED_GLYPH')
                glyph, size, top, advance = SUPERSCRIPT[ch], 6, y, 12
            elif ch in FONT:
                glyph, size, top, advance = ch, 12, baseline, 6 if ch == ' ' else 18
            else:
                raise ValueError('UNSUPPORTED_GLYPH')
            depth = max([2, *(j for stroke in FONT[glyph] for _, j in stroke)])
            if x + size > 285 or top + depth*size > 225:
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
    parser.add_argument('--font', choices=('math', 'block'), default='math')
    parser.add_argument('-o', default='board_preview.svg')
    args = parser.parse_args()
    path = Path(get_package_share_directory('assistant_robot'))/'config/teaching_points.yaml'
    print(f'P1 plane residual: {residual(yaml.safe_load(path.read_text())):.2f} mm')
    try:
        if args.font == 'math':
            strokes = [[p for section in stroke for p in section] for stroke in write_math(args.lines)]
        else:
            strokes = plan(args.lines)
    except ValueError as error:
        parser.error(str(error))
    Path(args.o).write_text(svg(strokes))
    print(f'PREVIEW ONLY: {len(strokes)} strokes -> {Path(args.o).resolve()}')
