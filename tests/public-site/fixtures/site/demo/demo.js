const find = (id) => document.getElementById(id);
let corrected = false;
let fresh = false;

function render() {
  const day = corrected ? 'Friday, moved from Thursday by Alice.' : 'Thursday.';
  find('session').textContent = fresh ? 'Fresh session.' : 'Original session.';
  find('day').textContent = `${day} The reason is unconfirmed.`;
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
