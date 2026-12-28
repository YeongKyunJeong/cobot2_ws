/* 로그인 표지의 뇌를 천천히 돌린다. 움직이는 그림을 다 받을 때까지는 멈춘 표지를 그대로 보여 준다. */
const login = document.getElementById('login'), root = document.documentElement;
let shown = '';

/** 지금 화면 색에 맞는 움직이는 그림을 받아 표지에 얹는다. 로그인 창이 보일 때만 받는다. */
function spin() {
  const theme = root.dataset.theme;
  if (login.hidden || theme === shown) return;
  shown = theme;
  root.classList.remove('turning');
  const picture = new Image();
  picture.onload = () => {
    if (theme !== root.dataset.theme) return;
    document.querySelectorAll('.brain').forEach(image => { image.src = picture.src; });
    root.classList.add('turning');
  };
  picture.src = `/static/brain-${theme}.avif`;
}

const watcher = new MutationObserver(spin);
watcher.observe(root, { attributeFilter: ['data-theme'] });
watcher.observe(login, { attributeFilter: ['hidden'] });
spin();
