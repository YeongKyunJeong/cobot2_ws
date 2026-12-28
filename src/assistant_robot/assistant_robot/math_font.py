"""수학 풀이용 한 획 손글씨체와 수식 배치. 로봇 좌표와 무관한 보드 로컬 mm를 만든다.

입력은 일반 문자열 또는 LaTeX 일부(\\frac{}{}, \\sqrt{}, ^{}, _{}, \\sum, \\begin{cases} 등)이다. 한글은 없다.
출력 획은 구간의 목록이다. 점이 둘인 구간은 직선, 셋 이상이면 부드럽게 이어 쓸 곡선이다.
"""
import re

import numpy as np

# 글자 높이를 1로 본 좌표. y는 아래로 증가하고 0은 숫자 위, 1은 기준선이다.
# 공백은 곡선 위의 점, '/'는 펜을 떼지 않는 꺾임, ';'은 새 획을 뜻한다.
GLYPHS = {
    '0': '.32,0 .08,.18 0,.5 .1,.85 .3,1 .5,.85 .6,.5 .52,.15 .32,0',
    '1': '.05,.2 .28,0 / .28,1',
    '2': '.03,.22 .12,.05 .32,0 .53,.09 .56,.28 .42,.55 0,1 / .6,1',
    '3': '.04,.13 .25,0 .5,.08 .53,.28 .4,.43 .22,.47 / .45,.53 .59,.72 .5,.93 .26,1 0,.87',
    '4': '.42,0 0,.68 / .62,.68 ; .45,.38 .45,1',
    '5': '.54,0 .1,0 / .06,.45 / .3,.36 .54,.48 .58,.7 .46,.93 .22,1 0,.88',
    '6': '.46,.02 .2,.2 .03,.55 .06,.88 .3,1 .53,.88 .55,.66 .36,.5 .14,.57 .04,.72',
    '7': '0,0 .58,0 / .36,.42 .2,1',
    '8': '.5,.14 .3,0 .08,.12 .12,.34 .32,.48 .54,.66 .52,.9 .3,1 .06,.9 .05,.68 .26,.49 .47,.33 .5,.14',
    '9': '.53,.2 .34,.02 .1,.08 .02,.28 .14,.47 .36,.46 .53,.2 / .52,.55 .42,1',
    'a': '.48,.55 .3,.42 .08,.55 .02,.78 .14,.98 .34,.9 .48,.55 / .48,.85 .6,1',
    'b': '.04,0 .04,1 ; .04,.62 .24,.44 .46,.55 .48,.82 .3,1 .04,.9',
    'c': '.44,.52 .26,.42 .06,.56 .02,.78 .16,.98 .44,.9',
    'd': '.46,.55 .28,.43 .06,.56 .03,.8 .18,.99 .36,.92 .47,.72 ; .48,0 .48,1',
    'e': '.04,.72 .3,.68 .44,.54 .28,.42 .07,.55 .04,.8 .2,1 .46,.9',
    'f': '.44,.06 .3,0 .2,.14 .18,.5 .18,1 ; .02,.42 .38,.42',
    'g': '.46,.55 .28,.43 .06,.56 .03,.8 .18,.97 .36,.9 .46,.55 / .46,1.1 .34,1.34 .08,1.28',
    'h': '.04,0 .04,1 ; .04,.62 .24,.43 .42,.54 .44,1',
    'i': '.08,.42 .08,.85 .2,1 ; .08,.16 .08,.23',
    'j': '.26,.42 .26,1.12 .16,1.34 0,1.28 ; .26,.16 .26,.23',
    'k': '.04,0 .04,1 ; .42,.44 .05,.74 / .44,1',
    'l': '.06,0 .06,.82 .2,1',
    'm': '0,.44 .02,1 ; .02,.62 .16,.43 .3,.54 .31,1 ; .31,.62 .46,.43 .6,.54 .62,1',
    'n': '.02,.44 .04,1 ; .04,.62 .24,.43 .42,.54 .44,1',
    'o': '.26,.42 .05,.54 .02,.78 .22,1 .44,.86 .46,.6 .26,.42',
    'p': '.04,.44 .04,1.35 ; .04,.6 .24,.43 .46,.56 .46,.85 .26,1 .04,.88',
    'q': '.46,.55 .28,.43 .06,.56 .03,.8 .18,.98 .36,.9 .46,.55 / .46,1.35',
    'r': '.03,.44 .04,1 ; .04,.66 .18,.46 .38,.45',
    's': '.4,.5 .22,.42 .06,.52 .16,.67 .36,.76 .38,.92 .2,1 0,.92',
    't': '.18,.15 .18,.82 .28,1 .42,.94 ; 0,.42 .4,.42',
    'u': '.02,.44 .04,.85 .18,1 .36,.88 .44,.44 / .46,.88 .58,1',
    'v': '0,.44 .2,1 / .42,.44',
    'w': '0,.44 .1,.92 .24,.98 .33,.6 / .42,.98 .56,.92 .66,.44',
    'x': '0,.48 .12,.42 .22,.55 .3,.85 .4,1 .54,.94 ; .54,.46 .42,.45 .28,.7 .14,.98 0,.96',
    'y': '0,.44 .08,.8 .24,.9 .42,.75 .48,.44 / .46,1.1 .34,1.34 .08,1.28',
    'z': '0,.43 .46,.43 / 0,1 / .5,1',
    'π': '0,.46 .58,.44 ; .17,.46 .15,.75 .08,1 ; .42,.45 .41,.85 .54,1',
    'θ': '.28,0 .06,.2 0,.5 .08,.82 .26,1 .46,.8 .52,.5 .46,.18 .28,0 ; .02,.5 .5,.5',
    '+': '0,.58 .5,.58 ; .25,.33 .25,.83',
    '-': '0,.58 .46,.58',
    '=': '0,.47 .5,.47 ; 0,.69 .5,.69',
    '×': '.04,.38 .44,.78 ; .44,.38 .04,.78',
    '÷': '0,.58 .5,.58 ; .25,.32 .25,.38 ; .25,.78 .25,.84',
    '·': '.05,.55 .05,.61',
    '±': '0,.48 .5,.48 ; .25,.24 .25,.72 ; 0,.9 .5,.9',
    '≠': '0,.47 .5,.47 ; 0,.69 .5,.69 ; .4,.28 .1,.88',
    '<': '.46,.34 0,.58 / .46,.82',
    '>': '0,.34 .46,.58 / 0,.82',
    '≤': '.46,.24 0,.46 / .46,.68 ; 0,.88 .46,.88',
    '≥': '0,.24 .46,.46 / 0,.68 ; 0,.88 .46,.88',
    '→': '0,.58 .7,.58 ; .52,.42 .7,.58 / .52,.74',
    '∴': '.3,.4 .3,.47 ; .05,.85 .05,.92 ; .55,.85 .55,.92',
    'A': '0,1 .3,0 / .6,1 ; .12,.64 .49,.64',
    'B': '.04,0 .04,1 ; .04,.02 .32,.02 .48,.22 .32,.44 .04,.47 / .38,.52 .56,.74 .4,.97 .04,1',
    'C': '.56,.14 .34,0 .08,.18 0,.5 .1,.86 .32,1 .56,.86',
    'D': '.04,0 .04,1 ; .04,0 .4,.1 .58,.48 .4,.9 .04,1',
    'E': '.5,0 .04,0 / .04,1 / .52,1 ; .04,.48 .42,.48',
    'F': '.5,0 .04,0 / .04,1 ; .04,.48 .42,.48',
    'G': '.56,.14 .34,0 .08,.18 0,.5 .1,.86 .32,1 .56,.88 / .56,.56 / .34,.56',
    'H': '.04,0 .04,1 ; .56,0 .56,1 ; .04,.48 .56,.48',
    'I': '.04,0 .4,0 ; .22,0 .22,1 ; .04,1 .4,1',
    'J': '.42,0 .42,.7 .3,.98 .1,.97 0,.78',
    'K': '.04,0 .04,1 ; .54,0 .05,.56 ; .2,.4 .56,1',
    'L': '.04,0 .04,1 / .5,1',
    'M': '0,1 .06,0 / .36,.68 / .66,0 / .72,1',
    'N': '.04,1 .04,0 / .56,1 / .56,0',
    'O': '.33,0 .08,.18 0,.5 .1,.86 .33,1 .57,.84 .66,.5 .57,.16 .33,0',
    'P': '.04,0 .04,1 ; .04,.02 .36,.03 .52,.27 .36,.51 .04,.54',
    'Q': '.33,0 .08,.18 0,.5 .1,.86 .33,1 .57,.84 .66,.5 .57,.16 .33,0 ; .42,.74 .68,1.08',
    'R': '.04,0 .04,1 ; .04,.02 .36,.03 .52,.27 .36,.51 .04,.54 ; .28,.53 .56,1',
    'S': '.52,.13 .32,0 .08,.09 .06,.3 .28,.47 .5,.65 .5,.88 .26,1 0,.86',
    'T': '0,0 .6,0 ; .3,0 .3,1',
    'U': '.04,0 .04,.64 .14,.93 .32,1 .5,.92 .58,.64 .58,0',
    'V': '0,0 .3,1 / .6,0',
    'W': '0,0 .2,1 / .4,.3 / .6,1 / .8,0',
    'X': '0,0 .56,1 ; .56,0 0,1',
    'Y': '0,0 .3,.48 / .6,0 ; .3,.48 .3,1',
    'Z': '0,0 .56,0 / 0,1 / .58,1',
    '!': '.05,0 .05,.7 ; .05,.93 .05,.99',
    '[': '.18,-.06 0,-.06 / 0,1.1 / .18,1.1',
    ']': '0,-.06 .18,-.06 / .18,1.1 / 0,1.1',
    '(': '.22,-.08 .05,.24 .05,.8 .22,1.12',
    ')': '0,-.08 .17,.24 .17,.8 0,1.12',
    '|': '.05,-.05 .05,1.1',
    '/': '.42,0 0,1.05',
    '.': '.05,.94 .05,1',
    ',': '.1,.92 .1,1.02 0,1.18',
    ':': '.05,.52 .05,.58 ; .05,.9 .05,.96',
    '?': '.02,.2 .14,.03 .36,.02 .48,.2 .38,.42 .24,.52 .22,.72 ; .22,.93 .22,.99',
    '°': '.13,0 0,.11 .11,.24 .24,.13 .13,0',
    # 그리스 문자
    'α': '.56,.44 .42,.8 .2,1 .02,.78 .1,.5 .26,.42 .42,.62 .58,1',
    'β': '.04,1.32 .06,.25 .26,0 .44,.16 .22,.44 / .48,.62 .44,.92 .24,1 .06,.88',
    'γ': '0,.5 .12,.44 .24,.7 .28,1 ; .5,.44 .28,1 .22,1.3',
    'δ': '.42,.08 .24,0 .12,.14 .4,.5 .44,.8 .24,1 .04,.82 .1,.56 .3,.44',
    'ε': '.4,.5 .22,.42 .05,.53 .22,.68 / .02,.82 .18,1 .42,.9',
    'ζ': '.08,0 .42,.04 / .12,.4 .04,.76 .2,.98 .38,1.1 .26,1.3',
    'η': '0,.46 .06,1 ; .06,.62 .24,.43 .42,.56 .42,1.32',
    'κ': '.04,.44 .04,1 ; .4,.44 .06,.72 / .42,1',
    'λ': '0,.02 .14,.06 .26,.4 .5,1 ; .25,.42 0,1',
    'μ': '.06,.44 .02,1.32 ; .04,.8 .16,1 .34,.92 .42,.7 ; .42,.44 .42,.88 .56,1',
    'ν': '0,.44 .16,1 / .4,.7 .42,.44',
    'ξ': '.1,0 .4,.02 / .1,.16 .14,.34 .34,.4 / .06,.52 .06,.8 .3,.98 .38,1.12 .24,1.3',
    'ρ': '.02,1.34 .04,.7 .26,.42 .46,.62 .4,.9 .22,1 .05,.86',
    'σ': '.6,.44 .26,.44 .04,.64 .08,.92 .28,1 .46,.82 .42,.58 .26,.44',
    'τ': '0,.46 .46,.44 ; .24,.46 .2,.82 .36,1',
    'φ': '.28,.42 .04,.56 .06,.88 .28,1 .5,.88 .52,.56 .28,.42 ; .3,.15 .26,1.3',
    'χ': '0,.44 .14,.5 .36,1.22 .5,1.3 ; .48,.44 0,1.3',
    'ψ': '0,.44 .06,.86 .28,1 .5,.84 .56,.44 ; .3,.15 .26,1.3',
    'ω': '.1,.44 .02,.76 .14,1 .3,.84 .32,.62 / .36,.92 .5,1 .64,.76 .54,.44',
    'Γ': '.04,1 .04,0 / .5,0',
    'Δ': '.34,0 0,1 / .68,1 / .34,0',
    'Θ': '.33,0 .08,.18 0,.5 .1,.86 .33,1 .57,.84 .66,.5 .57,.16 .33,0 ; .18,.5 .48,.5',
    'Λ': '0,1 .3,0 / .6,1',
    'Ξ': '0,0 .54,0 ; .08,.48 .46,.48 ; 0,1 .54,1',
    'Π': '0,0 .64,0 ; .1,0 .1,1 ; .54,0 .54,1',
    'Σ': '.56,0 0,0 / .34,.48 / 0,1 / .58,1',
    'Φ': '.3,.2 .04,.34 .04,.66 .3,.8 .56,.66 .56,.34 .3,.2 ; .3,0 .3,1',
    'Ψ': '0,.1 .06,.5 .3,.66 .54,.5 .6,.1 ; .3,0 .3,1',
    'Ω': '0,1 .22,1 / .03,.6 .1,.14 .34,0 .58,.14 .65,.6 .46,1 / .68,1',
    # 미적분, 수열
    '∫': '.54,-.14 .42,-.25 .31,-.05 .25,.5 .19,1.1 .1,1.3 0,1.2',
    '∑': '.68,.08 .68,-.08 / 0,-.08 / .38,.5 / 0,1.08 / .7,1.08 / .7,.92',
    '∏': '0,-.08 .76,-.08 ; .13,-.08 .13,1.08 ; .63,-.08 .63,1.08',
    '∞': '.44,.6 .24,.42 .03,.52 .05,.72 .24,.78 .44,.6 .64,.42 .85,.5 .83,.7 .64,.78 .44,.6',
    '∂': '.1,.14 .28,0 .46,.2 .48,.62 .3,.98 .08,.92 .06,.64 .26,.48 .47,.6',
    "'": '.1,-.06 .02,.2',
    '⋯': '.05,.55 .05,.61 ; .33,.55 .33,.61 ; .61,.55 .61,.61',
    '…': '.05,.94 .05,1 ; .33,.94 .33,1 ; .61,.94 .61,1',
    '⋮': '.05,.2 .05,.26 ; .05,.55 .05,.61 ; .05,.9 .05,.96',
    # 도형
    '∠': '.52,.2 0,1 / .62,1',
    '△': '.36,.2 0,.95 / .72,.95 / .36,.2',
    '□': '0,.3 .6,.3 / .6,.95 / 0,.95 / 0,.3',
    '⊥': '.3,.25 .3,.95 ; 0,.95 .6,.95',
    '∥': '.05,.1 .05,1.05 ; .27,.1 .27,1.05',
    '∽': '0,.52 .08,.72 .24,.72 .42,.46 .58,.44 .66,.64',
    '≡': '0,.38 .5,.38 ; 0,.58 .5,.58 ; 0,.78 .5,.78',
    # 집합, 논리
    '∈': '.5,.3 .2,.3 .02,.58 .2,.86 .5,.86 ; .04,.58 .46,.58',
    '∉': '.5,.3 .2,.3 .02,.58 .2,.86 .5,.86 ; .04,.58 .46,.58 ; .42,.14 .12,1.02',
    '∋': '0,.3 .3,.3 .48,.58 .3,.86 0,.86 ; .04,.58 .46,.58',
    '⊂': '.54,.3 .22,.3 .02,.58 .22,.86 .54,.86',
    '⊃': '0,.3 .32,.3 .52,.58 .32,.86 0,.86',
    '⊄': '.54,.3 .22,.3 .02,.58 .22,.86 .54,.86 ; .44,.14 .14,1.02',
    '⊆': '.54,.2 .22,.2 .02,.45 .22,.7 .54,.7 ; .02,.92 .54,.92',
    '⊇': '0,.2 .32,.2 .52,.45 .32,.7 0,.7 ; 0,.92 .52,.92',
    '∪': '0,.24 .02,.68 .26,.92 .5,.68 .52,.24',
    '∩': '0,.92 .02,.48 .26,.24 .5,.48 .52,.92',
    '∅': '.3,.2 .06,.34 .06,.74 .3,.88 .54,.74 .54,.34 .3,.2 ; .54,.08 .06,1',
    '∖': '0,.1 .36,1',
    '∘': '.13,.45 0,.57 .13,.7 .26,.57 .13,.45',
    '∀': '0,0 .3,1 / .6,0 ; .12,.4 .48,.4',
    '∃': '0,0 .48,0 / .48,1 / 0,1 ; .08,.48 .48,.48',
    # 기타
    '≈': '0,.5 .14,.4 .34,.5 .5,.4 ; 0,.76 .14,.66 .34,.76 .5,.66',
    '∼': '0,.64 .14,.52 .36,.64 .5,.52',
    '∵': '.05,.4 .05,.47 ; .55,.4 .55,.47 ; .3,.85 .3,.92',
    '←': '0,.58 .7,.58 ; .18,.42 0,.58 / .18,.74',
    '↔': '0,.58 .8,.58 ; .18,.42 0,.58 / .18,.74 ; .62,.42 .8,.58 / .62,.74',
    '⇒': '0,.48 .58,.48 ; 0,.68 .58,.68 ; .5,.32 .78,.58 / .5,.84',
    '⇔': '.2,.48 .72,.48 ; .2,.68 .72,.68 ; .28,.32 0,.58 / .28,.84 ; .64,.32 .92,.58 / .64,.84',
    ';': '.1,.52 .1,.58 ; .1,.92 .1,1.02 0,1.18',
    '%': '.15,.02 .02,.2 .15,.38 .28,.2 .15,.02 ; .6,0 .08,1 ; .54,.62 .41,.8 .54,.98 .67,.8 .54,.62',
    # 중괄호. 묶음 기호 { }와 헷갈리지 않게 전각 문자로 구분한다.
    '｛': '.24,-.08 .12,.04 .12,.38 0,.52 / .12,.66 .12,1 .24,1.12',
    '｝': '0,-.08 .12,.04 .12,.38 .24,.52 / .12,.66 .12,1 0,1.12',
}
COMMANDS = dict(
    times='×', div='÷', cdot='·', pm='±', neq='≠', ne='≠', leq='≤', le='≤', geq='≥', ge='≥', lt='<', gt='>',
    leqslant='≤', geqslant='≥', to='→', rightarrow='→', leftarrow='←', leftrightarrow='↔', Rightarrow='⇒',
    implies='⇒', Leftrightarrow='⇔', iff='⇔', therefore='∴', because='∵', circ='∘', degree='°',
    alpha='α', beta='β', gamma='γ', delta='δ', epsilon='ε', varepsilon='ε', zeta='ζ', eta='η', theta='θ',
    kappa='κ', mu='μ', nu='ν', xi='ξ', pi='π', rho='ρ', sigma='σ', tau='τ', phi='φ', varphi='φ', chi='χ',
    psi='ψ', omega='ω', Gamma='Γ', Delta='Δ', Theta='Θ', Lambda='Λ', Xi='Ξ', Pi='Π', Sigma='Σ', Phi='Φ',
    Psi='Ψ', Omega='Ω', int='∫', sum='∑', prod='∏', infty='∞', partial='∂', prime="'", cdots='⋯', ldots='…',
    dots='…', vdots='⋮', angle='∠', triangle='△', square='□', perp='⊥', parallel='∥', sim='∼', backsim='∽',
    equiv='≡', approx='≈', notin='∉', ni='∋', subset='⊂', supset='⊃', subseteq='⊆', supseteq='⊇', cup='∪',
    cap='∩', emptyset='∅', varnothing='∅', setminus='∖', forall='∀', exists='∃', mid='|', vert='|', lvert='|',
    rvert='|', lbrace='｛', rbrace='｝')
COMMANDS['in'], COMMANDS['lambda'] = '∈', 'λ'
SYMBOLS = {'{': '｛', '}': '｝', '%': '%', '|': '∥', '\\': 'newline'}
FUNCTIONS = ('sin', 'cos', 'tan', 'sec', 'csc', 'cot', 'arcsin', 'arccos', 'arctan', 'log', 'ln', 'exp', 'det')
ACCENTS = dict(vec='arrow', overrightarrow='arrow', bar='line', overline='line', hat='hat', widehat='hat')
# 글씨체나 간격만 정하는 명령은 무시하고 뒤의 내용은 그대로 쓴다.
SPACES = ('quad', 'qquad')
STYLES = ('displaystyle', 'textstyle', 'limits', 'nolimits', 'text', 'textrm', 'mathrm', 'mathbf', 'mathit',
          'operatorname', 'big', 'Big', 'bigl', 'bigr', 'Bigl', 'Bigr')
# 여러 줄 묶음의 양쪽 괄호. 빈칸은 괄호 없음.
ENVIRONMENTS = dict(cases='｛ ', matrix='  ', pmatrix='()', bmatrix='[]', Bmatrix='｛｝', vmatrix='||',
                    aligned='  ', align='  ', array='  ')
ALIASES = {'^\\circ': '°', '^{\\circ}': '°', '^\\prime': "'", '^{\\prime}': "'", '\\not\\in': '\\notin ',
           '\\not\\subset': '⊄', '\\not=': '≠', '−': '-', '–': '-', '*': '×', '≦': '≤', '≧': '≥',
           '²': '^2', '³': '^3', '√': '\\sqrt', '’': "'", '′': "'", '"': "''", '~': '∼', '∙': '·', '⋅': '·',
           'ϕ': 'φ', 'µ': 'μ'}
BINARY = '+-=×÷±≠<>≤≥→←↔⇒⇔∈∉∋⊂⊃⊄⊆⊇∪∩∖∘⊥∥∼∽≡≈'
RELATIONS = '=→←↔⇒⇔'
LIMITS = ('∑', '∏', 'lim', 'max', 'min')
SLANT = .08


def _curve(knots):
    """제어점을 지나는 Catmull-Rom 곡선을 촘촘히 계산한다. 처음과 끝이 같으면 매끄럽게 닫는다."""
    p = np.array(knots, dtype=float)
    if len(p) == 2:
        return p
    closed = np.allclose(p[0], p[-1])
    before = p[-2] if closed else 2*p[0]-p[1]
    after = p[1] if closed else 2*p[-1]-p[-2]
    q = np.vstack([before, p, after])
    t = np.linspace(0, 1, 16, endpoint=False)[:, None]
    parts = []
    for a, b, c, d in zip(q, q[1:], q[2:], q[3:]):
        parts.append(.5*(2*b+(c-a)*t+(2*a-5*b+4*c-d)*t**2+(3*b-a-3*c+d)*t**3))
    return np.vstack([*parts, p[-1]])


def _outline(text):
    strokes = []
    for stroke in text.split(';'):
        sections, last = [], None
        for part in stroke.split('/'):
            knots = [tuple(float(v) for v in item.split(',')) for item in part.split()]
            if last is not None:
                knots.insert(0, last)
            last = knots[-1]
            sections.append(_curve(knots))
        strokes.append(sections)
    return strokes


def _slanted(char):
    strokes = _outline(GLYPHS[char])
    if char.isalnum():
        strokes = [[s+np.column_stack((SLANT*(1-s[:, 1]), 0*s[:, 1])) for s in stroke] for stroke in strokes]
    left = min(s[:, 0].min() for stroke in strokes for s in stroke)
    return [[s-[left, 0] for s in stroke] for stroke in strokes]


SHAPES = {char: _slanted(char) for char in GLYPHS}


def tokens(line):
    """한 줄을 문자와 묶음 기호로 나눈다. 모르는 명령과 문자는 거부한다."""
    for old, new in ALIASES.items():
        line = line.replace(old, new)
    line = line.replace('$', '')
    result = []
    for kind, env, name, char in re.findall(
            r'\\(begin|end)\s*\{(\w+)×?\}(?:(?<=array\})\{[lcr| ]*\})?|\\([a-zA-Z]+|.)|(.)', line):
        if kind:
            if env not in ENVIRONMENTS:
                raise ValueError(f'UNSUPPORTED_GLYPH: {env}')
            result += [kind, env]
        elif name in ('frac', 'dfrac', 'tfrac'):
            result.append('frac')
        elif name in ('sqrt', 'binom', 'left', 'right', 'lim', 'max', 'min') or name in ACCENTS:
            result.append(name)
        elif name in COMMANDS:
            result.append(COMMANDS[name])
        elif name in SYMBOLS:
            result.append(SYMBOLS[name])
        elif name in FUNCTIONS:
            result.extend([*name, ' '])
        elif name in SPACES or name and name in ',;:! ':
            result.append(' ')
        elif name in STYLES or name and name in '()[]':
            continue
        elif not name and (char in GLYPHS or char in ' ^_{}&'):
            result.append(char)
        else:
            raise ValueError(f'UNSUPPORTED_GLYPH: {char or name}')
    return result


def _shift(strokes, x, y, size=1.):
    return [[s*size+[x, y] for s in stroke] for stroke in strokes]


class _Layout:
    """토큰을 읽어 (폭, 위 높이, 아래 깊이, 획)을 만든다. 기준선은 y=0, 단위는 mm다."""

    def __init__(self, items):
        self.items, self.at = items, 0

    def closed(self):
        """현재 묶음이 끝나는 자리인지 본다."""
        return self.peek() in (None, '}', '&', 'newline', 'end', 'right')

    def take(self, expected=None):
        item = self.peek()
        if item is None or expected and item != expected:
            raise ValueError('INVALID_EXPRESSION')
        self.at += 1
        return item

    def peek(self):
        return self.items[self.at] if self.at < len(self.items) else None

    def group(self, size):
        """중괄호 묶음 또는 문자 하나를 배치한다."""
        while self.peek() == ' ':
            self.at += 1
        if self.closed() or self.peek() in '^_':
            raise ValueError('INVALID_EXPRESSION')
        if self.peek() == '{':
            self.at += 1
            box = self.row(size)
            if self.peek() != '}':
                raise ValueError('INVALID_EXPRESSION')
            self.at += 1
            return box
        return self.atom(size)

    def atom(self, size):
        item = self.items[self.at]
        self.at += 1
        if item == 'frac':
            top, bottom = self.group(size*.85), self.group(size*.85)
            width, axis, gap = max(top[0], bottom[0])+.24*size, -.42*size, .14*size
            up, down = axis-gap-top[2], axis+gap+bottom[1]
            strokes = [*_shift(top[3], (width-top[0])/2, up),
                       [np.array([[0, axis], [width, axis]])],
                       *_shift(bottom[3], (width-bottom[0])/2, down)]
            return width, top[1]-up, bottom[2]+down, strokes
        if item == 'sqrt':
            index = self.root_index(size*.5)
            body = self.group(size)
            # 세제곱근의 3처럼 앞에 붙는 수는 루트의 왼쪽 위에 놓고, 길면 루트를 오른쪽으로 민다.
            push = max(0., index[0]-.2*size) if index else 0.
            top, low, lead = -body[1]-.14*size, body[2], .5*size
            points = np.array([[0, -.38*size], [.12*size, -.46*size], [.26*size, low],
                               [.42*size, top], [lead+body[0]+.1*size, top]])+[push, 0]
            strokes = [[points[i:i+2] for i in range(4)], *_shift(body[3], lead+push, 0)]
            up = -top
            if index:
                y = -.56*size-index[2]
                strokes += _shift(index[3], max(0., .2*size-index[0]), y)
                up = max(up, index[1]-y)
            return push+lead+body[0]+.1*size, up, low, strokes
        if item in ACCENTS:
            return self.accent(ACCENTS[item], self.group(size), size)
        if item == 'binom':
            cells = [[self.group(size*.8)], [self.group(size*.8)]]
            return self.fence('(', self.table(cells, size, 'c'), ')', size)
        if item == 'left':
            before = self.delimiter()
            body = self.row(size)
            self.take('right')
            return self.fence(before, body, self.delimiter(), size)
        if item == 'begin':
            return self.environment(self.take(), size)
        if item in ('lim', 'max', 'min'):
            return _Layout(list(item)).row(size)
        if item not in SHAPES:
            raise ValueError('INVALID_EXPRESSION')
        strokes = _shift(SHAPES[item], 0, -size, size)
        points = np.vstack([s for stroke in strokes for s in stroke])
        return points[:, 0].max(), max(size, -points[:, 1].min()), max(0., points[:, 1].max()), strokes

    def root_index(self, size):
        """\\sqrt[3]{x}의 대괄호 안을 읽는다. 없으면 None이다."""
        if self.peek() != '[':
            return None
        rest = self.items[self.at+1:]
        if ']' not in rest:
            raise ValueError('INVALID_EXPRESSION')
        inner = _Layout(rest[:rest.index(']')])
        box = inner.row(size)
        if inner.peek() is not None:
            raise ValueError('INVALID_EXPRESSION')
        self.at += len(inner.items)+2
        return box

    def accent(self, kind, body, size):
        """글자 위에 벡터 화살표, 선, 모자를 내용의 폭만큼 그린다."""
        width = max(body[0], .4*size)
        ink = np.vstack([s for stroke in body[3] for s in stroke])
        y, left, h = ink[:, 1].min()-.2*size, (width-body[0])/2, .1*size
        tip = min(.18*size, width/2)
        marks = {'line': [[[0, y], [width, y]]],
                 'arrow': [[[0, y], [width, y]], [[width-tip, y-h], [width, y], [width-tip, y+h]]],
                 'hat': [[[0, y+h], [width/2, y-h], [width, y+h]]]}[kind]
        strokes = _shift(body[3], left, 0)
        strokes += [[np.array(m[i:i+2], dtype=float) for i in range(len(m)-1)] for m in marks]
        return width, max(body[1], h-y), body[2], strokes

    def delimiter(self):
        while self.peek() == ' ':
            self.at += 1
        item = self.take()
        if item not in tuple('.()[]|/<>｛｝∥'):
            raise ValueError('INVALID_EXPRESSION')
        return ' ' if item == '.' else item

    def fence(self, before, body, after, size):
        """내용 높이만큼 늘인 괄호를 양쪽에 붙인다. 공백은 괄호 없음이다."""
        top, bottom = max(size, body[1])+.08*size, max(0., body[2])+.1*size
        x, strokes = 0., []
        for part in (before, None, after):
            if part is None:
                strokes += _shift(body[3], x, 0)
                x += body[0]+(.12*size if after != ' ' else 0)
            elif part != ' ':
                shape = SHAPES[part]
                p = np.vstack([s for stroke in shape for s in stroke])
                low, tall = p[:, 1].min(), np.ptp(p[:, 1])
                strokes += [[np.column_stack((x+s[:, 0]*size, -top+(s[:, 1]-low)/tall*(top+bottom)))
                             for s in stroke] for stroke in shape]
                x += p[:, 0].max()*size+(.12*size if part is before else 0)
        return x, top, bottom, strokes

    def table(self, rows, size, align):
        """칸을 행과 열에 맞춰 놓고 전체를 글자의 세로 가운데에 맞춘다. align은 c, l, a(=기준 정렬)이다."""
        columns = max(len(row) for row in rows)
        widths = [max([row[i][0] for row in rows if i < len(row)]) for i in range(columns)]
        space, gap = (.15 if align == 'a' else .6)*size, .35*size
        height = sum(max(b[1] for b in row)+max(b[2] for b in row) for row in rows)+gap*(len(rows)-1)
        top = y = -.42*size-height/2
        strokes = []
        for row in rows:
            y += max(b[1] for b in row)
            for i, box in enumerate(row):
                spare = widths[i]-box[0]
                side = {'c': .5, 'l': 0, 'a': 1-i % 2}[align]
                strokes += _shift(box[3], sum(widths[:i])+space*i+spare*side, y)
            y += max(b[2] for b in row)+gap
        return sum(widths)+space*(columns-1), -top, top+height, strokes

    def environment(self, name, size):
        """\\begin{이름}부터 \\end{이름}까지 읽는다. &는 칸, \\\\는 줄을 나눈다."""
        small = size*.9
        blank = (0., small, 0., [])
        rows = [[]]
        while True:
            while self.peek() == ' ':
                self.at += 1
            rows[-1].append(blank if self.closed() else self.row(small))
            mark = self.take()
            if mark == 'newline':
                rows.append([])
            elif mark == 'end':
                self.take(name)
                break
            elif mark != '&':
                raise ValueError('INVALID_EXPRESSION')
        if len(rows) > 1 and not any(box[3] for box in rows[-1]):
            rows.pop()
        if not any(box[3] for row in rows for box in row):
            raise ValueError('EMPTY_LINE')
        align = 'l' if name == 'cases' else 'a' if name.startswith('align') else 'c'
        before, after = ENVIRONMENTS[name]
        return self.fence(before, self.table(rows, small, align), after, size)

    def limits(self, box, size):
        """∑, ∏, lim의 범위를 기호 바로 위와 아래에 놓는다."""
        marks = {}
        while mark := self.script():
            if mark in marks:
                raise ValueError('INVALID_EXPRESSION')
            marks[mark] = self.group(size*.5)
        width = max([box[0], *(b[0] for b in marks.values())])
        up, down = box[1], box[2]
        strokes = _shift(box[3], (width-box[0])/2, 0)
        for mark, small in marks.items():
            y = -box[1]-.16*size-small[2] if mark == '^' else box[2]+.16*size+small[1]
            strokes += _shift(small[3], (width-small[0])/2, y)
            up, down = max(up, small[1]-y), max(down, small[2]+y)
        return width, up, down, strokes

    def script(self):
        """앞 공백을 무시하고 ^ 또는 _가 이어지면 읽어서 반환한다. 아니면 위치를 바꾸지 않는다."""
        at = self.at
        while at < len(self.items) and self.items[at] == ' ':
            at += 1
        if at < len(self.items) and self.items[at] in '^_':
            self.at = at+1
            return self.items[at]
        return None

    def row(self, size):
        """닫는 괄호나 줄 끝까지 가로로 늘어놓고 거듭제곱과 아래첨자를 붙인다."""
        x, up, down, strokes, previous = 0., 0., 0., [], None
        while not self.closed():
            item = self.peek()
            if item == ' ':
                self.at += 1
                following = next((v for v in self.items[self.at:] if v != ' '), None)
                if previous and following and previous not in BINARY and following not in BINARY:
                    x += .3*size
                continue
            # nCr처럼 글자 앞에 붙는 아래첨자: _{n}C_{r} 또는 {}_{n}C_{r}
            if item == '{' and self.items[self.at:self.at+3] == ['{', '}', '_']:
                self.at += 2
                item = '_'
            if item == '_' and (previous is None or previous in BINARY+'('):
                self.at += 1
                small = self.group(size*.58)
                strokes += _shift(small[3], x, .22*size)
                x, down, previous = x+small[0]+.08*size, max(down, small[2]+.22*size), '_'
                continue
            if item in '^_':
                raise ValueError('INVALID_EXPRESSION')
            # 음수 부호는 붙이고, 두 항 사이의 연산자는 양쪽을 띄운다.
            binary = item in BINARY and previous is not None and (previous not in BINARY+'(')
            if binary:
                x += .14*size
            box = self.group(size) if item == '{' else self.atom(size)
            if item in LIMITS:
                box = self.limits(box, size)
            elif item == "'" and previous is not None:
                x -= .08*size
            strokes += _shift(box[3], x, 0)
            up, down, end = max(up, box[1]), max(down, box[2]), x+box[0]
            right = end
            seen = set()
            while item not in BINARY+'(' and (mark := self.script()):
                if mark in seen:
                    raise ValueError('INVALID_EXPRESSION')
                seen.add(mark)
                small = self.group(size*.58)
                y = min(-.62*size, .3*size-box[1]) if mark == '^' else max(.22*size, box[2]-.15*size)
                side = end+.08*size
                if item == '∫':
                    # 위끝은 고리 오른쪽, 아래끝은 기울어진 아래쪽에 붙인다.
                    y, side = (-.85*size, side) if mark == '^' else (.42*size, end-.2*size)
                strokes += _shift(small[3], side, y)
                up, down = max(up, small[1]-y), max(down, small[2]+y)
                right = max(right, side+small[0])
            x = right+(.3 if binary or item in RELATIONS or item in LIMITS else .15)*size
            previous = item
        if not strokes:
            raise ValueError('EMPTY_LINE')
        return max(0., x-.15*size), up, down, strokes


def write_math(lines, size=24., smallest=14., spacing=2.5, right=285.):
    """여러 줄 수식을 300x240 페이지에 맞춰 획 목록으로 바꾼다. 넘치면 글자를 줄여 본다.

    size와 smallest는 페이지 기준 숫자 높이, spacing은 곡선 점 간격, right는 글자가 넘지 않을 오른쪽 끝이다.
    """
    if not lines or any(not s.strip() for s in lines):
        raise ValueError('EMPTY_LINE')
    parsed = [tokens(line) for line in lines]
    while size >= smallest-1e-9:
        boxes = []
        for items in parsed:
            layout = _Layout(items)
            boxes.append(layout.row(size))
            if layout.peek() is not None:
                raise ValueError('INVALID_EXPRESSION')
        gap = .45*size
        height = sum(b[1]+b[2] for b in boxes)+gap*(len(boxes)-1)
        if max(b[0] for b in boxes) <= right-15 and height <= 210:
            break
        size -= 1
    else:
        raise ValueError('OUT_OF_BOARD')
    result, y = [], 15.
    for _, up, down, strokes in boxes:
        y += up
        for stroke in _shift(strokes, 15, y):
            result.append([_resample(section, spacing) for section in stroke])
        y += down+gap
    return result


def _resample(points, spacing):
    """곡선을 일정 간격으로 다시 나눈다. 직선은 양 끝점만 남긴다."""
    if len(points) == 2:
        return [tuple(p) for p in points]
    along = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    at = np.linspace(0, along[-1], max(4, int(np.ceil(along[-1]/spacing))+1))
    return list(zip(np.interp(at, along, points[:, 0]), np.interp(at, along, points[:, 1])))
