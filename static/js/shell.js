// 열린 화면 탭(브라우저 탭마다 따로 기억)과 전체 메뉴 펼치기
(() => {
  const KEY = 'scm-tabs', bar = document.getElementById('tabbar');
  if (!bar) return;
  const list = document.getElementById('tabs-list');
  const cur = { key: bar.dataset.key, label: bar.dataset.label, url: location.pathname + location.search };
  let tabs = [];
  try { tabs = JSON.parse(sessionStorage.getItem(KEY) || '[]'); } catch (e) { tabs = []; }
  if (cur.key !== 'home') {
    const i = tabs.findIndex(t => t.key === cur.key);
    if (i >= 0) tabs[i] = cur; else tabs.push(cur);
    if (tabs.length > 8) tabs.shift();
  }
  const save = () => sessionStorage.setItem(KEY, JSON.stringify(tabs));
  save();
  for (const t of tabs) {
    const a = document.createElement('a');
    a.className = 'tab' + (t.key === cur.key ? ' active' : '');
    a.href = t.url; a.dataset.key = t.key; a.textContent = t.label;
    const x = document.createElement('button');
    x.type = 'button'; x.className = 'tab-x'; x.setAttribute('aria-label', t.label + ' 닫기'); x.textContent = '×';
    x.addEventListener('click', e => {
      e.preventDefault(); e.stopPropagation();
      const i = tabs.findIndex(v => v.key === t.key);
      tabs.splice(i, 1); save();
      if (t.key === cur.key) location.href = (tabs[i] || tabs[i - 1] || { url: list.firstElementChild.href }).url;
      else a.remove();
    });
    a.appendChild(x);
    list.appendChild(a);
  }
  document.getElementById('tab-closeall').addEventListener('click', () => {
    tabs = []; save(); location.href = list.firstElementChild.href;
  });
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
