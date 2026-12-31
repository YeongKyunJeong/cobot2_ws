// 학생 웹의 시작점과 공부 화면. 요청은 HTTP로 보내고, 진행 상태는 WebSocket으로 받아 그린다.
// 작업의 성공과 완료는 스스로 판단하지 않고 백엔드가 보낸 내용만 표시한다. 로봇에는 직접 접근하지 않는다.
import { openGate, openRename } from './account.js';
import { $, api, attempt, make, place, sheetRow, state } from './common.js';
import { showDevices } from './devices.js';
import { loadProblems } from './practice.js';
import { renderRecords } from './records.js';
import { loadReview } from './skills.js';
import { showVoice } from './voice.js';

const ITEM_STATUS = { DONE: '완료', ACTIVE: '진행 중', WAITING: '대기', STOPPED: '완료 안 됨', UNRESOLVED: '미확인' };
// 요청 종류마다 학생에게 보여 줄 단계와, 각 단계에 해당하는 phase.
const FLOWS = {
  GRADE: [['물러나기', 'EXECUTING'], ['촬영', 'OBSERVING'], ['채점', 'GRADING'], ['로봇 물러나기', 'RETREATING']],
  SOLVE: [['문제 확인', 'OBSERVING', 'WAITING_USER'], ['풀이 만들기', 'SOLVING'], ['아크릴판에 쓰기', 'EXECUTING'], ['마무리', 'VERIFYING', 'RETREATING']] };

let socket = null;
let unsent = null;     // 응답을 받지 못한 요청. 다시 보낼 때 같은 번호를 쓴다.
let sending = false;
let grown = { task: '', names: [] };   // 방금 끝난 작업으로 단계가 오른 개념
let chosenPage = { session: null, name: '' };  // 공부를 마친 뒤 고른 쪽
let sheetTask = '';    // 풀이 대신 채점 결과를 펴 둔 풀이 작업. 새 풀이를 부탁하면 다시 풀이가 보인다.
let blockedTask = '';  // 물건을 치워 달라는 창을 이미 띄운 작업
let drawnChat = '';    // 마지막으로 그린 대화. 새 줄이 있을 때만 다시 그린다.
let drawnSheet = '';   // 채점 표시를 그리는 움직임을 새 결과에서 한 번만 보이려고 기억한다.

/** 이름을 화면 위와 계정 창에 보여 준다. 양식은 닫으면 이 이름으로 되돌아온다. */
function showName(name) {
  state.student.name = name;
  $('account').textContent = $('account-name').textContent = $('name-form').elements.name.defaultValue = name;
}

/** 로그인이 끝나면 기록을 불러오고 실시간 연결을 시작한다. */
function enter(account) {
  state.student = account;
  $('login').remove();
  $('app').hidden = false;
  showName(account.name);
  openRename(name => { showName(name); render(); });
  $('account-id').textContent = `아이디 ${account.login_id}`;
  render();
  connect();
  loadRecords();
  attempt(loadReview);
}

/** 실시간 연결을 만든다. 끊기면 로그인이 유효한 동안 다시 연결한다. */
function connect() {
  const current = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws`);
  socket = current;
  current.onmessage = event => {
    if (socket !== current) return;
    const before = state.view, view = JSON.parse(event.data);
    state.view = view;
    state.online = true;
    // 새로 접속했을 때 진행 중이거나, 말로 새 작업을 시작하면 공부 화면을 연다.
    if (view.task_id && !view.finished && before?.task_id !== view.task_id) state.page = 'study';
    render();
    if (view.storage === 'SAVED' && before && before.storage !== 'SAVED') refresh();
  };
  current.onclose = async () => {
    if (socket !== current) return;
    state.online = false;
    render();
    await new Promise(resolve => setTimeout(resolve, 1500));
    if (socket !== current) return;
    try {
      if ((await api('me')).student_id !== state.student.student_id) return location.reload();
    } catch (error) {
      if (error.status === 401) return location.reload();
    }
    connect();
  };
}

/** 푼 문제와 풀이 기록을 불러온다. 도중에 학생이 바뀌었으면 받은 내용을 버린다. */
async function loadRecords() {
  const owner = state.student;
  await attempt(async () => {
    const [solutions, attempts] = await Promise.all([api('history'), api('attempts')]);
    if (owner === state.student) Object.assign(state, { solutions, attempts });
  });
  render();
}

/** 새 결과가 저장되면 기록과 실력을 다시 불러오고, 단계가 오른 개념을 공부 화면에 알린다. */
function refresh() {
  const task = state.view?.task_id;
  loadRecords();
  attempt(async () => { grown = { task, names: await loadReview() }; render(); });
}

/** 작업을 요청한다. 응답을 못 받아 다시 보낼 때는 같은 번호를 써서 두 번 실행되지 않게 한다. */
async function ask(text) {
  if (!text.trim() || sending) return;
  sending = true;
  render();
  if (unsent?.text !== text) unsent = { request_id: crypto.randomUUID(), text };
  await attempt(async () => {
    try {
      await api('tasks', unsent);
      $('text').value = '';
    } catch (error) {
      // 504는 접수됐는지 알 수 없는 경우라 다시 누르면 같은 번호로 보낸다.
      if (error.status && error.status !== 504) unsent = null;
      throw error;
    }
    unsent = null;
  });
  sending = false;
  render();
}

/** 지금 하는 일을 큰 제목 하나로 정해 [제목, 덧붙일 말]로 반환한다. */
function headline(view) {
  if (!view.task_id) {
    if (view.notice) return ['잠시 기다려 주세요', ''];
    if (view.desk_busy) return [view.message, '끝나면 바로 시작할 수 있어요.'];
    return [`${state.student.name}님, 한 페이지를 풀어 볼까요?`, ''];
  }
  if (view.prompt) return ['', ''];
  if (view.phase === 'BLOCKED') return [view.message, '작업이 멈췄어요. 로봇은 저절로 다시 움직이지 않아요.'];
  if (view.phase === 'CANCELING') return [view.message, '물건을 안전하게 내려놓는 동안 로봇이 움직일 수 있어요.'];
  if (view.intent === 'GRADE' && view.phase === 'SUCCEEDED' && view.grades.length) {
    const right = view.grades.filter(grade => grade.grade_state === 'CORRECT').length;
    const unread = view.grades.filter(grade => grade.grade_state === 'UNCERTAIN').length;
    return [`${view.grades.length}문제 중 ${right}문제를 맞혔어요`, right === view.grades.length
      ? '모두 맞혔어요. 다음 페이지로 가 볼까요?' : unread
        ? `글씨를 읽지 못한 문제가 ${unread}개 있어요. 답을 또렷하게 쓰고 다시 채점해 주세요.` : '다시 풀어 보고, 막히면 힌트를 부탁하세요.'];
  }
  if (view.phase === 'SUCCEEDED' && (view.intent === 'PREPARE' || (view.intent === 'FETCH' && view.has_book))) return [view.message, '책을 펴고 한 페이지를 풀어 보세요.'];
  return [view.message, ''];
}

/** 문항들의 쪽수를 '12, 13쪽'처럼 이어 붙인다. 쪽수를 모르면 other를 쓴다. */
function pagesOf(rows, other) {
  const pages = [...new Set(rows.map(row => row.page).filter(Boolean))];
  return pages.length ? `${pages.join(', ')}쪽` : other;
}

/** 풀이를 보다가 돌아갈 채점 결과를 고른다. 풀이한 문제의 쪽을 마지막으로 채점한 것이며, 없으면 가장 최근에 채점한 쪽이다. */
function gradedBefore(view) {
  const graded = state.attempts.filter(item => !item.question);
  const last = graded.find(item => view.page && item.page === view.page) ?? graded[0];
  return last ? graded.filter(item => item.submitted_at === last.submitted_at) : [];
}

/** 답안지에 보여 줄 제목과 문항을 고른다. 채점한 결과가 없으면 지난번에 푼 페이지를 쓴다. */
function sheetContent(view) {
  if (['GRADE', 'HINT'].includes(view.intent) && view.finished && view.grades.length) {
    return [pagesOf(view.grades, '채점 결과'), view.grades.map(grade => ({ ...grade, number: grade.problem_number, text: grade.problem_text }))];
  }
  if (view.intent === 'SOLVE' && sheetTask === view.task_id && !view.prompt) {
    const rows = gradedBefore(view);
    return [`${pagesOf(rows, '')} 채점 결과`.trim(), rows];
  }
  const last = state.attempts.find(item => !item.question);
  if (view.intent === 'CLEANUP' && view.finished) {
    // 같은 문제를 여러 번 풀었으면 마지막 결과만 보여 준다.
    const today = new Map(state.attempts.filter(item => item.session_id === view.session_id).reverse().map(item => [item.problem_id, item]));
    const order = (a, b) => a.localeCompare(b, 'ko', { numeric: true });
    return ['오늘 푼 문제', [...today.values()].sort((a, b) => order(a.page ?? '', b.page ?? '') || order(a.number ?? '', b.number ?? ''))];
  }
  if (view.task_id || view.desk_busy || !last) return ['', []];
  const rows = state.attempts.filter(item => item.submitted_at === last.submitted_at);
  return [`지난번에 푼 ${pagesOf(rows, '문제')}`, rows];
}

/** 공부를 마친 뒤 여러 쪽을 풀었으면 고른 쪽의 문항만 남기고, 제목에 그 쪽에서 맞힌 수를 붙인다. 처음에는 첫 쪽을 보인다. */
function onePage(view, title, rows) {
  const name = row => (row.page ? `${row.page}쪽` : '그 밖의 문제'), pages = [...new Set(rows.map(name))];
  if (chosenPage.session !== view.session_id || !['전체', ...pages].includes(chosenPage.name)) chosenPage = { session: view.session_id, name: pages[0] };
  renderPages(pages.length > 1 ? ['전체', ...pages] : []);
  if (pages.length < 2) return [title, rows];
  const shown = chosenPage.name === '전체' ? rows : rows.filter(row => name(row) === chosenPage.name);
  const right = shown.filter(row => row.grade_state === 'CORRECT').length;
  return [`${title} · ${chosenPage.name} ${shown.length}문제 중 ${right}문제 맞힘`, shown];
}

/** 쪽을 고르는 버튼을 그린다. 고를 것이 없으면 숨긴다. */
function renderPages(names) {
  const box = $('sheet-pages');
  box.hidden = !names.length;
  if ([...box.children].map(button => button.textContent).join() !== names.join()) {
    box.replaceChildren(...names.map(name => {
      const button = make('button', name, 'tag');
      button.onclick = () => { chosenPage.name = name; render(); };
      return button;
    }));
  }
  [...box.children].forEach(button => button.setAttribute('aria-pressed', String(button.textContent === chosenPage.name)));
}

/** 지금 하기 알맞은 말의 묶음을 고른다. 추천일 뿐이며 다른 말도 언제든 할 수 있다. */
function nextStep(view) {
  if (!view.task_id || view.phase !== 'SUCCEEDED') return 'START';
  if (view.intent === 'GRADE') return view.grades.some(grade => grade.grade_state !== 'CORRECT') ? 'STUCK' : 'END';
  return { CLEANUP: 'START', RETURN: 'START' }[view.intent] ?? 'DONE';
}

/** 말하는 방법에서 지금 할 말을 눈에 띄게 하고, 틀린 문제가 있으면 그 번호로 예를 든다. */
function renderGuide(view) {
  const step = nextStep(view), wrong = (view.grades ?? []).find(grade => grade.grade_state !== 'CORRECT');
  document.querySelectorAll('.say').forEach(box => box.classList.toggle('now', box.dataset.step === step));
  document.querySelectorAll('.which').forEach(spot => { spot.textContent = wrong?.problem_number || '3'; });
}

/** 현재 작업의 질문, 채점 결과, 해설, 물건 상태를 공부 화면에 표시한다. */
function renderStage(view) {
  const running = !!view.task_id && !view.finished, solving = view.intent === 'SOLVE';
  const [title, note] = headline(view);
  $('stage').className = [running ? 'running' : '', ['FAILED', 'BLOCKED'].includes(view.phase) ? 'trouble' : ''].join(' ');
  $('request').textContent = view.request_text ? `“${view.request_text}”` : '';
  $('message').textContent = title;
  $('message-note').textContent = note;
  $('call').hidden = !!view.task_id || !!view.notice || view.desk_busy;
  $('grown').hidden = running || !grown.names.length || grown.task !== view.task_id;
  $('grown').textContent = grown.names.join(',  ');

  const flow = running ? FLOWS[view.intent] ?? [] : [];
  // 풀이가 나오기 전의 로봇 동작은 판서가 아니라 촬영 자세로 가는 것이다.
  const phase = view.filming || solving && view.phase === 'EXECUTING' && !view.check_state ? 'OBSERVING' : view.retreating ? 'RETREATING' : view.phase;
  const now = flow.findIndex(step => step.includes(phase));
  $('flow').hidden = !flow.length || now < 0;
  $('flow').replaceChildren(...flow.map(([name], index) => {
    const step = make('li', name, index < now ? 'done' : index === now ? 'now' : '');
    if (index === now) step.setAttribute('aria-current', 'step');
    return step;
  }));

  $('prompt').hidden = !view.prompt;
  if (view.prompt && $('prompt').dataset.id !== view.prompt.prompt_id) {
    const { prompt_id, question, choices } = view.prompt, task = view.task_id;
    $('prompt').dataset.id = prompt_id;
    $('question').textContent = question;
    $('choices').replaceChildren(...choices.map(choice => {
      const button = make('button', choice.label, choice.choice_id.toLowerCase() === 'confirm' ? 'primary' : '');
      button.onclick = () => attempt(() => api(`tasks/${task}/answer`, { prompt_id, choice_id: choice.choice_id }));
      return button;
    }));
  }
  $('choices').querySelectorAll('button').forEach(button => { button.disabled = !state.online; });

  $('items').hidden = !view.items?.length;
  $('items').replaceChildren(...(view.items ?? []).map(item => {
    const row = make('li', item.name, item.status);
    row.append(make('span', ITEM_STATUS[item.status]));
    return row;
  }));

  const sheet = sheetContent(view);
  if (view.intent !== 'CLEANUP') renderPages([]);
  const [sheetTitle, found] = view.intent === 'CLEANUP' ? onePage(view, ...sheet) : sheet;
  // 두 쪽을 함께 풀었으면 같은 번호가 헷갈리지 않게 문항마다 쪽수를 붙인다.
  const mixed = new Set(found.map(row => row.page)).size > 1;
  const rows = found.map(row => ({ ...row, pageNote: mixed && row.page ? `${row.page}쪽` : '' }));
  $('grades').hidden = !rows.length;
  $('grades-title').textContent = sheetTitle;
  const content = JSON.stringify(rows);
  if (drawnSheet !== content) {
    $('sheet').classList.toggle('fresh', view.intent === 'GRADE');
    $('sheet').replaceChildren(...rows.map(sheetRow));
    drawnSheet = content;
  }

  // 풀이와 채점 결과를 오간다. 화면만 바꾸며 로봇이 하던 일은 그대로 이어진다.
  const showing = solving && rows.length > 0;
  $('swap').hidden = !solving || !!view.prompt || !gradedBefore(view).length;
  $('swap').textContent = !showing ? '← 채점 결과로 돌아가기' : view.problem_number ? `${view.problem_number}번 풀이 보기 →` : '풀이로 돌아가기 →';
  $('swap').onclick = () => { sheetTask = showing ? '' : view.task_id; render(); };
  $('solution').hidden = !solving || showing || !view.problem_text || !!view.prompt || view.phase === 'CANCELED';
  if (!$('solution').hidden) renderSolution(view);

  $('stop').hidden = !view.can_cancel;
  $('cancel').disabled = !state.online;
  $('stop-note').textContent = view.mode === 'MOCK' ? '모의 실행이라 로봇은 움직이지 않아요.' : '';
  // 눈에 띄는 버튼은 한 화면에 하나만 둔다. 공부를 마친 뒤에는 실력 보기가 다음 할 일이다.
  const done = view.intent === 'CLEANUP' && view.finished && rows.length > 0;
  document.querySelector('.grade-button').classList.toggle('primary', !done);
  $('summary').hidden = view.intent !== 'CLEANUP' || !view.finished || !rows.length;
}

const RED_BOX = ' 사진에서 빨간 선으로 두른 물건을 옮겨 주세요.';
/** 막힌 곳마다 창의 제목, 까닭, 사진이 있을 때 덧붙일 말. */
const BLOCKS = {
  PATH: () => ({ title: '물건을 치워 주세요', why: '로봇이 지나갈 길이 막혀서 멈췄어요.', what: RED_BOX }),
  PLACE: () => ({ title: '물건을 놓을 자리를 비워 주세요', why: '놓을 자리에 다른 물건이 있어서 로봇이 멈췄어요.', what: '' }),
  BESIDE: item => ({ title: `${item} 옆을 비워 주세요`, why: `${item} 바로 옆에 다른 물건이 있어서 로봇이 집지 못했어요.`, what: RED_BOX }),
  CUP: () => ({ title: '펜을 조금 옮겨 주세요', why: '펜이 연필꽂이에 너무 붙어 있어서 로봇이 집지 못했어요. 연필꽂이에서 조금 떼어 놓아 주세요.', what: '' }),
};

/** 로봇의 길이나 집을 물건의 옆이 막히면 물건을 치워 달라는 창을 작업마다 한 번 띄운다. 새 작업이 시작되면 닫는다. */
function renderBlocked(view) {
  const box = $('blocked'), { blocked, task_id } = view;
  if (!blocked) { if (box.open) box.close(); return; }
  const { title, why, what } = BLOCKS[blocked.kind](blocked.item);
  $('blocked-title').textContent = title;
  $('blocked-figure').hidden = !blocked.photo;
  $('blocked-text').textContent = why + (blocked.photo ? what : '');
  $('blocked-caption').textContent = view.mode === 'MOCK' ? '모의 실행이라 그린 그림이에요' : '로봇이 방금 본 책상이에요';
  const photo = `/api/tasks/${task_id}/blocked.jpg`;
  if (blocked.photo && $('blocked-photo').getAttribute('src') !== photo) $('blocked-photo').src = photo;
  if (blockedTask === task_id) return;
  blockedTask = task_id;
  box.returnValue = '';
  if (!box.open) box.showModal();
}

/** 읽은 문제와 검산을 통과한 단계별 해설을 표시한다. */
function renderSolution(view) {
  $('number').textContent = place({ page: view.page, number: view.problem_number });
  $('problem').textContent = view.problem_text;
  const lines = view.explanation ? view.explanation.split('\n')
    : [view.check_state === 'FAILED' ? '풀이가 맞는지 확인하지 못해 보여 드리지 않아요.' : '풀이를 만들고 맞는지 확인하고 있어요.'];
  $('steps').replaceChildren(...lines.map(line => {
    // 해설이 판서용 식으로 끝나면 식을 따로 강조한다.
    const formula = view.board_lines.find(text => line.endsWith(text) && line !== text);
    const row = make('li');
    row.append(make('span', formula ? line.slice(0, -formula.length).trim() : line));
    if (formula) row.append(make('b', formula, 'math'));
    return row;
  }));
  $('answer').textContent = view.answer ? `정답  ${view.answer}` : '';
}

/** 내가 한 말과 Doorain의 답을 그린다. 맨 아래를 보고 있었으면 새 말을 따라 내려간다. */
function renderChat(lines) {
  const box = $('chat-lines'), content = JSON.stringify(lines);
  $('chat').hidden = !lines.length;
  if (drawnChat === content) return;
  const follow = box.scrollTop + box.clientHeight >= box.scrollHeight - 8, seen = box.lastChild?.dataset.id ?? 0;
  drawnChat = content;
  box.replaceChildren(...lines.map(({ id, who, text }) => {
    const row = make('li', '', who === 'STUDENT' ? 'me' : 'doorain');
    row.dataset.id = id;
    if (id > seen) row.classList.add('new');
    row.append(make('span', who === 'STUDENT' ? '나' : 'Doorain', 'who-said'), make('p', text));
    return row;
  }));
  if (follow) box.scrollTop = box.scrollHeight;
}

/** 기억하고 있는 상태로 현재 화면을 다시 그린다. */
function render() {
  const { view, online, page } = state, busy = view?.desk_busy ?? false;
  for (const name of ['study', 'review', 'records', 'practice']) $(name).hidden = page !== name;
  document.querySelectorAll('nav button').forEach(button => (button.dataset.page === page
    ? button.setAttribute('aria-current', 'page') : button.removeAttribute('aria-current')));
  $('offline').hidden = online || !view;
  $('notice').hidden = !online || !view?.notice;
  $('notice').textContent = view?.notice ?? '';
  $('unsaved').hidden = view?.storage !== 'UNSAVED';
  $('desk').textContent = !online ? '상태 확인 중' : (view.mode === 'MOCK' ? '모의 실행 · ' : '') + (view.notice ? '장비 확인 중' : busy ? '학습대 사용 중' : '학습대 비어 있음');
  $('desk').className = 'desk' + (!online ? ' off' : busy ? ' busy' : '');
  $('tools').hidden = view?.mode !== 'MOCK';
  $('scenario-row').hidden = !view?.scenarios;
  document.querySelectorAll('[data-ask], #ask-form button, #voice button').forEach(button => { button.disabled = !online || busy || sending; });
  $('ask').hidden = !view || busy;
  showVoice(online ? view?.voice : null);
  showDevices(online ? view?.devices : null);
  if (view) { renderStage(view); renderGuide(view); renderChat(view.chat ?? []); renderBlocked(view); }
  if (page === 'records') renderRecords();
}

document.querySelectorAll('[data-page]').forEach(button => {
  button.onclick = () => {
    state.page = button.dataset.page;
    render();
    scrollTo(0, 0);
    if (state.page === 'practice') attempt(loadProblems);
  };
});
document.querySelectorAll('[data-ask]').forEach(button => { button.onclick = () => ask(button.dataset.ask); });
document.addEventListener('graded', refresh);
$('ask-form').onsubmit = event => { event.preventDefault(); ask($('text').value); };
$('voice').onsubmit = event => {
  event.preventDefault();
  attempt(async () => { await api('mock/voice', { text: $('voice-text').value }); $('voice-text').value = ''; });
};
$('cancel').onclick = () => attempt(() => api(`tasks/${state.view.task_id}/cancel`, {}));
$('scenario').onchange = event => attempt(() => api('mock/scenario', { name: event.target.value }));
$('blocked').onclose = () => { if ($('blocked').returnValue === 'again' && state.view.blocked) ask(state.view.request_text); };
$('zoom').onclick = () => { $('big').querySelector('p').textContent = state.view.problem_text; $('big').showModal(); };
$('account').onclick = () => $('account-box').showModal();
// 새로고침해 화면과 입력란에 남은 이전 학생의 내용을 모두 없앤다.
$('logout').onclick = () => attempt(async () => {
  await api('logout', {});
  document.querySelectorAll('input:not([type=checkbox])').forEach(input => { input.value = ''; });
  location.reload();
});

// 새로고침했을 때 이미 로그인했으면 바로 복원한다.
// 로그인하면 새로고침해 처음 화면부터 시작한다.
history.scrollRestoration = 'manual';
api('me').then(enter, () => openGate(() => location.reload()));
