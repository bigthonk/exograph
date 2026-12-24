for (const pre of document.querySelectorAll('#install pre')) {
  const button = document.createElement('button');
  button.textContent = 'Copy';
  button.onclick = () => navigator.clipboard.writeText(pre.textContent.trim());
  pre.after(button);
}
