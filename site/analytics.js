// Only the Pages export loads this file. Keep previews and automated checks offline.
(() => {
  if (location.origin !== 'https://exograph.ai' || navigator.webdriver ||
      navigator.globalPrivacyControl || navigator.doNotTrack === '1') return;

  // Report the canonical page, never Atlas state, search text or arbitrary URL parameters.
  const page = new URL(document.querySelector('link[rel="canonical"]').href);
  const campaign = new URLSearchParams(location.search);
  const allowed = {
    utm_source: ['linkedin', 'instagram'],
    utm_medium: ['social'],
    utm_campaign: ['launch'],
  };
  for (const [key, values] of Object.entries(allowed)) {
    const value = campaign.get(key);
    if (values.includes(value)) page.searchParams.set(key, value);
  }
  const referrer = document.referrer ? new URL(document.referrer).origin : '';
  const tracker = document.createElement('script');
  tracker.src = 'https://cloud.umami.is/script.js';
  tracker.referrerPolicy = 'no-referrer';
  tracker.dataset.websiteId = 'cca9b248-16c6-4e4e-8077-c6946a785e1c';
  tracker.dataset.autoTrack = 'false';
  const events = new Set();
  const send = name => window.umami.track(props => ({ ...props, url: page.href, referrer, name }));
  function once(name) {
    if (events.has(name)) return;
    events.add(name);
    if (window.umami) send(name);
  }
  tracker.onload = () => {
    if (!window.umami) return;
    send();
    events.forEach(send);
  };

  const film = document.querySelector('#player video');
  film?.addEventListener('playing', () => once('Film started'));
  film?.addEventListener('ended', () => once('Film finished'));
  document.addEventListener('install-copied', () => once('Install command copied'));
  document.addEventListener('click', event => {
    const link = event.target.closest('a');
    if (link?.hostname === 'github.com') once('GitHub click');
    if (link?.hash === '#install') once('Install click');
    if (event.target.closest('#atlas button, #atlas canvas')) once('Atlas interaction');
  });
  document.querySelector('#atlas #slider')?.addEventListener('input', () => once('Atlas interaction'));
  document.head.append(tracker);
})();
