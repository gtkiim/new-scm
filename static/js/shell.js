// 전체 메뉴 펼치기
(() => {
  const btn = document.getElementById('rail-menu'), drawer = document.getElementById('drawer');
  btn && btn.addEventListener('click', () => {
    drawer.hidden = !drawer.hidden; btn.setAttribute('aria-expanded', String(!drawer.hidden));
  });
})();

// 창이 좁아 위쪽 메뉴와 오른쪽 링크가 겹치면 단계별로 줄임:
// 1) 이름 숨김  2) 모바일 화면·비밀번호 변경 숨김(전체 메뉴에 있음), 메뉴 글자 줄임  3) 위쪽 메뉴 숨김(왼쪽 ≡ 전체 메뉴 사용)
(() => {
  const bar = document.querySelector('.topbar'), menu = bar && bar.querySelector('.tb-menu');
  if (!menu) return;
  const LEVELS = ['tb-c1', 'tb-c2', 'tb-c3'];
  const tight = () => menu.scrollWidth > menu.clientWidth + 1 || bar.scrollWidth > bar.clientWidth + 1;
  const fit = () => {
    bar.classList.remove(...LEVELS);
    for (const c of LEVELS) {
      if (!tight()) return;
      bar.classList.remove(...LEVELS); bar.classList.add(c);
    }
  };
  let raf = 0;
  window.addEventListener('resize', () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(fit); });
  fit();
  document.fonts && document.fonts.ready.then(fit);
})();
