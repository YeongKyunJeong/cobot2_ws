"""답의 꼴이 정해져 있지 않은 문제에서 학생이 쓴 마지막 답을 읽어 정답과 견준다. ROS와 OCR 모델을 직접 부르지 않는다.

방정식의 'x=3'이나 ○, ×가 아니라 수, 식, 소인수분해, 등식, 좌표, 말로 답하는 문제다. 처음 보는 유형도 여기서 채점한다.
식만 인쇄된 문제는 writing이 사진에서 가른 글씨를, 문장으로 된 문제는 마지막 문장 뒤에 쓴 글을 읽는다. 사진마다 따로 읽어 투표한다.
"""
import re
from collections import Counter

from assistant_ai.compare import BROKEN, canon, is_same, plain, split_values
from assistant_ai.equation import evaluate
from assistant_ai.factor import split_primes
from assistant_ai.merge import merge_shots
from assistant_ai.tail import find_given, read_tail
from assistant_ai.vote import pick_shots, tidy, vote_solved
from assistant_ai.writing import find_down, split_cut

HEAD = re.compile(r'^\s*(?:정?답|풀이|따라서|그러므로|그래서|즉|∴)\s*[:=]?\s*')  # 답 앞에 쓰는 말
PRINTED = re.compile(r'^\[?\s*\d{0,2}\s*[~-]\s*\d\d\s*\]|[Ⅰ-Ⅻ]')  # 글씨 조각에 섞여 든 다음 안내문과 단원 이름
SCORE = re.compile(r'맞[힌은]|개수')  # 쪽의 맨 아래에 인쇄된 점수 칸
SENTENCE = re.compile(r'(?:[시지세][오요]|[다까가라요])\s*[.?]|[가-힣]\s*\?|[시지세][오요](?=\s*(?:\n|$))')  # 인쇄된 문장의 끝
POWER = re.compile(r'\^\d+')
MOST_HANGUL = 4  # 식만 인쇄된 문제의 글씨에 한글이 이보다 많은 줄은 책에 인쇄된 것이다. '제4사분면'은 4자다


def clean(text, most=MOST_HANGUL):
    """글씨 조각에서 읽은 글에서 학생이 쓴 줄만 남긴다. 한글이 most보다 많은 줄, 다음 안내문, 계산 순서의 ①②, 지운 자국에서 읽힌 한자는 뺀다.

    '=-22'의 '='이 '-'로 읽혀 '--22'가 되기도 한다. '-'를 두 번 쓰는 답은 없으므로 앞의 것을 '='로 고친다.
    """
    text = re.sub(r'[①-⑳\u4e00-\u9fff]', '', tidy(text, 0))
    text = re.sub(r'\(\s*\)', '', text)
    lines = [HEAD.sub('', line).strip(' .∴') for line in text.split('\n') if not PRINTED.search(line.strip()) and len(re.findall('[가-힣]', line)) <= most]
    return '\n'.join(re.sub('^--', '=-', line) for line in lines if re.search(r'[\w○×]', line))


def mend_signs(text):
    """괄호 안의 '='를 '-'로 고친다. 계산식의 괄호 안에는 등호가 없다. 흐린 사진에서는 '(-1/4)'이 '(=1/4)'로 읽힌다."""
    depth, mended = 0, ''
    for sign in text:
        depth += (sign == '(') - (sign == ')')
        mended += '-' if sign == '=' and depth > 0 else sign
    return mended


def split_equals(rows):
    """계산하는 식 바로 옆에 '=7'을 붙여 쓰면 식과 함께 잘린다. 인쇄된 식에는 등호가 없으므로 등호부터 학생이 쓴 것으로 옮긴다. rows는 read_halves의 결과다.

    절반이 안 되는 사진에만 있는 등호는 '÷(-2)'를 '=(-2)'로 잘못 읽은 것이므로 그 뒤를 버린다. 답을 안 쓴 문제를 틀렸다고 하지 않기 위해서다.
    """
    rows = [(mend_signs(printed).partition('='), written) for printed, written in rows]
    real = 2 * sum(bool(sign) for (_, sign, _), _ in rows) > len(rows)
    return tuple((front, '\n'.join(filter(None, [f'={back}', written])) if sign and real else written) for (front, sign, back), written in rows)


def group_shots(shots, config):
    """겹칠 사진을 묶음으로 나눈다. 묶음마다 기준이 되는 사진(맨 앞)이 다르고, 사진이 넉넉하면 서로 다른 사진을 쓴다. 끝에는 한 장짜리 묶음을 붙인다."""
    picked, count = [shot for shot in pick_shots(shots, config) if shot.photo is not None], config['read_photos']
    groups = []
    for first in range(min(count, len(picked))):
        rest = picked[first + count::count] if len(picked) >= 3 * count else [*picked[:first], *picked[first + 1:]]
        groups.append([picked[first], *rest][:config['merge_photos']])
    return groups + [[shot] for shot in picked[:config['max_photos'] - count]]


def mend_fraction(text, piece, read):
    """손으로 쓴 3/7을 '37'로 읽는 일이 있다. 사진에 분수의 가로선이 있는데 글에 '/'가 없으면 분자와 분모를 따로 읽어 분수로 고친다."""
    if not piece.fraction or not (found := re.fullmatch(r'([-+=]*)\d+(?:\n\d+)?', text)):
        return text
    return found[1] + '/'.join(re.sub(r'\D', '', tidy(read(part), 0)) for part in piece.fraction)


def read_pieces(pieces, read):
    """글씨 덩어리마다 읽어 학생이 쓴 글로 잇는다. 답 쓰는 밑줄 위에 쓴 것이 있으면 그것만 답이다. 나란히 쓴 것은 ', '로, 위아래로 쓴 것은 줄을 바꿔 잇는다.

    덩어리마다 바짝 잘라 읽는다. 손으로 쓴 분수 54개를 바짝 자르면 48개, 빈 종이까지 넓게 자르면 14~33개를 맞게 읽었다.
    """
    for on_line in (True, False):
        said = [(piece, read(piece.image)) for piece in pieces if piece.on_line == on_line]
        floor = min((piece.top for piece, text in said if SCORE.search(text)), default=float('inf'))
        text, middle = '', 0
        for piece, one in said:
            if (one := mend_fraction(clean(one), piece, read)) and (piece.top + piece.bottom) / 2 < floor:
                text += (', ' if piece.top < middle else '\n') + one if text else one
                middle = (piece.top + piece.bottom) / 2
        if text:
            return text
    return ''


def read_halves(shots, number, read, config):
    """식만 인쇄된 문제의 Shot 목록에서 [(인쇄된 식, 학생이 쓴 글)]을 읽는다. 사진 몇 장을 겹쳐 선명하게 만들고 식과 글씨를 따로 잘라 읽는다.

    read는 자른 사진을 읽는 함수다. 겹친 사진 read_photos장이 모두 같게 읽히면 멈추고, 아니면 한 장짜리 사진도 읽는다. 쓸 사진이 한 장뿐이면 견줄 것이 없어 읽지 않는다.
    """
    if sum(shot.photo is not None for shot in pick_shots(shots, config)) < 2:
        return []
    rows = []
    for group in group_shots(shots, config):
        picture, _ = merge_shots(group, find_down(group[0], config), config)
        if halves := split_cut(group[0], picture, config):
            text = tidy(read(halves.printed), number).split('\n')[0].strip()
            rows.append(('-' + text.lstrip('-–—− ') if halves.minus else text, read_pieces(halves.pieces, read)))
        if len(rows) >= config['read_photos'] and len(set(rows)) == 1:
            break
    return rows


def vote_printed(texts, wholes=()):
    """사진마다 읽은 인쇄된 식으로 (식, 지수까지 확실한지)를 정한다. 정할 수 없으면 식이 빈 글이다. wholes는 문제를 통째로 읽은 글들이다.

    작은 지수는 빠뜨리거나 다른 수로 읽기는 해도 없는 것을 지어내지는 않는다. 그래서 지수를 뺀 식을 먼저 투표하고, 그 가운데 지수가 가장 많이 읽힌 것을 고른다.
    절반을 넘는 식이 없으면 두 장 넘게 같고 다른 식보다 많은 것을 고른다. 통째로 읽은 글이 그 식으로 시작하면 한 장으로 친다.
    """
    bare, wholes = [POWER.sub('', text) for text in texts], [re.sub(r'\s', '', POWER.sub('', text)) for text in wholes]
    if (same := vote_solved(bare)) is None:
        votes = Counter({text: count + sum(whole.startswith(re.sub(r'\s', '', text)) for whole in wholes) for text, count in Counter(filter(is_readable, bare)).items() if count > 1})
        first, second = [*votes.most_common(2), ('', 0), ('', 0)][:2]
        if first[1] <= second[1]:
            return '', False
        same = first[0]
    alike = [text for text, one in zip(texts, bare) if one == same]
    if not alike:
        return same, False
    most = max(text.count('^') for text in alike)
    best, votes = Counter(text for text in alike if text.count('^') == most).most_common(1)[0]
    return best, not most or 2 * votes > len(alike)


def find_near(text, texts=()):
    """작은 지수를 놓쳤거나 2와 3을 바꿔 읽었을 때, 그리고 투표에서 진 사진대로 읽었을 때(texts) 나올 수 있는 계산식의 값을 모두 반환한다.

    학생의 답이 이 가운데 있으면 문제를 잘못 읽은 것일 수 있어 틀렸다고 하지 않는다.
    """
    near = {text[:found.end()] + f'^{power}' + text[found.end():] for found in re.finditer(r'\)|(?<![\d./^])\d+(?![\d./^])', text) for power in (2, 3)}
    near |= {text[:found.start()] + power + text[found.end():] for found in POWER.finditer(text) for power in ('^2', '^3')}
    values = set()
    for one in {*near, *texts} - {text}:  # 인쇄된 수 자신은 뺀다. '2.5'의 역수를 5/2라고 쓰면 틀린 답이다
        try:
            values.add(evaluate(one))
        except BROKEN:
            continue
    return values


def read_sentences(shots, read, config, printed=''):
    """문장으로 된 문제의 Shot 목록에서 사진마다 마지막 문장 뒤에 쓴 글을 읽는다. ''은 쓴 것이 없고 None은 찾지 못한 것이다. printed는 인쇄된 문제다."""
    finals = []
    for shot in [shot for shot in pick_shots(shots, config) if shot.photo is not None][:config['max_photos']]:
        text = read_tail(shot, read, config, SENTENCE, find_given(printed, SENTENCE))
        finals.append(None if text is None else clean(text, 2 * MOST_HANGUL))
        if len(finals) >= config['read_photos'] and finals[0] and len(set(finals)) == 1:
            break
    return finals


def pick_last(text, count, equation):
    """학생이 쓴 글에서 마지막 답을 고른다. count는 답의 개수, equation은 등식으로 답하는 문제인지다. 예: '=-24+7\\n=-17' → '-17'"""
    lines = [line for line in text.split('\n') if line]
    values = split_values('', lines[-1]) if lines else []
    if count > 1 and len(values) < count and len(lines) > 1:  # 'a=3' 아래에 'b=9'처럼 답마다 줄을 바꿔 쓴 것이다
        return ', '.join(lines[-count:])
    last = lines[-1] if lines else ''
    return last if equation or count > 1 or len(values) > 1 else last.split('=')[-1]


def count_signs(text):
    """식에 남은 계산 기호의 수를 센다. 맨 앞의 부호는 세지 않는다."""
    return len(re.findall(r'[+\-×÷]', re.sub(r'(?:(?<=[(,=])|^)[-+]', '', plain(text))))


def judge(final, rights, kind=''):
    """마지막 답 하나를 정답 [(이름, 값)]과 견준다. 같으면 'O', 다르면 'X', 값은 같지만 덜 계산했으면 '?', 견줄 수 없으면 None이다.

    답이 수인 문제에 수로만 된 계산식이 남아 있으면 틀렸다고 하지 않는다. 풀다 만 것이거나 인쇄된 식의 뒷부분을 글씨로 본 것이다.
    """
    answers = [('', final)]
    if is_same(answers, rights):
        done = count_signs(final) <= sum(count_signs(value) for _, value in rights)
        if kind == 'factor':  # 84=4×21은 값이 같아도 소인수분해가 아니다
            try:
                done = all(split_primes(int(part.split('^')[0])) == {int(part.split('^')[0]): 1} for part in plain(final).split('×'))
            except ValueError:
                return None
        return 'O' if done else '?'
    if count_signs(final) and not re.search('[a-z]', final) and kind != 'factor' and not any(count_signs(value) for _, value in rights):
        return None
    kinds, wanted = ({kind for kind, _ in (canon(value) for _, value in split_values('', one))} for one in (final, ', '.join(value for _, value in rights)))
    return None if kinds != wanted or '말' in kinds else 'X'


def settle(texts, rights, kind='', others=()):
    """사진마다 읽은 글로 (채점 결과, 답으로 보일 글)을 정한다. 결과는 'O', 'X', '?', None(정할 수 없음)이다. others는 정답 후보에서 진 답들이다.

    맞았다고 하려면 두 장이 넘게, 그리고 글씨가 읽힌 사진의 절반 넘게 정답과 같아야 한다. 틀렸다고 하려면 모든 사진의 절반 넘게 똑같은 다른 답이고
    정답은 어느 줄에서도 읽히지 않아야 한다. 맞은 답을 틀렸다고 하지 않기 위해서다.
    """
    equation = any('=' in value for _, value in rights)
    finals = [pick_last(text, len(rights), equation) for text in texts if text]
    marks = [judge(final, rights, kind) for final in finals]
    known = [(mark, final) for mark, final in zip(marks, finals) if mark]
    if not known:
        return None, finals[0] if finals else ''
    (mark, key), count = Counter((mark, '' if mark == 'O' else str(canon(final))) for mark, final in known).most_common(1)[0]
    shown = next(final for one, final in known if one == mark and (mark == 'O' or str(canon(final)) == key))
    if count < 2 or count <= len(finals) / 2:
        return None, shown
    seen = [value for text in texts if text for line in text.split('\n') for value in {line, line.split('=')[-1]} if value]
    if mark == 'X' and (2 * count <= len(texts) or any(is_same([('', value)], rights) for value in seen) or any(is_same([('', shown)], other) for other in others)):
        return None, shown
    return mark, shown


def is_readable(text):
    """인쇄된 식을 온전히 읽었는지 본다. 괄호 짝이 안 맞거나 식이 끊겼으면 False다."""
    return bool(text) and text.count('(') == text.count(')') and not re.search(r'[-=+×÷(]$', text)
