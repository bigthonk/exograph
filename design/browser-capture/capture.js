'use strict';

const byId = (id) => document.getElementById(id);
const sample = byId('sample');
const passage = byId('passage');
const preview = byId('preview');
const draft = byId('draft');
const url = byId('url');
const quote = byId('quote');
const comment = byId('comment');
const consent = byId('consent');
const statusLine = byId('status');
const address = byId('address');
const saved = byId('saved');

function closeDraft(message) {
  draft.reset();
  draft.hidden = true;
  byId('start').hidden = false;
  statusLine.textContent = message;
  window.getSelection().removeAllRanges();
}

function changePage() {
  closeDraft('');
  const blocked = sample.value !== 'public';
  address.textContent = blocked
    ? 'https://journal.example/private'
    : 'https://field.example/orchard';
  byId('warning').hidden = !blocked;
  for (const button of byId('start').querySelectorAll('button')) button.disabled = blocked;
}

sample.addEventListener('change', changePage);
changePage();

// Only read the selection on request. Both ends must be inside the article body.
preview.addEventListener('click', () => {
  const selection = window.getSelection();
  if (
    selection.rangeCount !== 1 ||
    !passage.contains(selection.getRangeAt(0).commonAncestorContainer) ||
    !selection.toString().trim()
  ) {
    statusLine.textContent = 'Select text in the article body first.';
    return;
  }
  openDraft(selection.toString().trim());
});

byId('select').addEventListener('click', () => {
  statusLine.textContent = '';
  preview.focus();
  window.getSelection().selectAllChildren(passage.firstElementChild);
});

byId('manual').addEventListener('click', () => openDraft(''));

function openDraft(text) {
  byId('start').hidden = true;
  draft.hidden = false;
  quote.readOnly = url.readOnly = Boolean(text);
  quote.value = text;
  url.value = text ? address.textContent : '';
  validate();
  (text ? comment : url).focus();
}

function problem() {
  if (sample.value !== 'public') return 'Saving is off on private pages.';
  if (url.value !== address.textContent || !quote.value.trim()) {
    return 'Copy the sample URL and a passage from the article.';
  }
  if (!quote.readOnly && !passage.innerText.includes(quote.value.trim())) {
    return 'Use an exact quote from the article body.';
  }
  // Replaying a source copy cannot replace the original comment.
  for (const item of saved.children) {
    if (
      item.querySelector('div').textContent === url.value &&
      item.querySelector('blockquote').textContent === quote.value.trim()
    ) {
      return 'Already saved this passage. The original is unchanged.';
    }
  }
  return '';
}

function validate() {
  const issue = problem();
  statusLine.textContent = issue;
  byId('source').textContent = issue
    ? 'No new copy'
    : `sources/browser/${saved.childElementCount + 1}.md`;
  byId('save').disabled = Boolean(issue) || !consent.checked;
}

draft.addEventListener('input', (event) => {
  if (event.target !== consent) consent.checked = false;
  validate();
});

byId('cancel').addEventListener('click', () => {
  closeDraft('Draft discarded.');
  preview.focus();
});

draft.addEventListener('submit', (event) => {
  event.preventDefault();
  if (draft.hidden || !consent.checked || problem()) return;

  const item = byId('receipt').content.firstElementChild.cloneNode(true);
  item.querySelector('summary').textContent = `person/alice · ${byId('source').textContent}`;
  item.querySelector('div').textContent = url.value;
  item.querySelector('blockquote').textContent = quote.value.trim();
  item.querySelector('p').textContent = comment.value.trim()
    ? `Alice · notes/orchard.md — ${comment.value.trim()}`
    : '';
  saved.prepend(item);
  byId('count').textContent = saved.childElementCount;
  closeDraft('Saved for this visit.');
  item.querySelector('summary').focus();
});
