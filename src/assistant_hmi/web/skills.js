// 실력 화면. 처음에는 지금 키울 개념을 보이고, 키울 개념·최근 푼 쪽·단원을 고르면 개념 관계도를 연다.
// 판정과 단계는 백엔드가 정한다. 관계의 종류와 설명은 config/concepts.yaml에서 온다.
import { $, api, draw, make, place, state } from './common.js';
import { SYMBOLS } from './symbols.js';

// 단계의 이름, 기준 보기에 적을 뜻과 응원. 뜻의 숫자는 config/analysis.yaml에서 온다.
const LEVELS = {
  WEAK: ['지금 키울 개념', limits => `이해도 0~${full(limits.weak_rate)}`, '연습할수록 가장 크게 오르는 곳이에요. 하나씩 같이 봐요!'],
  PRACTICE: ['거의 다 왔어요', limits => `이해도 ${full(limits.weak_rate) + 1}~${full(limits.practice_rate)}`, '조금만 더 하면 금방 올라가요!'],
  SUSPECT: ['확인해 볼 개념', limits => `푼 문제가 ${limits.min_problems}개보다 적은데, 이어진 개념이 아직 약하거나 푼 문제를 절반 이상 틀린 경우예요.`, '몇 문제만 풀어 보면 확실히 알 수 있어요!'],
  MORE: ['더 풀어 보기', limits => `푼 문제가 ${limits.min_problems}개보다 적어서 아직 이해도를 잴 수 없어요.`, '몇 문제만 더 풀면 내 이해도가 보여요!'],
  GOOD: ['잘하고 있어요', limits => `이해도 ${full(limits.practice_rate) + 1}~${full(limits.mastered_rate) - 1}`, '지금처럼만 하면 돼요!'],
  MASTERED: ['내 것이 됐어요', limits => `이해도 ${full(limits.mastered_rate)}~100. ${limits.mastered_problems}문제 이상을 ${limits.mastered_days}일 이상에 걸쳐 풀었어요.`, '정말 잘했어요. 이제 자신 있게 써먹어요!'],
};
const full = rate => Math.round(100 * (1 - rate));    // 약한 정도를 이해도로 바꾼다.
const ORDER = ['MORE', 'SUSPECT', 'WEAK', 'PRACTICE', 'GOOD', 'MASTERED'];
const ACCURACY = ['아직 몰라요', '낮음', '보통', '높음'];
const RADIUS = 43;
const FIRST = 3;        // 키울 개념을 처음에 몇 개까지 보여 줄지
const DROP = 5;         // 이해도가 이만큼 내려가면 다시 볼 때라고 알린다
// 관계의 종류. 짧은 이름은 선 위에, 긴 문장은 눌렀을 때 나온다. 두 가지가 겹치면 앞의 것을 먼저 적는다.
const KINDS = {
  PREREQUISITE_OF: ['선후', '앞의 개념을 먼저 알아야 해요'], OPPOSITE_OF: ['반대', '서로 반대예요'],
  CONFUSED_WITH: ['헷갈림', '서로 헷갈리기 쉬워요'], SAME_PRINCIPLE: ['같은 원리', '바탕이 되는 생각이 같아요'],
  USED_WITH: ['함께 씀', '한 문제에서 자주 함께 써요'],
};
const BEFORE = 'PREREQUISITE_OF';
let view = 'weak';      // 목차에서 고른 것: weak, recent, unit
let open = null;        // 열린 관계도 {name, ids}. ids가 없으면 고른 개념과 바로 이어진 것만 보여 준다.
let chosen = null;      // 관계도에서 고른 개념
let every = false;      // 키울 개념을 모두 펼쳤는지

/** 개념 번호로 분석 결과를 찾아 반환한다. */
const concept = id => state.review.concepts.find(item => item.id === id);
const seen = item => item.tried > 0;
const weak = item => ['WEAK', 'PRACTICE', 'SUSPECT'].includes(item.level);
const learned = item => ['GOOD', 'MASTERED'].includes(item.level);
const percent = rate => `${Math.round(rate * 100)}%`;
const rank = edge => Object.keys(KINDS).indexOf(edge.kind);
/** 이 개념과 바로 이어진 관계를 종류 순서로 반환한다. */
const edgesOf = id => state.review.edges.filter(edge => [edge.from, edge.to].includes(id)).sort((a, b) => rank(a) - rank(b));
const other = (edge, id) => (edge.from === id ? edge.to : edge.from);

/** 분석을 불러와 그린다. 지난번보다 판정이 올라 양호나 숙달이 된 개념의 이름을 반환한다. */
export async function loadReview() {
  const owner = state.student, before = state.review, loaded = await api('weakness');
  if (owner !== state.student) return [];
  state.review = loaded;
  renderReview();
  if (!before) return [];
  const old = Object.fromEntries(before.concepts.map(item => [item.id, item.level]));
  return loaded.concepts.filter(item => learned(item) && ORDER.indexOf(item.level) > ORDER.indexOf(old[item.id]))
    .map(item => `${item.name} · ${LEVELS[item.level][0]}`);
}

/** 제목, 목차, 고를 목록이나 열린 관계도를 그린다. */
export function renderReview() {
  if (!state.review) return;
  const { concepts, focus, unknown_count } = state.review, tried = concepts.filter(seen), first = focus && concept(focus);
  $('review-title').textContent = !tried.length ? '문제를 풀면 여기에 개념이 하나씩 열려요'
    : !first ? '풀어 본 개념을 모두 잘하고 있어요' : weak(first) ? `‘${first.name}’부터 키워 볼까요?` : `‘${first.name}’, 조금만 더 풀어 볼까요?`;
  $('review-basis').textContent = !tried.length ? '한 페이지를 풀고 “선생님, 다 풀었어요”라고 말해 보세요.'
    : `풀어 본 개념 ${tried.length}개 중 ${tried.filter(learned).length}개를 잘하고 있어요.${unknown_count ? ` 개념을 알 수 없는 ${unknown_count}문제는 뺐어요.` : ''}`;
  document.querySelectorAll('#views [data-view]').forEach(button => button.setAttribute('aria-pressed', button.dataset.view === view));
  $('picks').hidden = !!open;
  $('map-head').hidden = $('skill-grid').hidden = !open;
  if (!open) return renderChoices();
  $('map-name').textContent = open.name ?? `‘${concept(chosen).name}’ 관계도`;
  renderTree();
  renderDetail();
}

/** 고르는 카드 하나를 반환한다. 누르면 그 관계도가 열린다. */
function card(parts, onclick, className = '') {
  const button = make('button', '', `pick ${className}`);
  button.append(...parts);
  button.onclick = onclick;
  return button;
}

/** 목차에서 고른 것에 맞춰 키울 개념, 최근 푼 쪽, 단원을 카드로 놓는다. */
function renderChoices() {
  const { concepts, focus, recent, shelves } = state.review, cards = [];
  let empty = '아직 푼 문제가 없어요.';
  if (view === 'weak') {
    const found = concepts.filter(weak), shown = found.length || !focus ? found : [concept(focus)];
    if (concepts.some(seen)) empty = '지금은 따로 키울 개념이 없어요. 아주 잘하고 있어요!';
    cards.push(...shown.slice(0, every ? undefined : FIRST).map(item => {
      const words = make('span', '', 'words');
      words.append(make('b', item.name), make('span', item.unit, 'muted small'),
        grade(item, true), ...scale(item), make('span', missed(item), 'muted small'), ...push(item));
      return card([disc(item), words], () => show({ id: item.id }), look(item));
    }));
    if (!every && shown.length > FIRST) cards.push(card([make('b', `${shown.length - FIRST}개 더 보기`)], () => { every = true; renderChoices(); }, 'more'));
  } else if (view === 'recent') {
    cards.push(...recent.filter(page => page.concepts.length).map(page => {
      const [, month, day] = page.day.split('-').map(Number), title = page.page ? `${page.page}쪽` : '쪽수를 모르는 문제', words = make('span', '', 'words');
      const names = page.concepts.map(id => concept(id).name);
      words.append(make('b', title), make('span', names.slice(0, 2).join(', ') + (names.length > 2 ? ` 외 ${names.length - 2}개` : ''), 'muted small'),
        make('span', `${month}월 ${day}일 · ${page.tried}문제 중 ${page.wrong ? `${page.wrong}개 틀림` : '모두 맞힘'}`, page.wrong ? 'stage weak' : 'stage'));
      return card([words], () => show({ name: `${month}월 ${day}일에 푼 ${title}`, ids: page.concepts }));
    }));
  } else {
    cards.push(...shelves.map(shelf => {
      const items = shelf.concepts.map(concept), done = items.filter(learned).length, scored = items.filter(item => item.score !== null), again = items.filter(weak).length;
      const words = make('span', '', 'words'), bar = make('i');
      bar.style.setProperty('--done', `${100 * done / items.length}%`);
      const mean = scored.length ? `평균 이해도 ${Math.round(scored.reduce((sum, item) => sum + item.score, 0) / scored.length)} · ` : '';
      words.append(make('b', shelf.name), make('span', `${mean}${items.length}개 중 ${done}개를 잘해요${again ? ` · ${again}개 키우는 중` : ''}`, 'muted small'), bar);
      return card([words], () => show({ name: shelf.name, ids: shelf.concepts }));
    }));
  }
  $('picks').replaceChildren(...(cards.length ? cards : [make('p', empty, 'empty')]));
}

/** 관계도를 연다. ids가 있으면 그 개념들을, 없으면 id와 바로 이어진 개념을 그린다. */
function show({ id, name, ids }) {
  const items = (ids ?? []).map(concept);
  open = { name, ids };
  chosen = id ?? (items.find(item => item.id === state.review.focus) ?? items.find(weak) ?? items.find(seen) ?? items[0]).id;
  renderReview();
  $('map-back').focus({ preventScroll: true });
  $('views').scrollIntoView({ block: 'nearest' });
}

/** 원 안에 기호를, 둘레에 이해도만큼 선을 그려 반환한다. */
function disc(item) {
  const box = make('span', '', 'disc'), ring = draw('svg', { viewBox: '0 0 92 92', 'aria-hidden': 'true' });
  const symbol = SYMBOLS[item.id]?.[0] ?? item.name[0], done = item.score / 100;
  ring.append(draw('circle', { cx: 46, cy: 46, r: RADIUS, class: 'track' }));
  if (done) ring.append(draw('circle', { cx: 46, cy: 46, r: RADIUS, class: 'done', pathLength: 100, 'stroke-dasharray': `${done * 100} 100` }));
  box.append(ring, make('span', symbol, symbol.length > 4 ? 'long' : ''));
  return box;
}

/** 이해도를 100을 기준으로 크게, 단계의 이름을 그 옆에 적어 반환한다. 문제가 부족하면 측정 중이라고 적는다. */
function grade(item, left = false) {
  const box = make('span', '', 'grade'), need = state.review.limits.min_problems - item.tried;
  if (item.score === null) {
    box.append(make('span', '측정 중', 'measuring'));
    if (item.level === 'SUSPECT') box.append(make('span', LEVELS.SUSPECT[0], 'level SUSPECT'));
    if (left && need > 0) box.append(make('span', `${need}문제 더`, 'muted small'));
    return box;
  }
  const score = make('b', item.score, 'score');
  score.append(make('small', '/100'));
  if (left) box.append(make('span', '이해도', 'muted small'));
  box.append(score, make('span', LEVELS[item.level][0], `level ${item.level}`));
  return box;
}

/** 이해도가 0~100 중 어디쯤이고 다음 단계가 어디인지 보여 주는 눈금을 반환한다. 측정 중이면 빈 목록이다. */
function scale(item, names = false) {
  if (item.score === null) return [];
  const { limits } = state.review, marks = [limits.weak_rate, limits.practice_rate, limits.mastered_rate].map(full);
  const box = make('span', '', 'scale'), bar = make('span', '', 'bar'), edges = [0, ...marks, 100];
  box.setAttribute('aria-hidden', 'true');
  bar.style.setProperty('--at', `${item.score}%`);
  bar.append(...marks.map(mark => { const tick = make('i'); tick.style.left = `${mark}%`; return tick; }));
  box.append(bar);
  if (names) {
    const row = make('span', '', 'marks-row');
    row.append(...edges.map(mark => { const text = make('span', mark); text.style.left = `${mark}%`; return text; }));
    box.append(row);
  }
  return [box];
}

/** 이 개념 때문에 틀린 문제 수와 오답률을 문장으로 반환한다. */
function missed(item) {
  if (!item.tried) return '아직 안 풀었어요';
  return `${item.tried}문제 중 ${item.wrong}개 틀림${item.rate === null ? '' : ` · 오답률 ${percent(item.rate)}`}`;
}

/** 얼마나 올랐는지와 다음 목표를 짧게 적어 반환한다. 내려갔으면 숫자 대신 다시 볼 때라고 알린다. */
function push(item) {
  const { limits } = state.review, lines = [];
  if (item.change > 0) lines.push(make('span', `▲ ${limits.trend_days}일 전보다 +${item.change}`, 'up small'));
  else if (item.change <= -DROP) lines.push(make('span', '다시 볼 때가 됐어요', 'muted small'));
  if (item.goal && item.score !== null) lines.push(make('span', `${item.goal.count}문제만 더 맞히면 ‘${LEVELS[item.goal.level][0]}’`, 'goal small'));
  return lines;
}

/** 동그라미 모양을 정하는 이름을 반환한다. 풀어 보지 않은 개념은 점선으로 그린다. */
const look = item => `${item.level}${seen(item) ? '' : ' NONE'}`;

/** 보이는 개념 사이의 배우는 순서를 찾는다. 다른 개념을 거쳐 알 수 있는 선은 뺀다. */
function paths(ids) {
  const next = {}, reach = {};
  state.review.edges.filter(edge => edge.kind === BEFORE).forEach(edge => (next[edge.from] ??= []).push(edge.to));
  const after = id => (reach[id] ??= new Set((next[id] ?? []).flatMap(to => [to, ...after(to)])));
  const links = ids.flatMap(from => ids.filter(to => after(from).has(to)).map(to => ({ from, to })));
  return links.filter(({ from, to }) => !ids.some(middle => after(from).has(middle) && after(middle).has(to)));
}

/** 고른 개념과 바로 이어진 것만 세 줄로 놓는다. 위는 먼저 알 것, 옆은 헷갈리는 것 등 둘까지, 아래는 다음 것이다. */
function nearRows(id) {
  const edges = edgesOf(id), before = edges.filter(edge => edge.kind === BEFORE && edge.to === id).map(edge => edge.from);
  const after = edges.filter(edge => edge.kind === BEFORE && edge.from === id && seen(concept(edge.to))).map(edge => edge.to);
  const [left, right] = [...new Set(edges.map(edge => other(edge, id)))].filter(to => ![...before, ...after].includes(to)
    && (seen(concept(to)) || edges.some(edge => other(edge, id) === to && ['OPPOSITE_OF', 'CONFUSED_WITH'].includes(edge.kind))));
  return [before, [left, id, right].filter(Boolean), after].filter(row => row.length);
}

/** 먼저 배우는 개념이 위에 오도록 줄을 나눈다. */
function depthRows(ids, links) {
  const rows = [], depth = {};
  const level = id => (depth[id] ??= Math.max(0, ...links.filter(link => link.to === id).map(link => level(link.from) + 1)));
  ids.forEach(id => (rows[level(id)] ??= []).push(id));
  return rows;
}

/** 관계도에 그릴 개념의 줄과 선을 정한다. 배우는 순서가 아닌 관계는 고른 개념의 것만 그린다. */
function layout() {
  const links = open.ids ? paths(open.ids).map(link => ({ ...link, edges: steps(link.from, link.to) })) : [];
  const rows = open.ids ? depthRows(open.ids, links) : nearRows(chosen), ids = rows.flat();
  for (const edge of edgesOf(chosen)) {
    if (!ids.includes(other(edge, chosen)) || (open.ids && edge.kind === BEFORE)) continue;
    const same = links.find(link => [edge.from, edge.to].every(id => [link.from, link.to].includes(id)));
    if (same) same.edges.push(edge); else links.push({ from: edge.from, to: edge.to, edges: [edge] });
  }
  return { rows, links };
}

/** 정한 줄대로 개념을 놓고 선을 긋는다. */
function renderTree() {
  const { rows, links } = layout(), focused = $('tree').contains(document.activeElement);
  $('tiers').replaceChildren(...rows.map(row => {
    const tier = make('div', '', 'tier');
    tier.append(...row.map(id => {
      const item = concept(id), node = make('button', '', `skill ${look(item)}${weak(item) ? ' weak' : ''}`);
      node.dataset.id = id;
      node.setAttribute('aria-pressed', id === chosen);
      node.append(disc(item), make('b', item.name), grade(item));
      node.onclick = () => choose(id);
      return node;
    }));
    return tier;
  }));
  if (focused) $('tiers').querySelector('[aria-pressed=true]')?.focus({ preventScroll: true });
  drawLines(links);
}

/** 두 자리 사이를 잇는 선의 모양을 반환한다. 사이에 다른 개념이 있으면 비켜서 긋는다. */
function shape(a, b, nodes, width) {
  const ax = a.left + a.width / 2, bx = b.left + b.width / 2;
  if (Math.abs(a.top - b.top) < 2) {
    const [left, right] = ax < bx ? [a, b] : [b, a], y = a.top + a.middle;
    if (!nodes.some(box => Math.abs(box.top - a.top) < 2 && box.left > left.left + 1 && box.left < right.left - 1)) {
      return `M${left.left + left.width / 2 + left.radius + 6} ${y}H${right.left + right.width / 2 - right.radius - 6}`;
    }
    return `M${ax} ${a.top}C${ax} ${a.top - 40} ${bx} ${a.top - 40} ${bx} ${a.top}`;
  }
  const y1 = a.bottom + 2, y2 = b.top - 2, half = (y1 + y2) / 2, between = nodes.filter(box => box.top > a.top + 1 && box.top < b.top - 1);
  if (!between.length) return `M${ax} ${y1}C${ax} ${half} ${bx} ${half} ${bx} ${y2}`;
  const left = Math.max(4, Math.min(...between.map(box => box.left)) - 10), right = Math.min(width - 4, Math.max(...between.map(box => box.right)) + 10);
  const side = ax + bx < left + right ? left : right, top = Math.min(...between.map(box => box.top)), bottom = Math.max(...between.map(box => box.bottom));
  return `M${ax} ${y1}C${ax} ${top} ${side} ${y1} ${side} ${top}V${bottom}C${side} ${y2} ${bx} ${bottom} ${bx} ${y2}`;
}

/** 화면에 놓인 자리를 재어 선을 긋는다. 고른 개념의 선에는 관계 이름을, 나머지에는 점을 찍는다.
 *  줄을 건너뛰는 선은 고른 개념의 것만 긋는다. 자리가 좁으면 한 단계가 두 줄로 접히므로 줄은 실제 높이로 센다. */
function drawLines(links) {
  drawLines.links = links ?? drawLines.links ?? [];
  const frame = $('tree').getBoundingClientRect(), spots = {};
  if (!frame.width) return;
  $('tiers').querySelectorAll('.skill').forEach(node => {
    const box = node.getBoundingClientRect(), round = node.querySelector('.disc').getBoundingClientRect();
    spots[node.dataset.id] = { left: box.left - frame.left, right: box.right - frame.left, top: box.top - frame.top, bottom: box.bottom - frame.top, width: box.width,
      radius: round.width / 2, middle: round.top + round.height / 2 - box.top };
  });
  const nodes = Object.values(spots), tops = [...new Set(nodes.map(box => Math.round(box.top)))].sort((a, b) => a - b);
  const row = id => tops.indexOf(Math.round(spots[id].top)), near = ({ from, to }) => [from, to].includes(chosen);
  $('lines').setAttribute('viewBox', `0 0 ${frame.width} ${frame.height}`);
  $('lines').replaceChildren();
  $('why').hidden = true;
  for (const link of drawLines.links.filter(link => near(link) || Math.abs(row(link.to) - row(link.from)) === 1)) {
    const [a, b] = [spots[link.from], spots[link.to]].sort((x, y) => x.top - y.top), names = [...new Set(link.edges.map(edge => KINDS[edge.kind][0]))].join(' · ');
    const group = draw('g', { class: `${link.edges[0].kind}${near(link) ? ' near' : ''}`, role: 'button', tabindex: 0,
      'aria-label': `${concept(link.from).name}, ${concept(link.to).name}, ${names}. 설명 보기` });
    // 가는 선도 쉽게 누르도록 보이지 않는 넓은 선을 겹친다.
    const d = shape(a, b, nodes, frame.width), line = draw('path', { d });
    group.append(line, draw('path', { d, class: 'touch' }));
    $('lines').append(group);
    const { x, y } = line.getPointAtLength(line.getTotalLength() / 2), flat = Math.abs(a.top - b.top) < 2;
    if (link.edges[0].kind === BEFORE && !flat) {
      const end = line.getPointAtLength(line.getTotalLength());
      group.append(draw('path', { d: `M${end.x - 5} ${end.y - 7}L${end.x} ${end.y}L${end.x + 5} ${end.y - 7}` }));
    }
    group.append(near(link) ? draw('text', { x, y: y + 5 }, names) : draw('circle', { cx: x, cy: y, r: 5 }));
    group.onclick = () => explain(link, { x, y }, group);
    group.onkeydown = event => { if (['Enter', ' '].includes(event.key)) { event.preventDefault(); group.onclick(); } };
  }
}

/** 두 개념 사이를 잇는 선행 관계를 가장 짧은 길로 찾아 차례대로 반환한다. */
function steps(from, to) {
  const edges = state.review.edges.filter(edge => edge.kind === BEFORE), ways = [[from, []]], met = new Set([from]);
  for (const [at, way] of ways) {
    if (at === to) return way;
    edges.filter(edge => edge.from === at && !met.has(edge.to)).forEach(edge => { met.add(edge.to); ways.push([edge.to, [...way, edge]]); });
  }
  return [];
}

/** 관계 하나의 종류, 두 개념, 설명을 적어 반환한다. 순서가 있는 관계만 화살표로 잇는다. */
function relation(edge) {
  const [name, text] = KINDS[edge.kind], row = make('div', '', 'relation'), kind = make('p', '', 'small');
  kind.append(make('b', name, `kind ${edge.kind}`), make('span', text, 'muted'));
  row.append(kind, make('b', `${concept(edge.from).name} ${edge.kind === BEFORE ? '→' : '↔'} ${concept(edge.to).name}`), make('p', edge.reason));
  return row;
}

/** 누른 선 옆에 두 개념이 어떤 관계이고 왜 이어졌는지 보여 준다. 같은 선을 다시 누르면 닫는다. */
function explain(link, spot, group) {
  const box = $('why'), again = group.classList.contains('open');
  $('lines').querySelectorAll('.open').forEach(other => other.classList.remove('open'));
  box.hidden = again;
  if (again) return;
  group.classList.add('open');
  box.replaceChildren(...link.edges.map(relation));
  const frame = $('tree').getBoundingClientRect(), width = box.offsetWidth;
  box.style.left = `${Math.max(0, Math.min(frame.width - width, spot.x - width / 2))}px`;
  box.style.top = `${spot.y + 16}px`;
}

/** 이해도가 이렇게 나온 까닭을 학생에게 할 말로 반환한다. */
function why(item) {
  const { tried, wrong, reason, level } = item, { limits } = state.review, others = item.evidence.filter(found => !found.direct).length;
  const own = !tried ? '아직 풀어 보지 않은 개념이에요.' : wrong ? ''    // 틀린 수는 바로 위에 이미 적었다.
    : others ? '이 개념 때문에 틀린 문제는 없어요.' : `${tried}문제를 ${tried > 1 ? '모두 ' : ''}맞혔어요.`;
  const more = others ? ` 함께 나온 다른 개념에서 막힌 ${others}문제는 조금만 반영했어요.` : '';
  if (reason === 'near') return `${own}${more} 바로 이어진 개념이 아직 약해서 이 개념도 함께 보면 좋아요.`;
  if (reason === 'days') return `${own}${more} 다른 날에도 맞히면 ‘${LEVELS.MASTERED[0]}’가 돼요.`;
  if (reason === 'count') return `${own}${more} ${(level === 'MORE' ? limits.min_problems : limits.mastered_problems) - tried}문제를 더 풀면 ${level === 'MORE' ? '이해도를 볼 수 있어요.' : `‘${LEVELS.MASTERED[0]}’에 도전할 수 있어요.`}`;
  return (own + more).trim();
}

/** 푼 문제가 많을수록 차오르는 분석 정확도를 그려 반환한다. */
function accuracy(item) {
  const box = make('div', '', 'accuracy'), bar = make('div', '', 'steps'), next = state.review.limits.accuracy_problems[item.accuracy];
  bar.setAttribute('aria-hidden', 'true');
  bar.append(...[1, 2, 3].map(step => make('i', '', step <= item.accuracy ? 'on' : '')));
  box.append(make('p', `분석 정확도 ${ACCURACY[item.accuracy]}`, 'strong'), bar);
  if (next) box.append(make('p', `${next - item.tried}문제를 더 풀면 ‘${ACCURACY[item.accuracy + 1]}’이 돼요.`, 'muted small'));
  return box;
}

/** 판정 기준, 응원, 분석 정확도의 뜻을 표로 채운다. */
function fillCriteria() {
  const { limits } = state.review, [low, middle, high] = limits.accuracy_problems;
  $('criteria-rows').replaceChildren(...Object.entries(LEVELS).map(([level, [name, text, cheer]]) => {
    const row = make('tr'), head = make('th');
    head.scope = 'row';
    head.append(make('span', name, `level ${level}`));
    row.append(head, make('td', text(limits)), make('td', cheer, 'cheer'));
    return row;
  }));
  $('criteria-accuracy').textContent = `푼 문제가 많을수록 정확해져요. ${low}개부터 낮음, ${middle}개부터 보통, ${high}개부터 높음이에요.`;
  $('criteria-retry').textContent = `혼자 힘으로 마지막에 낸 답만 세요. ${retryRule(limits)}`;
}

/** 틀린 문제를 언제 다시 풀면 맞은 것으로 세는지 알려 주는 문장을 반환한다. */
const retryRule = limits => `힌트나 풀이를 본 문제는 ${limits.retry_days}일 뒤에 다시 풀어 맞히면 맞은 문제로 바뀌어요.`;

/** 틀린 문제 하나를 적어 반환한다. */
function wrongRow(found) {
  const row = make('li');
  row.append(make('span', place(found), 'muted small'), make('span', found.text, 'math'));
  if (found.hard) row.append(make('p', '어려운 문제에 도전했어요!', 'cheer small'));
  if (found.cause) row.append(make('p', '이 개념에서 헷갈린 것으로 보여요', 'muted small'));
  else if (!found.direct) row.append(make('p', '함께 나온 다른 개념에서 막힌 문제예요', 'muted small'));
  return row;
}

/** 개념의 뜻과 예시를 적어 반환한다. 설명이 없는 개념이면 빈 목록이다. */
function meaning(item) {
  const [, text, sample] = SYMBOLS[item.id] ?? [];
  if (!text) return [];
  const box = make('div', '', 'meaning'), example = make('p', '', 'example');
  example.append(make('b', '예'), sample);
  box.append(make('p', text), example);
  return [box];
}

/** 고른 개념의 뜻, 이해도와 오답률, 까닭, 분석 정확도, 틀린 문제, 먼저 볼 개념 하나를 적는다. */
function renderDetail() {
  const item = concept(chosen);
  const head = make('div', '', 'skill-head'), names = make('div');
  names.append(make('p', item.unit, 'muted small'), make('h2', item.name), grade(item, true));
  head.append(disc(item), names);
  const verdict = make('div');
  verdict.append(...scale(item, true), make('p', missed(item), 'strong'), ...(why(item) ? [make('p', why(item))] : []), ...push(item), make('p', LEVELS[item.level][2], 'cheer'));
  verdict.className = 'verdict-box';
  const parts = [head, ...meaning(item), verdict, accuracy(item)];
  const wrong = item.evidence.map(wrongRow);
  if (wrong.length) {
    const list = make('ul', '', 'evidence');
    list.append(...wrong.slice(0, 2));
    parts.push(make('h3', `다시 보면 좋은 문제 ${wrong.length}개`), make('p', retryRule(state.review.limits), 'muted small'), list);
    if (wrong.length > 2) {
      const more = make('details'), rest = make('ul', '', 'evidence');
      rest.append(...wrong.slice(2));
      more.append(make('summary', `${wrong.length - 2}개 더 보기`), rest);
      parts.push(more);
    }
  }
  // 막혀 있을 때만, 먼저 볼 개념을 하나만 알려 준다.
  const first = item.before[0];
  if (first && (weak(item) || !seen(item))) {
    const button = make('button', '', 'before');
    button.append(make('b', concept(first.id).name), make('span', first.reason, 'muted small'));
    button.onclick = () => choose(first.id);
    parts.push(make('h3', '막히면 이것부터'), button);
  }
  parts.push(relations(item));
  $('skill').replaceChildren(...parts);
}

/** 이 개념의 관계를 모두 접어 두고 반환한다. 관계도에 다 그리지 못한 것도 여기서 볼 수 있다. */
function relations(item) {
  const box = make('details'), edges = edgesOf(item.id);
  box.append(make('summary', `이어진 관계 모두 보기 ${edges.length}개`), ...edges.map(relation));
  return box;
}

/** 개념을 골라 관계도와 설명을 함께 바꾼다. 지금 관계도에 없으면 그 개념의 관계도를 연다. 좁은 화면에서는 설명이 보이게 내린다. */
function choose(id) {
  if (open.ids && !open.ids.includes(id)) open = {};
  chosen = id;
  renderReview();
  if (matchMedia('(max-width: 959px)').matches) $('skill').scrollIntoView({ block: 'nearest' });
}

/** 관계도를 닫고 목차에서 고른 목록으로 돌아간다. */
function back(next = view) {
  view = next;
  open = null;
  every = false;
  renderReview();
  $('views').querySelector('[aria-pressed=true]').focus();
}

document.querySelectorAll('#views [data-view]').forEach(button => { button.onclick = () => back(button.dataset.view); });
$('map-back').onclick = () => back();
$('criteria-open').onclick = () => { fillCriteria(); $('criteria').showModal(); };
$('criteria-close').onclick = () => $('criteria').close();
document.addEventListener('keydown', event => { if (event.key === 'Escape') $('lines').querySelector('.open')?.onclick(); });
new ResizeObserver(() => drawLines()).observe($('tree'));
