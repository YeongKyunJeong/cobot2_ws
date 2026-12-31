"""GPT가 쓴 칠판 식에서 이름표와 단위를 떼고, 틀린 계산과 로봇이 쓸 수 없는 줄을 빼는지 확인한다. 인터넷과 로봇을 쓰지 않는다. 식은 시험용으로 지은 것이다."""
import pytest

from assistant_ai.board import is_steady, is_true, is_writable, make_lines, tidy_line, write_line


@pytest.mark.parametrize('line,kept', [
    ('여학생: 150×3/5=90명', '150×3/5=90'), ('27의 약수: 1, 3, 9, 27', '1,3,9,27'), ('가로 60÷12=5, 세로 48÷12=4', '60÷12=5,48÷12=4'),
    ('가로: 60÷12=5, 세로: 48÷12=4', '60÷12=5,48÷12=4'), ('ㄴ. (-9)÷(-3) = 3', '(-9)÷(-3)=3'), ('② y=-18/(-3)=6', 'y=-18÷(-3)=6'),
    ('a=6 또는 a=-6', 'a=6,a=-6'), ('x=-2일 때, y=5', 'x=-2,y=5'), ('남은 거리: 250-40x km', '250-40x'), ('넓이 = 1/2 * 6 * 5', '1/2×6×5'),
    ('10의 약수는 1, 2, 5, 10', '1,2,5,10'), ('x의 값은 x=7', 'x=7'), ('밑변 AB=8', 'AB=8'), ('절댓값<=2: -2, -1, 0, 1, 2', '-2,-1,0,1,2'),
    ('=-12÷-4=3', '=-12÷(-4)=3'), ('5 - m = 1', '5-m=1'), ('P(2, 6) -> Q(-2, 6)', 'P(2,6)→Q(-2,6)'), ('제3사분면: x<0, y<0', 'x<0,y<0')])
def test_names(line, kept):
    """이름표, 단위, 보기 기호를 떼면 식만 남고 보드에 쓸 수 있는지 확인한다."""
    assert tidy_line(line) == kept and is_writable(kept)


@pytest.mark.parametrize('line', [
    '4번', '답 8', '24와 36의 최대공약수: 12', '15, 20의 최소공배수는 60', '20: 2 2 5', '75: 5^2 3', '7은 소수', '홀수: 3개, 짝수: 4개', 'ㄱ. y=4x 정비례', '6\\star5=11',
    'GCD(12,18)=6', '1시간=60분', '', 'x/2y=3', '1+2+3+4+5+6+7+8+9+10+11+12=78'])
def test_dropped(line):
    """말로만 된 줄, 뜻 없이 수 하나만 남는 줄, 띄어 쓴 수, 로봇이 못 쓰는 기호, 너무 긴 줄은 쓰지 않는지 확인한다."""
    assert not is_writable(tidy_line(line))


@pytest.mark.parametrize('line,right', [
    ('|-7|=7', True), ('A=(-3)×5=-15', True), ('A=(-3)×5=15', False), ('9/4=2.25', True), ('8/3=2.66', False), ('-1/2<-1/3', True), ('-1/2>-1/3', False), ('|-6|>|4|', True),
    ('y=-10÷(-2)=-5', False), ('3x+5=11', True), ('x+1=x+2', False), ('2(x+3)=2x+6', True), ('5a+3b', True), ('1,2,3', True), ('2×3=6,2×4=9', False)])
def test_true(line, right):
    """양쪽이 모두 수이면 계산이 맞는지 보고, 어떤 x로도 참이 될 수 없는 등식도 틀린 줄로 보는지 확인한다."""
    assert is_true(line) == right


@pytest.mark.parametrize('board,steady', [
    (['3x+2=14', '3x=12', 'x=4'], True), (['3x+2=14', '3x=16', 'x=16/3'], False), (['2(x-1)-(x+3)', '=2x-2-x-3', '=x-5'], True), (['2(x-1)-(x+3)', '=2x-2-x+3', '=x+1'], False),
    (['(a+b)×c=a×c+b×c', '=4-9'], True), (['5×(2+3)', '=5×5', '=25'], True), (['5×(2+3)', '=10+3'], False), ([], True)])
def test_steady(board, steady):
    """방정식의 해가 줄마다 다르거나 이어 쓴 계산의 값이 다르면 서로 맞지 않는 칠판으로 보는지 확인한다. 문자에 수를 넣은 줄은 틀린 것이 아니다."""
    assert is_steady(board) == steady


def test_make_lines():
    """쓸 수 있는 줄만 마지막 세 줄까지 LaTeX로 쓰고, 답이 보이지 않으면 답을 붙이는지 확인한다."""
    assert make_lines(['2x=6', 'x=3', '7/3=2.33', '답 3']) == ['2x=6', 'x=3']
    assert make_lines(['2^10=1024', '|-5/2|=5/2', '소금: 20x/100'], '8') == [r'\left|-\frac{5}{2}\right|=\frac{5}{2}', r'\frac{20x}{100}', '8']
    assert make_lines(['가장 큰 수'], '제2사분면') == [] and make_lines(['2^10=1024']) == ['2^{10}=1024']


def test_write_line():
    """문자가 있는 분수도 세로로 쓰는지 확인한다."""
    assert write_line('x/12+x/4=1') == r'\frac{x}{12}+\frac{x}{4}=1' and write_line('y=84/x') == r'y=\frac{84}{x}' and write_line('a/b=A/3') == r'\frac{a}{b}=\frac{A}{3}'
