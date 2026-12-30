// 로봇과 카메라의 연결을 켜고 끄는 두 버튼. 켜졌는지는 백엔드가 보낸 상태로만 표시한다.
import { $, api, attempt } from './common.js';

const WORDS = { OFF: 'OFF', STARTING: '켜는 중', ON: 'ON', STOPPING: '끄는 중', ERROR: 'OFF' };
const NAMES = ['robot', 'camera'];
let shown = null;     // 마지막으로 받은 상태. 연결이 끊겨 있으면 null이다.

/** 두 버튼과 옆의 설명을 지금 상태로 바꾼다. */
export function showDevices(devices) {
  shown = devices;
  const notes = devices ? [devices.message] : [];
  for (const name of NAMES) {
    const button = $(`device-${name}`), item = devices?.items[name];
    button.disabled = !devices?.available || item.state === 'STOPPING';
    button.dataset.state = item?.state ?? '';
    button.setAttribute('aria-checked', String(['ON', 'STARTING'].includes(item?.state)));
    button.querySelector('b').textContent = item ? WORDS[item.state] : '–';
    if (item?.message) notes.push(`${item.name}: ${item.message}`);
  }
  $('device-note').textContent = notes.filter(Boolean).join(' ');
}

/** 켜져 있으면 끄고, 꺼져 있으면 켠다. */
const toggle = (name, on) => attempt(() => api(`devices/${name}`, { on }));

for (const name of NAMES) {
  $(`device-${name}`).onclick = () => {
    const on = ['OFF', 'ERROR'].includes(shown?.items[name].state);
    // 로봇은 켜기 전에 주변을 한 번 확인하게 한다.
    if (name === 'robot' && on) { $('robot-on').returnValue = ''; $('robot-on').showModal(); } else toggle(name, on);
  };
}
$('robot-on').onclose = () => { if ($('robot-on').returnValue === 'on') toggle('robot', true); };
