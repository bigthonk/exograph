const find = selector => document.querySelector(selector);
const next = find('#next');
const copy = find('#copy');
const link = find('input');
const statusText = find('[role=status]');
let clearStatus;

for (const [id, story] of scenarios) {
  const anchor = document.createElement('a');
  anchor.href = '#' + id;
  anchor.textContent = story.name;
  find('nav').append(anchor);
}

function selectStory() {
  const id = location.hash.slice(1) || 'launch-reversal';
  const story = scenarios.get(id);
  for (const anchor of find('nav').children) {
    anchor.setAttribute('aria-current', String(anchor.hash === '#' + id));
  }
  find('#notice').hidden = Boolean(story);
  find('#notice').textContent = 'Unknown sample. Choose a public story above.';
  find('article').hidden = !story;
  clearTimeout(clearStatus);
  statusText.textContent = '';
  link.hidden = true;
  link.value = '';
  if (!story) return;

  find('h2').textContent = story.question;
  let index = 0;
  function showStep() {
    const step = story.steps[index];
    find('#by').textContent = `${index + 1} / ${story.steps.length} · ${step.by}`;
    find('blockquote').textContent = step.evidence;
    find('#detail').textContent = step.detail;
    next.textContent = step.next ?? 'Replay';
  }
  showStep();
  next.onclick = event => {
    // A double click should not skip the evidence or jump back to the start.
    if (event.detail > 1) return;
    index = (index + 1) % story.steps.length;
    showStep();
  };

  // Build a fresh URL under the site's mount point. Never copy a file
  // path, a search string, credentials or the sender's place in the story.
  copy.hidden = !['http:', 'https:'].includes(location.protocol);
  if (!copy.hidden) {
    const url = new URL('./', location.href);
    url.username = url.password = '';
    url.hash = id;
    link.value = url.href;
  }
}

copy.onclick = async () => {
  const value = link.value;
  clearTimeout(clearStatus);
  statusText.textContent = '';
  try {
    await navigator.clipboard.writeText(value);
    if (value !== link.value) return;
    link.hidden = true;
    statusText.textContent = 'Copied';
    clearStatus = setTimeout(() => { statusText.textContent = ''; }, 3500);
  } catch {
    if (value !== link.value) return;
    link.hidden = false;
    link.focus();
    link.select();
    statusText.textContent = 'Select and copy the link below.';
  }
};

next.onkeydown = event => {
  if (event.key === 'Enter' && event.repeat) event.preventDefault();
};
window.addEventListener('hashchange', selectStory);
selectStory();
