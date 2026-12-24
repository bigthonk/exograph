const stories = {
  'launch-reversal': ['Thursday', 'Perhaps the review', 'Friday'],
  'disputed-inference': ['February', 'June'],
  'stale-decision': ['Every 30 seconds', 'Twice as long each time'],
};
const find = (selector) => document.querySelector(selector);

function select() {
  const id = location.hash.slice(1) || 'launch-reversal';
  const steps = stories[id];
  for (const link of document.querySelectorAll('nav a')) {
    link.setAttribute('aria-current', String(link.hash === '#' + id));
  }
  find('article').hidden = !steps;
  if (!steps) return;
  let index = 0;
  const show = () => {
    find('h2').textContent = 'Story ' + id;
    find('#stage').textContent = steps[index];
    find('#next').textContent = index + 1 < steps.length ? 'Next' : 'Replay';
  };
  find('#next').onclick = () => {
    index = (index + 1) % steps.length;
    show();
  };
  show();
}
addEventListener('hashchange', select);
select();
