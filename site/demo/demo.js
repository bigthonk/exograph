const byId = id => document.getElementById(id);
const element = (tag, text) => {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
};

let view = 'start';
let fresh = false;

function nameOf(actor) {
  const name = actor.split(':')[1];
  return name[0].toUpperCase() + name.slice(1);
}

const eventById = id => replay.events.find(event => event.id === id);
const dayOf = event => event.text.replace(/^The launch is |\.$/g, '');

function evidenceFor(fact) {
  const entry = document.createElement('div');
  const link = fact.supersedes ? ' · supersedes ' + fact.supersedes : '';
  entry.append(element('code', [fact.id, fact.actor, fact.provenance].join(' · ') + link),
    element('p', fact.text));
  if (fact.unsourced) {
    entry.append(element('span', 'No citation · ' + fact.unsourced));
  } else if (fact.sources.some(source => source.title === replay.source.title)) {
    entry.append(element('strong', replay.source.title), element('code', replay.source.note),
      element('p', replay.source.text.replace(/^# .*\n+/, '').trim()));
  }
  return entry;
}

function render() {
  const current = view === 'after';
  const corrected = eventById(replay.expected.handoff.current);
  const previous = eventById(corrected.supersedes);
  const snapshot = current ? replay.expected.handoff : replay.expected.without_correction;
  const decision = eventById(snapshot.current);
  const guess = replay.events.find(event => snapshot.unconfirmed.includes(event.id));
  const author = nameOf(decision.actor);
  const complete = current && fresh;
  byId('original').setAttribute('aria-pressed', !fresh);
  byId('fresh').setAttribute('aria-pressed', fresh);
  byId('time').hidden = view === 'start';
  byId('before').setAttribute('aria-pressed', !current);
  byId('after').setAttribute('aria-pressed', current);
  byId('context').textContent = fresh ? 'Fresh session · No transcript' : 'Original session';
  byId('day').textContent = dayOf(decision);
  byId('credit').textContent = current
    ? `${author} moved it from ${dayOf(previous)}.`
    : `${author} set the launch date.`;
  byId('reason').textContent = nameOf(guess.actor) + '’s guess · Unconfirmed';
  byId('guess').textContent = guess.text;
  byId('next').textContent = current ? 'Switch reader'
    : (view === 'before' ? 'Return to ' : 'Move launch to ') + dayOf(corrected);
  byId('next').hidden = complete;
  byId('complete').hidden = !complete;
  byId('install').hidden = !complete;

  byId('events').replaceChildren();
  byId('evidence').replaceChildren(element('p', replay.vault + ' · ' + replay.note));
  for (const fact of replay.events) {
    const history = snapshot.history.includes(fact.id);
    if (!history && fact !== decision && fact !== guess) continue;
    const event = document.createElement('li');
    event.className = fact.provenance;
    const label = history ? 'History' : fact === decision ? 'Current' : fact.provenance;
    event.append(element('strong', nameOf(fact.actor)), element('small', label),
      element('p', fact.text));
    byId('events').append(event);
    byId('evidence').append(evidenceFor(fact));
  }
}

byId('next').onkeydown = event => {
  if (event.key === 'Enter' && event.repeat) event.preventDefault();
};
byId('next').onclick = event => {
  // The same button advances two steps. A double click should take only one.
  if (event.detail > 1) return;
  if (view === 'after') fresh = true;
  else view = 'after';
  render();
  if (byId('next').hidden) byId('day').focus();
};
byId('original').onclick = () => { fresh = false; render(); };
byId('fresh').onclick = () => { fresh = true; render(); };
byId('before').onclick = () => { view = 'before'; render(); };
byId('after').onclick = () => { view = 'after'; render(); };
byId('reset').onclick = () => {
  view = 'start';
  fresh = false;
  byId('inspect').open = false;
  render();
};

if (typeof replay !== 'undefined') {
  byId('label').textContent = ' · ' + replay.client_label;
  byId('original').textContent = nameOf(replay.writer);
  byId('fresh').textContent = nameOf(replay.reader);
  render();
  byId('fallback').hidden = true;
  byId('story').hidden = false;
  byId('reset').hidden = false;
}
