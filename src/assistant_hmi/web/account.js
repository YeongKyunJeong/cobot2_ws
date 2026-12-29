// 로그인, 계정 만들기, 이름과 비밀번호 바꾸기.
import { $, api, reason, toast } from './common.js';

const SHORTEST = 4;   // 비밀번호의 최소 글자 수. 서버도 같은 기준으로 확인한다.
const MANY_FAILS = 5; // 이만큼 연달아 틀리면 찾기 방법을 안내한다. 로그인을 막지는 않는다.

let fails = 0;     // 연달아 로그인에 실패한 횟수
let checked = 0;   // 가장 최근 중복 확인의 순서. 늦게 온 이전 답을 버리는 데 쓴다.

/** 로그인 화면을 보여 준다. enter는 로그인에 성공하면 계정 정보로 부를 함수다. */
export function openGate(enter) {
  $('login').hidden = false;
  send($('login-form'), async ({ login_id, password }) => {
    try {
      enter(await api('login', { login_id, password }));
    } catch (error) {
      if (error.status === 403) fails += 1;
      $('many-fails').hidden = fails < MANY_FAILS;
      throw error;
    }
  });
  send($('signup-form'), async ({ name, login_id, password, again }) => {
    if (!usable($('signup-form'), password, again)) return;
    enter(await api('accounts', { name, login_id, password }));
  });
  $('login-form').login_id.focus();
}

/** 이름을 바꾸는 양식을 켠다. show는 저장된 새 이름을 화면에 보여 줄 함수다. */
export function openRename(show) {
  send($('name-form'), async ({ name }) => {
    if (!name.trim()) {
      $('name-form').querySelector('[role=alert]').textContent = '이름을 입력해 주세요';
      return;
    }
    show((await api('name', { name })).name);
    $('account-box').close();
    toast('이름을 바꿨어요');
  });
}

/** 새 비밀번호의 길이와 다시 쓴 값을 확인하고, 맞지 않으면 입력란 아래에서 알린다. */
function usable(form, password, again) {
  const problem = [...password].length < SHORTEST ? '비밀번호는 네 글자 이상으로 정해 주세요'
    : password !== again ? '두 비밀번호가 서로 달라요' : '';
  form.querySelector('[role=alert]').textContent = problem;
  return !problem;
}

/** 양식을 보내는 동안 버튼을 잠그고, 실패한 이유를 양식 안에 보여 준다. */
function send(form, action) {
  form.onsubmit = async event => {
    event.preventDefault();
    const error = form.querySelector('[role=alert]'), button = form.querySelector('button:not([type])');
    error.textContent = '';
    button.disabled = true;
    try {
      await action(Object.fromEntries(new FormData(form)));
    } catch (problem) {
      error.textContent = reason(problem);
    }
    button.disabled = false;
  };
}

/** 아이디가 겹치는지 백엔드에 물어 입력란 아래에 알린다. */
async function checkId() {
  const login_id = $('new-id').value.trim(), order = ++checked;
  const tell = (text, bad) => {
    if (order !== checked) return;
    $('id-note').textContent = text;
    $('id-note').classList.toggle('error', bad);
  };
  if (!login_id) return tell('', false);
  if (/\s/.test(login_id)) return tell('아이디에는 공백을 쓸 수 없어요', true);
  try {
    const { available } = await api('accounts/check', { login_id });
    tell(available ? '사용할 수 있는 아이디예요' : '이미 사용 중인 아이디예요', !available);
  } catch (error) {
    tell(reason(error), true);
  }
}

$('check-id').onclick = $('new-id').onchange = checkId;
$('new-id').oninput = () => { checked += 1; $('id-note').textContent = ''; };
document.querySelectorAll('[data-gate]').forEach(button => {
  button.onclick = () => {
    for (const name of ['login', 'signup', 'find']) $(`${name}-form`).hidden = name !== button.dataset.gate;
    $(`${button.dataset.gate}-form`).querySelector('input, button').focus();
  };
});

$('account-close').onclick = () => $('account-box').close();
$('account-box').onclose = () => {
  for (const form of [$('name-form'), $('password-form')]) {
    form.reset();
    form.querySelector('[role=alert]').textContent = '';
  }
};
send($('password-form'), async ({ current, new: password, again }) => {
  if (!usable($('password-form'), password, again)) return;
  await api('password', { current, new: password });
  $('account-box').close();
  toast('비밀번호를 바꿨어요');
});
