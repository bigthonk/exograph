const find = (id) => document.getElementById(id);
let corrected = false;
let fresh = false;

function render() {
  const session = fresh ? 'Fresh session. ' : 'Original session. ';
  const day = corrected ? 'Friday, moved by Alice. ' : 'Thursday. ';
  find('answer').textContent = session + day + 'The reason is unconfirmed.';
  find('next').textContent = corrected ? 'Switch reader' : 'Move launch to Friday';
  find('next').hidden = corrected && fresh;
  find('install').hidden = !(corrected && fresh);
}
find('next').onclick = () => {
  if (corrected) fresh = true;
  else corrected = true;
  render();
};
find('before').onclick = () => {
  corrected = false;
  render();
};
find('reset').onclick = () => {
  corrected = fresh = false;
  render();
};
render();
