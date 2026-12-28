"""표지와 아이콘을 만든다. scene.cpp가 그린 뇌와 로봇팔에 글자를 얹어 web/에 저장한다.

실행: python3 design/cover_source/make_cover.py [그림 원본을 둘 폴더]  (처음 한 번은 도는 뇌를 그리느라 20분쯤 걸린다)
필요한 것: g++, ffmpeg, rsvg-convert, numpy, opencv, fontTools, Noto Serif/Sans CJK, C059 글꼴
"""
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTCollection, TTFont

HERE = Path(__file__).parent
WEB = HERE.parents[1] / 'web'
SCALE, WIDTH, HEIGHT = 2.5, 1600, 2250
# 도는 뇌: 표지에서 차지하는 자리(왼쪽, 위), 배율, 장면의 크기, 한 바퀴의 장면 수, 1초에 보일 장면 수
SPOT, ZOOM, FRAME, TURNS, RATE = (55, 120), 1.1, (605, 539), 720, 30
# 화면마다 빛 번짐의 세기, 그림자의 진하기, 글자 색(제호, 제목, 작은 글씨, 강조)
THEMES = {'night': (1, .55, ('#fff', '#fff', '#c3cde2', '#e3bb6c')), 'day': (.2, .28, ('#0b1f4d', '#0b1630', '#3c4a66', '#80560f'))}
NAVY, GOLD = '#0b1738', '#e3bb6c'
NOTO = '/usr/share/fonts/opentype/noto/'


def korean(name):
    """묶음 글꼴 파일에서 한국어 글꼴을 고른다."""
    return next(f for f in TTCollection(NOTO + name).fonts if f['name'].getDebugName(1).endswith('CJK KR'))


SERIF, SANS = korean('NotoSerifCJK-Bold.ttc'), korean('NotoSansCJK-Bold.ttc')
LATIN = TTFont('/usr/share/fonts/opentype/urw-base35/C059-Bold.otf')


def measure(font, words, size, gap=0):
    """글자를 늘어놓은 너비를 잰다."""
    glyphs, names = font.getGlyphSet(), font.getBestCmap()
    return sum(glyphs[names[ord(c)]].width * size / font['head'].unitsPerEm + gap for c in words) - gap


def write(font, words, size, x, y, color, gap=0, fat=0, tall=1):
    """글자를 선으로 바꿔 SVG 조각을 만든다. fat은 덧붙일 굵기, tall은 세로로 늘일 비율이다."""
    glyphs, names, k = font.getGlyphSet(), font.getBestCmap(), size / font['head'].unitsPerEm
    path = SVGPathPen(glyphs, ntos=lambda v: f'{v:.1f}'.rstrip('0').rstrip('.'))
    for c in words:
        glyph = glyphs[names[ord(c)]]
        glyph.draw(TransformPen(path, (k, 0, 0, -k * tall, x, y)))
        x += glyph.width * k + gap
    return f'<path fill="{color}" stroke="{color}" stroke-width="{fat}" d="{path.getCommands()}"/>'


def layer(body):
    """SVG 조각을 그림으로 바꿔 색과 투명도로 나눈다."""
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 900" width="640" height="900">{body}</svg>'
    png = subprocess.run(['rsvg-convert', '-w', str(WIDTH)], input=svg.encode(), capture_output=True, check=True).stdout
    image = cv2.imdecode(np.frombuffer(png, 'u1'), -1).astype('f4') / 255
    return image[..., 2::-1], image[..., 3:]


def render(folder):
    """scene.cpp로 멈춘 그림과 도는 뇌를 그려 (멈춘 그림, 장면들)을 돌려준다. 이미 그린 것이 있으면 다시 쓴다."""
    still, spin, program = folder / 'still.f4', folder / 'spin.f4', folder / 'scene'
    subprocess.run(['g++', '-O3', '-march=native', '-ffast-math', '-fopenmp', HERE / 'scene.cpp', '-o', program], check=True)
    for path, options in ((still, ['still', SCALE, 3]), (spin, ['spin', ZOOM, 2, TURNS, 1])):
        if not path.exists():
            with path.with_suffix('.part').open('wb') as output:
                subprocess.run([program, *map(str, options)], stdout=output, check=True)
            path.with_suffix('.part').rename(path)
    return (np.fromfile(still, 'f4').reshape(HEIGHT, WIDTH, 4),
            np.memmap(spin, 'f4', 'r').reshape(-1, FRAME[1], FRAME[0], 4))


def film(light):
    """계산한 밝기를 화면에 보이는 색으로 바꾼다."""
    return np.clip(light * (2.51 * light + .03) / (light * (2.43 * light + .59) + .14), 0, 1) ** (1 / 2.2)


def over(under, top):
    """투명한 그림 위에 다른 그림을 얹는다. 둘 다 (색, 투명도)다."""
    alpha = top[1] + under[1] * (1 - top[1])
    return (top[0] * top[1] + under[0] * under[1] * (1 - top[1])) / np.maximum(alpha, 1e-4), alpha


def save(path, picture, size, box=None):
    """그림을 잘라 줄이고 투명도를 살려 저장한다."""
    image = np.concatenate([picture[0][..., ::-1] * picture[1], picture[1]], 2)
    if box:
        left, top, right, bottom = (int(v * SCALE) for v in box)
        image = image[top:bottom, left:right]
    image = cv2.resize(image.astype('f4'), size, interpolation=cv2.INTER_AREA)
    image[..., :3] /= np.maximum(image[..., 3:], 1e-4)
    cv2.imwrite(str(path), (np.clip(image, 0, 1) * 255).round().astype('u1'), [cv2.IMWRITE_WEBP_QUALITY, 90])


def develop(image, scale, power):
    """그린 밝기에 빛 번짐을 더해 화면 색의 로봇 그림과 그 그림자를 만든다."""
    light, alpha = image[..., :3], image[..., 3:]
    bright = np.maximum(light - .85 * alpha, 0)
    glow = np.clip(sum(cv2.GaussianBlur(bright, (0, 0), k * scale) for k in (3, 10, 30)) * .3, 0, 1) * power
    strength = glow.max(2, keepdims=True)
    body = 1 - (1 - film(light / np.maximum(alpha, 1e-3))) * (1 - glow)
    shadow = cv2.GaussianBlur(alpha[..., 0], (0, 0), 9 * scale)[..., None]
    return over((body, alpha), (glow / np.maximum(strength, 1e-4), strength * (1 - alpha))), shadow


def page(path, robot, shade, colors):
    """로봇 그림에 글자를 얹어 표지 한 장을 투명 배경으로 만든다."""
    title, ink, small, gold = colors
    size = 100 * 572 / measure(LATIN, 'Doorain', 100, -5)
    side, lead = 'AI 로봇 과외', '학생의 성적 향상을 위한 '
    back = write(LATIN, 'DOORAIN TEACHER', 12, 38, 36, small, 2.2)
    back += write(SANS, side, 12, 602 - measure(SANS, side, 12, .4), 36, small, .4)
    back += write(LATIN, 'Doorain', size, 33, 184, title, -5 * size / 100, 1.2, 1.2)
    front = write(SERIF, '약점을 찾고,', 19, 40, 612, ink, 0, .3) + write(SERIF, '다시 풀게 한다', 19, 40, 638, ink, 0, .3)
    front += write(SANS, '취약점 분석 · 힌트 · 판서 풀이', 11.5, 40, 660, small, .2)
    front += write(SERIF, '두레인 선생님', 82, 34, 788, ink, -4, 1.6)
    front += f'<path d="M38 806H548" stroke="{gold}" stroke-width="3" stroke-linecap="round"/>'
    front += write(SERIF, lead, 25, 38, 850, ink, 0, .2)
    front += write(SERIF, '최고의 과외', 25, 38 + measure(SERIF, lead, 25), 850, gold, 0, .4)
    color, cover = layer(back)
    save(path, over(over((color * (1 - shade), cover), robot), layer(front)), (1138, 1600))


def spin(path, frames, power, depth):
    """도는 뇌를 투명한 움직이는 그림으로 저장한다. 아래와 오른쪽 끝은 멈춘 로봇팔에 이어지도록 흐리게 한다."""
    width, height = FRAME[0] // 2 * 2, FRAME[1] // 2 * 2
    y, x = np.mgrid[0:height, 0:width] / ZOOM
    edge = (np.clip((490 - y) / 25, 0, 1) * np.clip((549 - x) / 15, 0, 1) * np.clip(x / 5, 0, 1))[..., None]
    encoder = subprocess.Popen(
        ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', f'{width}x{height}', '-r', str(RATE), '-i', '-',
         '-filter_complex', '[0]split[c][m];[c]format=yuv420p[color];[m]alphaextract[alpha]', '-map', '[color]', '-map', '[alpha]',
         '-c:v', 'libaom-av1', '-cpu-used', '6', '-row-mt', '1', '-crf', '30', '-b:v', '0', '-still-picture', '0', '-loop', '0', path], stdin=subprocess.PIPE)
    for frame in frames:
        robot, shadow = develop(np.asarray(frame, 'f4'), ZOOM, power)
        color, alpha = over((np.zeros_like(robot[0]), depth * .8 * shadow), robot)
        image = np.concatenate([color, alpha], 2)[:height, :width]
        image[..., 3:] *= edge
        encoder.stdin.write((np.clip(image, 0, 1) * 255).round().astype('u1').tobytes())
    encoder.stdin.close()
    if encoder.wait():
        raise RuntimeError('ffmpeg가 움직이는 그림을 만들지 못했다.')


def main(folder):
    """낮과 밤 표지, 도는 뇌, 로봇만 있는 그림, 이름과 아이콘을 차례로 만든다."""
    still, frames = render(folder)
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH] / SCALE
    arm = ((y >= SPOT[1] + 465) | (x >= SPOT[0] + 534))[..., None]
    for name, (power, depth, colors) in THEMES.items():
        robot, shadow = develop(still, SCALE, power)
        page(WEB / f'cover-{name}.webp', robot, depth * shadow, colors)
        page(WEB / f'cover-{name}-arm.webp', (robot[0], robot[1] * arm), 0, colors)
        spin(WEB / f'brain-{name}.avif', frames, power, depth)
        if name == 'night':
            save(WEB / 'robot.webp', robot, (560, 670), (60, 145, 620, 815))
            save(WEB / 'robot-arm.webp', (robot[0], robot[1] * arm), (560, 670), (60, 145, 620, 815))

    size = 100 * 108 / measure(LATIN, 'Doorain', 100, -4)
    name = write(LATIN, 'Doorain', size, 2, 24, '#fff', -4 * size / 100, .3)
    (WEB / 'wordmark.svg').write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 112 28">{name}</svg>\n')
    # 작은 아이콘에서는 그림이 뭉개지므로 제호의 첫 글자와 금색 밑줄만 쓴다.
    letter = write(LATIN, 'D', 76, 48 - measure(LATIN, 'D', 76) / 2, 67, '#fff')
    (WEB / 'icon.svg').write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><rect width="96" height="96" rx="20" fill="{NAVY}"/>'
        f'{letter}<path d="M21 80H75" stroke="{GOLD}" stroke-width="6" stroke-linecap="round"/></svg>\n')


if __name__ == '__main__':
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp()))
