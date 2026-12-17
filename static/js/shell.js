// 전체 메뉴 펼치기
(() => {
  const btn = document.getElementById('rail-menu'), drawer = document.getElementById('drawer');
  btn && btn.addEventListener('click', () => {
    drawer.hidden = !drawer.hidden; btn.setAttribute('aria-expanded', String(!drawer.hidden));
  });
})();

// 창이 좁아 위쪽 메뉴와 오른쪽 링크가 겹치면 단계별로 줄임 (메뉴는 숨기지 않음):
// 1) 이름 숨김  2) 모바일 화면·비밀번호 변경 숨김(전체 메뉴에 있음), 메뉴 글자 줄임
// 3) 연동 시각 글자 숨김(초록 점만), 더 촘촘히  4) 메뉴를 둘째 줄로 내림(태블릿 세로 등)
(() => {
  const bar = document.querySelector('.topbar'), menu = bar && bar.querySelector('.tb-menu');
  if (!menu) return;
  const LEVELS = ['tb-c1', 'tb-c2', 'tb-c3', 'tb-c4'];
  const tight = () => menu.scrollWidth > menu.clientWidth + 1 || bar.scrollWidth > bar.clientWidth + 1;
  const fit = () => {
    bar.classList.remove(...LEVELS);
    for (const c of LEVELS) {
      if (!tight()) break;
      bar.classList.remove(...LEVELS); bar.classList.add(c);
    }
    // 왼쪽 아이콘 줄·전체 메뉴가 위쪽 막대 높이(두 줄일 때 더 큼)에 맞춰 붙도록
    document.documentElement.style.setProperty('--tb-h', bar.offsetHeight + 'px');
  };
  let raf = 0;
  window.addEventListener('resize', () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(fit); });
  fit();
  document.fonts && document.fonts.ready.then(fit);

  // 터치 화면(태블릿)은 마우스를 올릴 수 없으니, 위쪽 메뉴를 한 번 누르면 하위 메뉴를 펼치고 두 번째에 이동
  if (window.matchMedia('(hover: none)').matches) {
    const close = except => bar.querySelectorAll('.tb-group.open').forEach(g => g !== except && g.classList.remove('open'));
    bar.querySelectorAll('.tb-group > .tb-top').forEach(top => top.addEventListener('click', e => {
      const g = top.parentElement;
      if (g.classList.contains('open')) return;
      e.preventDefault(); close(g); g.classList.add('open');
    }));
    document.addEventListener('click', e => { if (!e.target.closest('.tb-group')) close(null); });
  }
})();
