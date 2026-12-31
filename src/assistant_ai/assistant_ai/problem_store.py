"""채점 결과에는 물음만 싣고, 풀이에 필요한 문제 전체(보기와 선택지)는 파일에 따로 보관한다. ROS를 사용하지 않는다.

채점 노드가 적고 풀이 노드가 읽는다. 두 노드는 같은 PC의 같은 폴더에서 실행한다. 교재의 인쇄된 글만 적고 학생의 답은 적지 않는다.
"""
import json
import os
import re
from pathlib import Path

from assistant_ai.equation import OTHER, add_ask
from assistant_ai.multiple import split_multiple

MOST = 3000  # 보관할 문제 수. 넘으면 오래된 것부터 버린다
# 보기 상자가 시작하는 곳. '• 보기 •'처럼 제목만 있는 줄이거나, 제목을 못 읽었으면 'ㄱ. …'으로 시작하고 뒤에 'ㄴ.'이 나오는 줄이다
BOX = re.compile(r'^[^\w\n]*보\s*기[^\w\n]*$|^\W*ㄱ\s*[.:](?=.*?ㄴ\s*[.:])', re.M | re.S)


def cut_question(text):
    """문제 글에서 물음만 반환한다. 선택지(①~⑤)와 보기 상자는 뺀다. 예: '다음 중 옳은 것은?\\n①2x=2\\n②…' → '다음 중 옳은 것은?'"""
    problem = split_multiple(text)
    question = problem.body if problem else text[:text.index('①')] if '①' in text else text
    return (BOX.split(question)[0].strip() or question).strip()


def cut_printed(text):
    """소문항 (1), (2)가 있는 글에서 물음 뒤에 학생이 쓴 줄을 뺀다. 풀이를 위해 밖으로 보내는 글에 학생의 글씨가 섞이지 않게 한다."""
    parts = re.split(r'^(?=\(\d\))', text, flags=re.M)
    if len(parts) < 2 or '①' in text:
        return text
    kept = []
    for part in parts[1:]:
        ends = list(re.finditer(r'[시지][오요]\s*[.,]?', part))
        kept.append((part[:ends[-1].end()] if ends else part.split('\n')[0]).strip())
    return '\n'.join([parts[0].strip(), *kept]).strip()


def add_notice(text, kind, words):
    """문제 글 뒤에 무엇을 묻는지 괄호로 묶어 붙인다. kind는 안내문이 묻는 것, words는 안내문의 인쇄된 글이다(grade.Grade와 같다).

    규칙으로 아는 안내문이면 정해 둔 말을, 모르는 안내문이면 인쇄된 글을 붙인다. 안내문이 없으면 그대로다. 예: '-3' → '-3 (다음 수의 절댓값을 구하시오)'
    """
    return f'{text} ({words})' if words and kind in ('', OTHER, 'unknown') else add_ask(text, kind)


class ProblemStore:
    """문제 번호와 물음으로 문제 전체를 찾는 보관함."""

    def __init__(self, path):
        """path는 JSON 파일이다. 없으면 처음 적을 때 만든다."""
        self.path = Path(path)

    def load(self):
        """보관한 [{id, page, number, question, full}]을 오래된 것부터 반환한다. 파일이 없거나 깨졌으면 빈 목록이다."""
        try:
            rows = json.loads(self.path.read_text(encoding='utf-8'))
            return rows if isinstance(rows, list) else []
        except (OSError, ValueError):
            return []

    def save(self, rows):
        """새로 채점한 문제를 더한다. 쓰다가 꺼져도 앞의 것이 남도록 새 파일에 적고 바꾼다."""
        new = {row['id'] for row in rows}
        kept = [*(row for row in self.load() if row.get('id') not in new), *rows][-MOST:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fresh = self.path.with_suffix('.new')
        fresh.write_text(json.dumps(kept, ensure_ascii=False, indent=0), encoding='utf-8')
        os.replace(fresh, self.path)

    def find(self, candidate_id, number, question):
        """문제 전체를 반환한다. 못 찾으면 받은 물음 그대로다.

        예전에 채점한 문제는 candidate_id 없이 온다. '다음 중 옳은 것은?'처럼 물음과 번호가 같은 문제가 다른 쪽에도 있으면 짐작하지 않는다.
        """
        rows = [row for row in self.load() if row.get('question') == question and row.get('number') == number]
        if exact := [row for row in rows if candidate_id and row.get('id') == candidate_id]:
            return exact[-1]['full']
        return rows[-1]['full'] if len({row.get('page') for row in rows}) == 1 else question
