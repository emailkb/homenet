/* Parser-insert the fixed same-origin native script before the next Pi-hole script runs.
   This string is constant: no URL parameters, HTML data, or user input are interpolated. */
document.write('<script src="/suite/native-utils.js"><\/script>');
;/* Portal only. */
(() => {
  const themeLinks = [...document.querySelectorAll('link[rel="stylesheet"]')];
  const standard = themeLinks.some(l => l.href.includes('/style/themes/default-'));
  const css = document.createElement('link'); css.rel = 'stylesheet'; css.href = '/static/suite-nav.css'; document.head.append(css);
  if (standard && !matchMedia('(forced-colors: active)').matches) {
    document.documentElement.classList.add('pi-suite');
    const skin = document.createElement('link'); skin.rel = 'stylesheet'; skin.href = '/suite/pihole.css'; document.head.append(skin);
  }
  const script = document.createElement('script'); script.src = '/static/suite-nav.js'; document.head.append(script);
})();
