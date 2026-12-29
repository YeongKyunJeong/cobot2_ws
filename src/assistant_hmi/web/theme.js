/* Day·Night 화면을 고른다. 처음에는 기기 설정을 따르고, 한 번 고르면 이 브라우저가 기억한다.
   화면이 번쩍이지 않도록 다른 스크립트보다 먼저 읽는다. */
(() => {
  const KEY = 'theme', root = document.documentElement, device = matchMedia('(prefers-color-scheme: dark)');

  /** 전에 고른 화면을 돌려준다. 저장소를 못 쓰면 고르지 않은 것으로 본다. */
  function saved() {
    try { return localStorage.getItem(KEY); } catch { return null; }
  }

  /** 화면 색을 바꾸고 누른 버튼을 표시한다. */
  function apply(theme) {
    root.dataset.theme = theme;
    document.querySelectorAll('[data-set-theme]').forEach(button => button.setAttribute('aria-pressed', button.dataset.setTheme === theme));
  }

  /** 고른 화면이 없으면 기기 설정을 따른다. */
  function refresh() {
    const choice = saved();
    apply(['day', 'night'].includes(choice) ? choice : device.matches ? 'night' : 'day');
  }

  refresh();
  device.addEventListener('change', refresh);
  document.addEventListener('DOMContentLoaded', refresh);
  document.addEventListener('click', event => {
    const button = event.target.closest('[data-set-theme]');
    if (!button) return;
    try { localStorage.setItem(KEY, button.dataset.setTheme); } catch { /* 저장하지 못해도 지금 화면은 바꾼다. */ }
    apply(button.dataset.setTheme);
  });
})();
