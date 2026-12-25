'use strict';

// Keep the static account and links if the sample script is missing or incompatible.
const sample = typeof kestrel === 'undefined' ? null : kestrel;
const { nodes, edges, events } = sample ?? {};
const byId = id => document.getElementById(id);
const world = byId('world');
const viewport = byId('viewport');
const steps = [...byId('steps').children];
const play = byId('play');
const hint = byId('hint');
const instruction = hint.textContent;
const motion = matchMedia('(prefers-reduced-motion: reduce)');
// Stable positions keep earlier links in place as each cluster grows.
const overview = {
  'person-alice': [14, 8], 'line-launch-thursday': [46, 7],
  'source-planning-meeting': [68, 9], 'agent-scout': [88, 16],
  'agent-relay': [11, 24], 'line-launch-friday': [34, 24],
  'note-launch-plan': [58, 23], 'line-pilot-packs': [79, 30],
  'line-store-text': [10, 38], 'source-rollout-call': [28, 38],
  'note-launch-week': [47, 39], 'note-release-checklist': [65, 41],
  'code-build-pack': [88, 44], 'note-first-screen': [18, 52],
  'note-trail-reports': [44, 54], 'note-offline-maps': [68, 54],
  'line-pack-before-walk': [89, 58], 'line-one-question': [10, 66],
  'note-path-list': [27, 67], 'line-newest-report': [47, 69],
  'person-theo': [67, 69], 'line-pack-size': [87, 72],
  'person-nadia': [10, 80], 'line-name-every-path': [26, 81],
  'source-pilot-feedback': [44, 82], 'code-latest-report': [62, 82],
  'source-field-test': [82, 87], 'source-screen-reader-test': [13, 93],
  'code-path-list': [32, 93],
};
const landmarks = {
  'person-alice': 'Alice', 'line-launch-thursday': 'Thursday',
  'line-launch-friday': 'Friday', 'agent-scout': 'Scout', 'agent-relay': 'Relay',
  'note-launch-week': 'Week', 'note-trail-reports': 'Reports',
  'note-offline-maps': 'Maps', 'note-path-list': 'List',
};
const plan = {
  ...overview, 'person-alice': [20, 68], 'source-planning-meeting': [23, 15],
  'line-launch-thursday': [43, 42], 'note-launch-plan': [79, 53],
};
const points = {};
const labels = {};
const paths = [];
let step;
let selected = null;
let origin;
let timer;
let frame;
let positions = overview;
let zoom = 1;

function prepare({ id, label, kind, provenance }) {
  const point = document.createElement('button');
  point.className = 'node';
  point.dataset.kind = provenance ?? kind;
  point.title = label;
  point.setAttribute('aria-label', label);
  const text = document.createElement('span');
  text.textContent = label;
  point.append(text);
  point.onclick = () => focusPoint(id);
  point.onfocus = () => { hint.textContent = label; };
  point.onblur = () => { hint.textContent = instruction; };
  world.append(point);
  labels[id] = label;
  points[id] = point;
}

function connect(edge) {
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.dataset.kind = edge.kind;
  world.querySelector('svg').append(path);
  paths.push(path);
}

// Like the portable Atlas SelectionGraph, move from the current positions to a
// central point with its direct neighbours on either side. Keep the same DOM
// buttons for touch, focus and keyboard access throughout the flight.
function layout(neighbours) {
  const stage = step === 0 ? plan : overview;
  if (!selected) return stage;
  const target = { ...stage, [selected]: [50, 45] };
  const slots = [[24, 9], [76, 9], [18, 72], [82, 72], [50, 72]];
  neighbours.forEach((id, i) => { target[id] = slots[i]; });
  return target;
}

function draw(at) {
  positions = at;
  for (const { id } of nodes) {
    points[id].style.left = at[id][0] + '%';
    points[id].style.top = at[id][1] + '%';
  }
  edges.forEach(({ source, target }, i) => {
    const [x, y] = at[source];
    const [u, v] = at[target];
    const cx = (x + u) / 2 + (v - y) * .14;
    const cy = (y + v) / 2 - (u - x) * .14;
    paths[i].setAttribute('d', `M${x} ${y} Q${cx} ${cy} ${u} ${v}`);
  });
}

function travel(target) {
  cancelAnimationFrame(frame);
  if (motion.matches || target === positions) return draw(target);
  const start = performance.now();
  const from = positions;
  function tick(now) {
    const t = Math.max(0, (now - start) / 440);
    if (t >= 1 || motion.matches) return draw(target);
    const progress = t * t * (3 - 2 * t);
    const at = {};
    for (const { id } of nodes) {
      at[id] = from[id].map((value, i) => value + progress * (target[id][i] - value));
    }
    draw(at);
    frame = requestAnimationFrame(tick);
  }
  frame = requestAnimationFrame(tick);
}

function describe(relations) {
  const event = events[step];
  const node = nodes.find(n => n.id === selected);
  const lead = nodes.find(n => n.id === event.nodeIds[0]);
  const record = node ?? nodes.find(n => n.id === event.nodeIds[event.kind === 'corrected' ? 0 : 1]);
  const writer = edges.find(e => e.target === record.id && e.kind === 'wrote');
  const { ref, text, provenance, date } = record;
  const cite = ref?.repo ? `${ref.repo} · ${ref.path} · ${ref.commit}`
    : ref && `${ref.vault}/${ref.note}${ref.line ? '#' + ref.line : ''}`;
  const credit = [writer && labels[writer.source], provenance, date, cite].filter(Boolean);
  const cluster = (node ?? lead).cluster;
  byId('kind').textContent = node ? `${sample.clusters.find(c => c.id === cluster).label} · ${node.kind}`
    : `${step + 1} / ${events.length} · ${event.kind} · ${event.date}`;
  byId('title').textContent = (node ?? lead).label;
  byId('story').textContent = !node && step === events.length - 1 ? sample.summary : '';
  byId('story').hidden = !byId('story').textContent;
  // During replay use only events so far. Finished summaries can reveal later work.
  const context = node && step < events.length - 1
    ? events.slice(0, step + 1).findLast(e => e.nodeIds.includes(selected))
    : node ?? event;
  const replaced = relations.find(e => e.kind === 'replaces' && e.target === selected);
  const summary = node?.kind === 'line'
    ? (replaced ? `Replaced by “${labels[replaced.source]}”.` : '')
    : context.summary;
  byId('summary').textContent = summary;
  byId('summary').hidden = !summary;
  byId('excerpt').textContent = text ?? '';
  byId('excerpt').classList.toggle('code', record.kind === 'code');
  byId('excerpt').hidden = !text;
  byId('source').textContent = credit.join(' · ');
  byId('detail').querySelector('blockquote').hidden = !credit.length;
  byId('relations').replaceChildren(...relations.map(({ source, target, kind, label }) => {
    const li = document.createElement('li');
    li.textContent = `${labels[source]} ${label ?? kind.replaceAll('_', ' ')} ${labels[target]}`;
    return li;
  }));
}

function render() {
  const visible = new Set(events.slice(0, step + 1).flatMap(e => e.nodeIds));
  const relations = [];
  let count = 0;
  edges.forEach((edge, i) => {
    const { source, target } = edge;
    const shown = visible.has(source) && visible.has(target);
    const related = source === selected || target === selected;
    paths[i].style.display = shown ? '' : 'none';
    paths[i].classList.toggle('faint', !!selected && !related);
    if (shown) count++;
    if (shown && related) relations.push(edge);
  });
  const neighbours = relations.map(e => e.source === selected ? e.target : e.source);
  for (const { id } of nodes) {
    const point = points[id];
    point.classList.toggle('new', point.hidden && visible.has(id));
    point.hidden = !visible.has(id);
    point.inert = !!selected && id !== selected && !neighbours.includes(id);
    point.setAttribute('aria-hidden', String(point.inert));
    point.setAttribute('aria-pressed', String(id === selected));
    const current = !selected && id === events[step].nodeIds[0];
    point.classList.toggle('current', current);
    const short = landmarks[id] ?? (current ? steps[step].textContent : '');
    point.firstChild.textContent = selected || !step ? labels[id] : short;
  }
  points['line-launch-thursday'].classList.toggle('old', visible.has('line-launch-friday'));
  world.classList.toggle('compact', !selected && step !== 0);
  byId('counts').textContent = `${visible.size} nodes · ${count} links`;
  byId('counts').hidden = !!selected;
  byId('back').hidden = !selected;
  steps.forEach((button, i) => button.setAttribute('aria-current', i === step ? 'step' : 'false'));
  describe(relations);
  travel(layout(neighbours));
}

// Same 1.25 zoom step as ui/src/atlas/camera.ts. Native scrolling pans the
// enlarged map. Preserve the viewport centre on each step.
function scale(value) {
  if (value < 1 || value > 1.25 ** 4) return;
  const ratio = value / zoom;
  const left = (viewport.scrollLeft + viewport.clientWidth / 2) * ratio - viewport.clientWidth / 2;
  const top = (viewport.scrollTop + viewport.clientHeight / 2) * ratio - viewport.clientHeight / 2;
  zoom = value;
  world.style.width = world.style.height = zoom * 100 + '%';
  viewport.scrollTo(left, top);
  byId('fit').textContent = Math.round(zoom * 100) + '%';
  byId('fit').setAttribute('aria-label', byId('fit').textContent + ' · Fit atlas');
  byId('out').setAttribute('aria-disabled', String(zoom === 1));
  byId('in').setAttribute('aria-disabled', String(zoom === 1.25 ** 4));
}

function focusPoint(id) {
  if (selected === id) return back();
  pause();
  if (!selected) origin = { id, zoom, left: viewport.scrollLeft, top: viewport.scrollTop };
  selected = id;
  scale(1);
  render();
  points[id].focus({ preventScroll: true });
}

function restoreView() {
  selected = null;
  render();
  scale(origin.zoom);
  viewport.scrollTo(origin.left, origin.top);
}

function back() {
  restoreView();
  points[origin.id].focus({ preventScroll: true });
}

function pause() {
  clearTimeout(timer);
  timer = null;
  play.classList.remove('playing');
  play.textContent = step === events.length - 1 ? 'Replay' : 'Resume';
}

function seek(index) {
  step = index;
  selected = null;
  pause();
  scale(1);
  render();
}

function advance() {
  if (step === events.length - 1) return pause();
  play.textContent = 'Pause';
  play.classList.add('playing');
  timer = setTimeout(() => {
    step++;
    render();
    advance();
  }, 5000);
}

play.onclick = () => {
  if (timer) return pause();
  if (step === events.length - 1) seek(0);
  else if (selected) restoreView();
  advance();
};
steps.forEach((button, i) => { button.onclick = () => seek(i); });
byId('back').onclick = back;
byId('reset').onclick = () => seek(events.length - 1);
byId('in').onclick = () => scale(zoom * 1.25);
byId('out').onclick = () => scale(zoom / 1.25);
byId('fit').onclick = () => scale(1);
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && selected) back();
});

if (sample?.version === 1 && sample.fictional === true &&
    nodes?.length === Object.keys(overview).length && nodes.every(n => overview[n.id]) &&
    events?.length === steps.length && edges?.length) {
  nodes.forEach(prepare);
  edges.forEach(connect);
  seek(events.length - 1);
  byId('fallback').hidden = true;
  byId('atlas').hidden = false;
}
