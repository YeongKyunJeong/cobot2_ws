// 음성으로 말하는 동안 점으로 된 뇌를 띄워 듣고 있음을 알린다. 상태는 백엔드가 보낸 값만 따른다.
import { $ } from './common.js';

const WORDS = { LISTENING: '듣고 있어요', TRANSCRIBING: '무슨 말인지 살펴보고 있어요', SUBMITTING: '전하고 있어요' };
const ERRORS = { NO_TASK_MANAGER: '로봇 선생님과 연결되지 않았어요' };
const ERROR_MS = 5000;     // 오류 안내를 보여 줄 시간
const LOOK = {             // 상태마다 빛이 흐르는 빠르기, 숨 쉬는 크기, 도는 빠르기
  LISTENING: [1.1, .022, .22], TRANSCRIBING: [3.2, .008, .5], SUBMITTING: [5, .03, .9], ERROR: [0, 0, 0] };
const COLORS = {           // 뒤쪽 점, 앞쪽 점, 흐르는 빛, 오류
  day: [[150, 172, 214], [36, 88, 184], [128, 60, 214], [184, 55, 42]],
  night: [[52, 82, 158], [116, 176, 255], [236, 240, 255], [255, 148, 134]] };
const SHADES = 24;         // 점의 색을 이만큼의 단계로 묶어 빠르게 그린다.

const calm = matchMedia('(prefers-reduced-motion: reduce)');
let points = null;         // 점마다 [x, y, z, 바깥 방향 x, y, z, 골에 가까운 정도]
let state = '', last = 'LISTENING', talking = false, frame = 0, yaw = .5, flow = 0, before = 0, timer = 0;
let look = [0, 0, 0], fading = 0;    // fading은 사라지는 동안에도 그릴 마지막 시각

/** 뇌의 점을 처음 쓸 때 한 번만 받는다. */
async function load() {
  if (points) return;
  points = [];
  const bytes = new Int8Array(await (await fetch('/static/brain.bin')).arrayBuffer());
  for (let i = 0; i + 6 < bytes.length; i += 7) {
    points.push([bytes[i] / 50, bytes[i + 1] / 50, bytes[i + 2] / 50, bytes[i + 3] / 127, bytes[i + 4] / 127, bytes[i + 5] / 127, bytes[i + 6] / 127]);
  }
  start();
}

/** 두 색 사이의 색을 만든다. */
const blend = (from, to, amount) => from.map((value, index) => value + (to[index] - value) * amount);

/** 한 장면을 그린다. 골을 따라 빛의 띠가 지나가고, 옆을 향한 점이 밝아 속이 비쳐 보인다. */
function draw(now) {
  const canvas = $('brain'), pen = canvas.getContext('2d'), ratio = Math.min(devicePixelRatio || 1, 2);
  const size = canvas.clientWidth * ratio, seconds = Math.min((now - before) / 1000, .05);
  before = now;
  if (canvas.width !== size) canvas.width = canvas.height = size;
  look = look.map((value, index) => value + (LOOK[state || last][index] - value) * .08);    // 상태가 바뀌어도 부드럽게 잇는다.
  flow += look[0] * seconds;
  yaw += look[2] * seconds;
  const [far, near, light, bad] = COLORS[document.documentElement.dataset.theme === 'night' ? 'night' : 'day'];
  const cos = Math.cos(yaw), sin = Math.sin(yaw), scale = size * .205 * (1 + look[1] * Math.sin(now / 420));
  const groups = Array.from({ length: SHADES * 2 }, () => []);
  for (const [x, y, z, nx, , nz, groove] of points) {
    const depth = z * cos - x * sin, facing = nz * cos - nx * sin;
    const wave = Math.max(0, Math.sin(x * 1.5 + y * 2.1 + z * 1.1 - flow * 2)) ** 6 * groove;
    const front = facing > 0 ? 1 : .28, edge = 1 - Math.abs(facing);
    const bright = Math.min(1, (.16 + .5 * groove * (.45 + .55 * edge) + .22 * edge) * front + wave * front);
    const zoom = 7 / (7 - depth);
    groups[Math.min(SHADES - 1, bright * SHADES | 0) + (wave > .35 ? SHADES : 0)].push(
      size / 2 + (x * cos + z * sin) * zoom * scale, size / 2 - (y + .1 + depth * .2) * zoom * scale, (.75 + bright * 1.15) * zoom * size / 340);
  }
  pen.clearRect(0, 0, size, size);
  groups.forEach((spots, index) => {
    const bright = (index % SHADES + 1) / SHADES, lit = index >= SHADES;
    const color = (state || last) === 'ERROR' ? bad : lit ? blend(near, light, .75) : blend(far, near, bright);
    pen.fillStyle = `rgba(${color.map(Math.round)}, ${.25 + .75 * bright})`;
    pen.beginPath();
    for (let i = 0; i < spots.length; i += 3) {
      pen.moveTo(spots[i] + spots[i + 2], spots[i + 1]);
      pen.arc(spots[i], spots[i + 1], spots[i + 2], 0, 7);
    }
    pen.fill();
  });
  frame = !calm.matches && ($('voice-orb').classList.contains('on') || now < fading) ? requestAnimationFrame(draw) : 0;
}

/** 멈춰 있던 그리기를 시작한다. */
function start() {
  if (frame || !points?.length || !state) return;
  before = performance.now();
  frame = requestAnimationFrame(draw);
}

/** 지금 부르면 알아듣는지를 화면 위에 알린다. 듣는 중인지는 뇌가 보여 주므로 여기서는 나누지 않는다. */
function showReady(voice) {
  const why = !voice ? '꺼져 있어요' : voice.state === 'SPEAKING' ? '말이 끝난 뒤 불러 주세요'
    : voice.state === 'ERROR' && ERRORS[voice.code] ? ERRORS[voice.code] : '';
  $('voice-ready').dataset.state = why ? 'OFF' : 'ON';
  $('voice-ready').textContent = why ? `음성 인식 불가 · ${why}` : '음성 인식 가능 · “선생님”하고 불러 주세요';
}

/** 백엔드가 보낸 음성 상태를 표시한다. voice는 {state, code}이며 음성을 쓰지 않으면 null이다. */
export function showVoice(voice) {
  const next = voice?.state ?? 'IDLE';
  showReady(voice);
  // 부르지 않았는데 들린 소리도 받아쓰므로, 듣기를 시작한 뒤의 받아쓰기만 보여 준다.
  talking = next === 'LISTENING' || next === 'SUBMITTING' || (next === 'TRANSCRIBING' && talking);
  const shown = talking || next === 'ERROR' ? next : '';
  if (shown === state) return;
  clearTimeout(timer);
  const box = $('voice-orb');
  if (shown) {
    if (!state) look = [...LOOK[shown]];
    state = shown;
    $('voice-words').textContent = WORDS[shown] ?? ERRORS[voice.code] ?? '지금은 말을 들을 수 없어요. 글자로 적어 주세요';
    if (shown === 'ERROR') timer = setTimeout(() => box.classList.remove('on'), ERROR_MS);
    box.dataset.state = shown;
    load().then(start);
  }
  box.classList.toggle('on', !!shown);
  if (!shown) { last = state; state = ''; fading = performance.now() + 500; }
}
