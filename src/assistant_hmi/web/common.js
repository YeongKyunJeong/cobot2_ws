// 여러 화면이 함께 쓰는 상태와 도구. 서버 요청, 안내 문구, 채점 표시를 맡는다.
export const $ = id => document.getElementById(id);

// 지금 로그인한 학생과 백엔드에서 받은 내용. 화면마다 따로 복사하지 않고 여기 하나만 둔다.
export const state = { student: null, view: null, online: false, page: 'study', attempts: [], solutions: [], review: null };

const GRADES = { CORRECT: '맞았어요', INCORRECT: '다시 볼까요?', BLANK: '아직 안 풀었어요', UNCERTAIN: '확인이 필요해요' };
const HELP = { HINT: '힌트 받음', SOLUTION: '풀이 받음' };
// 색연필로 그은 것처럼 보이는 채점 표시. 맞음은 동그라미, 틀림은 빗금이다.
const MARKS = {
  CORRECT: 'M37 7C20 2 6 14 7 31c1 16 16 25 31 20 14-5 19-20 13-32C46 9 34 4 23 9',
  INCORRECT: 'M49 6C38 21 26 37 9 54', UNCERTAIN: 'M20 21c1-13 21-13 21 0 0 9-11 9-11 19M30 51v1' };

/** 글자를 담은 요소를 만들어 반환한다. */
export function make(tag, text = '', className = '') {
  const element = document.createElement(tag);
  element.textContent = text;
  element.className = className;
  return element;
}

/** SVG 요소를 만들어 반환한다. */
export function draw(tag, values, text = '') {
  const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(values)) element.setAttribute(key, value);
  element.textContent = text;
  return element;
}

/** 채점 상태를 색연필 표시로 그려 반환한다. 뜻은 옆의 글자로도 적으므로 화면 읽기에서는 숨긴다. */
export function mark(grade) {
  const svg = draw('svg', { viewBox: '0 0 60 60', class: `mark ${grade}`, 'aria-hidden': 'true' });
  if (MARKS[grade]) svg.append(draw('path', { d: MARKS[grade], pathLength: 1 }));
  return svg;
}

/** 채점 상태와 받은 도움을 한 문장으로 반환한다. */
export function gradeText(item) {
  return GRADES[item.grade_state] + (item.help_used ? ` · ${HELP[item.help] ?? '도움 받음'}` : '');
}

/** 채점한 문제 한 줄을 답안지 모양으로 만들어 반환한다. 힌트는 요청한 문항에만 있다. */
export function sheetRow(item) {
  const row = make('li'), number = make('span', item.number || '–', 'no'), body = make('div');
  number.append(mark(item.grade_state));
  if (item.pageNote) body.append(make('p', item.pageNote, 'muted'));
  body.append(make('p', item.text, 'math'), make('p', item.feedback ?? '', 'muted'));
  if (item.hint) body.append(make('p', item.hint, 'hint'));
  row.append(number, body, make('span', gradeText(item), 'verdict'));
  return row;
}

/** 교재에서 문제의 위치를 '12쪽 3번'처럼 반환한다. 시험용 문제는 질문 문장을 쓴다. */
export function place(item) {
  return item.question ?? ([item.page && `${item.page}쪽`, item.number && `${item.number}번`].filter(Boolean).join(' ') || '위치 모름');
}

/** 시각 문자열을 '12월 28일 오후 2:10'처럼 짧게 반환한다. */
export function when(text) {
  return text ? new Date(text).toLocaleString('ko-KR', { month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '';
}

/** 화면 아래에 안내를 잠시 보여 준다. */
export function toast(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { $('toast').hidden = true; }, 4000);
}

/** 백엔드에 요청하고 JSON을 반환한다. 거절되면 사유와 status가 담긴 오류를 낸다. */
export async function api(path, body) {
  const response = await fetch('/api/' + path, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (response.ok) return data;
  const detail = data.detail;
  const message = detail?.message ?? (typeof detail === 'string' ? detail : '요청을 처리하지 못했어요');
  throw Object.assign(new Error(message), { status: response.status });
}

/** 오류를 학생에게 보여 줄 문장으로 바꾼다. */
export function reason(error) { return error.status ? error.message : '백엔드에 연결할 수 없어요'; }

/** 버튼 동작을 실행하고, 실패하면 이유를 안내한다. 로그인이 풀렸으면 로그인 창으로 돌아간다. */
export async function attempt(action) {
  try {
    return await action();
  } catch (error) {
    if (error.status === 401 && state.student) location.reload();
    else toast(reason(error));
  }
}
