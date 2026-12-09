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
