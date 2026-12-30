// 기록 화면. 푼 문제를 쪽별로 묶고, 문제마다 처음부터 지금까지의 시도를 한 줄로 보여 준다.
import { $, gradeText, make, mark, place, state, when } from './common.js';

/** 시도와 풀이 기록을 문제별로 묶어 최근에 본 것부터 반환한다. */
function byProblem() {
  const found = new Map();
  const box = item => {
    if (!found.has(item.problem_id)) found.set(item.problem_id, { problem_id: item.problem_id, page: item.page, number: item.number ?? item.problem_number, question: item.question, text: item.text ?? item.problem_text, tries: [], solutions: [], last: '' });
    return found.get(item.problem_id);
  };
  // 두 목록 모두 최신순으로 오므로 앞에 넣어 오래된 것부터 놓는다.
  state.attempts.forEach(item => box(item).tries.unshift(item));
  state.solutions.filter(item => item.problem_id).forEach(item => box(item).solutions.unshift(item));
  for (const item of found.values()) {
    item.last = [...item.tries.map(row => row.submitted_at), ...item.solutions.map(row => row.requested_at)].sort().at(-1);
  }
  return [...found.values()].sort((a, b) => (a.last === b.last ? 0 : a.last < b.last ? 1 : -1));
}

/** 문제 하나를 펼쳐 볼 수 있는 기록으로 만들어 반환한다. */
function problemCard(item) {
  const box = make('details', '', 'record'), title = make('summary'), marks = make('span', '', 'marks');
  box.dataset.id = item.problem_id;
  marks.append(...item.tries.map(row => mark(row.grade_state)));
  const last = item.tries.at(-1);
  title.append(make('span', place(item), 'muted'), make('span', item.text, 'math'), marks,
    make('span', last ? gradeText(last) : '풀이만 봤어요', 'verdict'));
  const list = make('ol', '', 'timeline');
  const events = [...item.tries.map(row => [row.submitted_at, tryRow(row)]),
    ...item.solutions.map(row => [row.requested_at, solutionRow(row)])];
  list.append(...events.sort((a, b) => (a[0] < b[0] ? -1 : 1)).map(event => event[1]));
  box.append(title, list);
  return box;
}

/** 시도 한 번의 답, 풀이 과정, 피드백, 힌트를 적어 반환한다. */
function tryRow(row) {
  const line = make('li');
  line.append(make('p', when(row.submitted_at), 'muted small'), make('p', gradeText(row), 'strong'));
  if (row.answer) line.append(make('p', `내가 쓴 답  ${[...(row.work ?? []), row.answer].filter((text, index, all) => all.indexOf(text) === index).join('  →  ')}`));
  if (row.feedback) line.append(make('p', row.feedback, 'muted'));
  if (row.hint) line.append(make('p', row.hint, 'hint'));
  return line;
}

/** 로봇에게 받은 풀이 한 번을 적어 반환한다. */
function solutionRow(row) {
  const line = make('li');
  const robot = { SUCCEEDED: row.mode === 'REAL' ? '로봇이 아크릴판에 썼어요' : state.view?.mode === 'REAL' ? '' : '모의 실행이라 로봇은 쓰지 않았어요',
    PREVIEWED: '경로만 미리 확인했어요', CANCELED: '도중에 멈췄어요' }[row.phase] ?? '끝까지 쓰지 못했어요';
  line.append(make('p', when(row.requested_at), 'muted small'), make('p', '풀이를 봤어요', 'strong'),
    make('p', `${row.explanation}\n정답  ${row.answer}`, 'pre board'));
  if (robot) line.append(make('p', robot, 'muted'));
  return line;
}

/** 조건에 맞는 기록을 쪽별로 그린다. 펼쳐 둔 문제는 그대로 펼쳐 둔다. */
export function renderRecords() {
  const target = $('history'), opened = new Set([...target.querySelectorAll('details[open]')].map(box => box.dataset.id));
  const word = $('search').value.replace(/\s/g, ''), date = $('date').value, all = byProblem();
  const onDate = item => !date || [...item.tries.map(row => row.submitted_at), ...item.solutions.map(row => row.requested_at)]
    .some(time => time && new Date(time).toLocaleDateString('sv-SE') === date);
  const shown = all.filter(item => onDate(item) && (place(item) + item.text).replace(/\s/g, '').includes(word)
    && (!$('only-wrong').checked || item.tries.length && item.tries.at(-1).grade_state !== 'CORRECT'));
  const pages = new Map();
  shown.forEach(item => {
    const name = item.question ? '시험용 문제' : item.page ? `${item.page}쪽` : '쪽수를 모르는 문제';
    pages.set(name, [...(pages.get(name) ?? []), item]);
  });
  target.replaceChildren(...(shown.length ? [...pages].flatMap(([name, items]) => {
    const right = items.filter(item => item.tries.at(-1)?.grade_state === 'CORRECT').length;
    const head = make('div', '', 'page-head'), stack = make('div', '', 'stack');
    head.append(make('h2', name), make('span', `${items.length}문제 중 ${right}문제 맞힘`, 'muted'));
    stack.append(...items.sort((a, b) => (a.number ?? '').localeCompare(b.number ?? '', 'ko', { numeric: true })).map(problemCard));
    return [head, stack];
  }) : [make('p', all.length ? '조건에 맞는 문제가 없어요.' : '아직 채점한 문제가 없어요. 한 페이지를 풀고 채점을 받아 보세요.', 'empty')]));
  target.querySelectorAll('details').forEach(box => { box.open = opened.has(box.dataset.id); });
}

$('date').oninput = $('search').oninput = $('only-wrong').onchange = renderRecords;
