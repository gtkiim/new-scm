// 비밀번호 칸 오른쪽에 눈 모양 버튼: 누르면 입력한 비밀번호가 보이고, 다시 누르면 가려짐
(() => {
  const eye = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/></svg>';
  const eyeOff = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 19c-7 0-11-7-11-7a18.45 18.45 0 0 1 5.06-5.94"/><path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 7 11 7a18.5 18.5 0 0 1-2.16 3.19"/><path d="M14.12 14.12a3 3 0 1 1-4.24-4.24"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
  const setup = () => {
    document.querySelectorAll('input[type=password]:not([data-pw])').forEach(input => {
      input.dataset.pw = '1';
      const wrap = document.createElement('div');
      wrap.className = 'pw-wrap';
      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pw-toggle';
      btn.setAttribute('aria-label', '비밀번호 보기');
      btn.setAttribute('aria-pressed', 'false');
      btn.innerHTML = eye;
      btn.addEventListener('click', () => {
        const show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        btn.innerHTML = show ? eyeOff : eye;
        btn.setAttribute('aria-label', show ? '비밀번호 가리기' : '비밀번호 보기');
        btn.setAttribute('aria-pressed', String(show));
        input.focus();
      });
      // 로그인 버튼을 누를 때는 다시 가림 (브라우저가 비밀번호로 저장하도록)
      input.form && input.form.addEventListener('submit', () => { input.type = 'password'; });
      wrap.appendChild(btn);
    });
  };
  document.readyState === 'loading' ? document.addEventListener('DOMContentLoaded', setup) : setup();
})();
