"""거듭제곱으로 나타내기, 소인수분해, 최대공약수, 최소공배수, 약수의 개수 문제의 해설 문장과 보드에 쓸 수식을 만든다. LLM과 ROS를 사용하지 않는다."""
import re
from math import prod

from assistant_ai.reading import add_particle

FACTORED = re.compile(r'\d+(?:\^\d)?(?:×\d+(?:\^\d)?)*')  # 84 또는 2^2×3×7
PRODUCT = r'\d+(?:\^\d+)?(?:×\d+(?:\^\d+)?)*'
# 부호와 괄호가 없는 수나 수의 곱. '84', '3^4×5', '2×2×2', '1/7×1/7'처럼 글만으로는 무엇을 묻는지 알 수 없다
BARE = re.compile(rf'\d+(?:/\d+)?(?:\^\d+)?(?:×\d+(?:/\d+)?(?:\^\d+)?)*|\d+/\({PRODUCT}\)')
TIMES = ('', '', '두', '세', '네', '다섯', '여섯', '일곱', '여덟', '아홉')  # 같은 수를 곱한 횟수를 읽는 말
BIGGEST = 10 ** 6  # 이보다 큰 수는 잘못 읽은 것으로 본다


def split_primes(number):
    """자연수를 {소수: 지수}로 나눈다. 예: 84 → {2: 2, 3: 1, 7: 1}"""
    found, prime = {}, 2
    while prime * prime <= number:
        while number % prime == 0:
            found[prime], number = found.get(prime, 0) + 1, number // prime
        prime += 1
    return {**found, number: 1} if number > 1 else found


def read_number(text):
    """'84'나 '2^2×3×7'을 수로 바꾼다. 다룰 수 없으면 ValueError다."""
    if not FACTORED.fullmatch(text):
        raise ValueError('자연수의 곱이 아님')
    number = prod(int(part.split('^')[0]) ** int((part + '^1').split('^')[1]) for part in text.split('×'))
    if not 1 < number <= BIGGEST:
        raise ValueError('다루지 않는 크기')
    return number


def show_primes(primes):
    """{소수: 지수}를 적는다. 예: {2: 2, 3: 1} → '2^2×3'. 공통인 소인수가 없으면 1이다."""
    return '×'.join(f'{prime}^{power}' if power > 1 else str(prime) for prime, power in sorted(primes.items())) or '1'


def explain_power(text):
    """같은 수를 여러 번 곱한 식을 거듭제곱으로 나타낸다. 예: '2×2×2×5×5' → '2^3×5^2', '1/(5×5×7)' → '1/(5^2×7)'"""
    found = re.fullmatch(r'(\d+)/\(([\d×]+)\)', text)
    parts = (found[2] if found else text).split('×')
    if not all(re.fullmatch(r'\d+(?:/\d+)?', part) for part in parts) or len(set(parts)) == len(parts):
        raise ValueError('같은 수의 곱이 아님')
    counts = {part: parts.count(part) for part in parts}  # 적힌 순서대로 둔다
    if max(counts.values()) >= len(TIMES):
        raise ValueError('다루지 않는 횟수')
    answer = '×'.join(f'{f"({part})" if "/" in part else part}^{count}' if count > 1 else part for part, count in counts.items())
    said = ', '.join(f'{add_particle(part, "을", "를")} {TIMES[count]} 번' for part, count in counts.items() if count > 1)
    shown = f'{found[1]}/({answer})' if found and len(counts) > 1 else f'{found[1]}/{answer}' if found else answer
    board = [f'{text}={shown}' if len(parts) <= 5 else shown]
    if found:  # 분모 전체가 분수 아래에 오게 쓴다
        board = ['='.join(f'\\frac{{{found[1]}}}{{{bottom}}}' for bottom in ([found[2], answer] if len(parts) <= 5 else [answer]))]
    return shown, ['같은 수를 여러 번 곱한 것은 거듭제곱으로 나타냅니다.', f'{"분모에서 " if found else ""}{said} 곱했습니다.',
                   f'답은 {f"{answer}분의 {found[1]}" if found else answer}입니다.'], board


def explain_factor(text, kind):
    """kind(equation.NUMBERS의 이름)가 묻는 문제의 (답, 해설 문장, 보드 줄)을 만든다. text는 쉼표로 나눈 자연수다."""
    if kind == 'power':
        return explain_power(text)
    words = text.split(',')
    numbers = [read_number(word) for word in words]
    primes = [split_primes(number) for number in numbers]
    given = [f'{number}={show_primes(one)}' for word, number, one in zip(words, numbers, primes) if word == str(number) and show_primes(one) != word]
    if kind in ('factor', 'count'):
        if len(numbers) != 1 or kind == 'factor' and not given:
            raise ValueError('소인수분해할 수가 하나가 아님')
        if kind == 'factor':
            divided = ', '.join(str(prime) for prime, power in sorted(primes[0].items()) for _ in range(power))
            return show_primes(primes[0]), [f'가장 작은 소수부터 차례로 나누면 나눈 수는 {divided}입니다.', '같은 소수의 곱은 거듭제곱으로 나타냅니다.', f'{numbers[0]}의 소인수분해는 {show_primes(primes[0])}입니다.'], given
        powers = [power for _, power in sorted(primes[0].items())]
        work = '×'.join(f'({power}+1)' for power in powers)
        answer = prod(power + 1 for power in powers)
        return str(answer), [*([f'소인수분해하면 {given[0]}입니다.'] if given else []), '소인수마다 지수에 1을 더한 다음 모두 곱합니다.', f'약수의 개수는 {answer}입니다.'], [*given, f'{work}={answer}']
    if len(numbers) < 2:
        raise ValueError('수가 둘 이상이어야 함')
    keys = set.intersection(*map(set, primes)) if kind == 'gcd' else set.union(*map(set, primes))
    chosen = {key: (min if kind == 'gcd' else max)(one.get(key, 0) for one in primes) for key in keys}
    answer, shown = prod(key ** power for key, power in chosen.items()), show_primes(chosen)
    rule = '공통인 소인수를 모두 곱합니다. 지수가 다르면 작은 것을 고릅니다.' if kind == 'gcd' else '공통인 소인수와 공통이 아닌 소인수를 모두 곱합니다. 지수가 다르면 큰 것을 고릅니다.'
    name = '최대공약수' if kind == 'gcd' else '최소공배수'
    first = [f'각 수를 소인수분해하면 {", ".join(given)}입니다.'] if given else []
    last = f'{shown}={answer}' if shown != str(answer) else shown
    told = '공통인 소인수가 없으므로 ' if answer == 1 else f'고른 수를 곱하면 {last}이므로 ' if last != shown else ''
    steps = [] if answer == 1 else [f'{part}.' for part in rule.rstrip('.').split('. ')]
    head = [', '.join(given[:-1]), given[-1]] if len(given) > 2 else given
    plain = any(word == str(number) for word, number in zip(words, numbers))  # 소인수의 곱으로 준 문제만 곱으로 답한다
    return str(answer) if plain else shown, [*first, *steps, f'{told}{name}는 {answer}입니다.'], [*head, last]
