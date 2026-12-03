/* Portal navigation: no API calls, no auth handling, no service mutations. */
(() => {
  function mount() {
    if (document.querySelector('[data-suite-nav]')) return;
    const path = location.pathname;
    const dns = /^\/admin(?:\/|$)/.test(path);
    if (!dns && !/^\/homenet\/?$/.test(path)) return; // standalone Homenet has no sibling web apps
    const parent = dns ? (document.querySelector('.content-wrapper .content') || document.querySelector('#login-box') || document.body) : document.querySelector('.page');
    if (!parent) return;
    const nav = document.createElement('nav'); nav.setAttribute('data-suite-nav', ''); nav.setAttribute('aria-label','Pi tools');
    const current = dns ? 'Pi-hole' : 'Homenet';
    for (const [name,url] of [['Pi home','/'],['Homenet','/homenet/'],['Pi-hole','/admin/']]) {
      const a = document.createElement('a'); a.href = url; a.textContent = name;
      if (name === current) a.setAttribute('aria-current','location'); nav.append(a);
    }
    parent.prepend(nav);
    if (!dns) return;
    const page = document.querySelector('.content-wrapper .content');
    if (page && !page.querySelector('.page-header') && (path === '/admin/' || path === '/admin/queries')) {
      const h = document.createElement('h1'); h.className = 'suite-page-title'; h.textContent = path.endsWith('queries') ? 'Query log' : 'DNS overview'; nav.after(h);
    }
    const login = document.querySelector('#login-box .login-logo');
    if (login) {
      const note = document.createElement('p'); note.className = 'suite-login-note'; note.textContent = 'Use your Pi-hole password to manage DNS.'; login.after(note);
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded',mount,{once:true}); else mount();
})();
