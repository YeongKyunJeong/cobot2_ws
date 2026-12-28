// 시험용 등록 문제. 교재와 로봇 없이 저장과 분석을 시험할 때만 쓴다.
import { $, api, attempt, make, state } from './common.js';

let problems = [];
let quiz = null;     // 지금 풀고 있는 문제
let unsent = null;   // 응답을 받지 못한 제출. 다시 보낼 때 같은 번호를 쓴다.

/** 등록된 문제와 마지막 결과를 불러와 단원 목록과 문제 목록을 그린다. */
export async function loadProblems() {
  const owner = state.student, loaded = await api('problems');
  if (owner !== state.student) return;
  problems = loaded;
  const chosen = $('unit').value;
  $('unit').replaceChildren(...['전체', ...new Set(problems.map(item => item.unit))].map(name => make('option', name)));
  $('unit').value = chosen || '전체';
  renderProblems();
}

/** 고른 단원의 문제를 마지막 결과와 함께 보여 준다. */
function renderProblems() {
  const unit = $('unit').value;
  $('problem-list').replaceChildren(...problems.filter(item => unit === '전체' || item.unit === unit).map(item => {
    const done = item.last_correct;
    const button = make('button', `${item.question}  ${item.text}  ·  ${done === null ? '안 풀었어요' : done ? '맞았어요' : '다시 풀기'}`);
    button.onclick = () => openQuiz(item);
    return button;
  }));
}

/** 문제 하나를 펼친다. 이전 문제의 답과 해설은 지운다. */
function openQuiz(item) {
  quiz = item;
  unsent = null;
  $('quiz').hidden = !item;
  if (!item) return;
  $('quiz-question').textContent = item.question;
  $('quiz-text').textContent = item.text;
  $('quiz-result').textContent = $('quiz-answer').value = $('quiz-solution').textContent = '';
  $('quiz-solution').hidden = true;
  $('quiz-form').hidden = item.choices.length > 0;
  $('quiz-answer').placeholder = item.kind === 'factors' ? '예: 2^2×3' : '예: 4,  -3/2,  2x+1';
  $('quiz-choices').replaceChildren(...item.choices.map(choice => {
    const button = make('button', choice);
    button.onclick = () => submitAnswer(choice);
    return button;
  }));
  $('quiz').scrollIntoView({ block: 'center' });
}

/** 답을 제출하고 채점 결과를 보여 준다. 응답을 못 받으면 같은 번호로 다시 보낸다. */
async function submitAnswer(answer) {
  if (!answer.trim()) return;
  if (unsent?.answer !== answer) unsent = { attempt_id: crypto.randomUUID(), problem_id: quiz.problem_id, answer };
  await attempt(async () => {
    const { correct, help_used } = await api('attempts', unsent);
    unsent = null;
    $('quiz-result').textContent = (correct ? '맞았어요' : '아직 답이 아니에요') + (help_used ? ' · 도움 받음' : '');
    await loadProblems();
    document.dispatchEvent(new Event('graded'));
  });
}

$('unit').onchange = renderProblems;
$('quiz-close').onclick = () => openQuiz(null);
$('quiz-form').onsubmit = event => { event.preventDefault(); submitAnswer($('quiz-answer').value); };
$('quiz-show').onclick = () => attempt(async () => {
  const { answer, solution } = await api(`problems/${encodeURIComponent(quiz.problem_id)}/solution`, {});
  $('quiz-solution').textContent = `${solution}\n정답  ${answer}`;
  $('quiz-solution').hidden = false;
});
