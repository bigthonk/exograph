// Adds a Copy button to each command. Without this script the commands are still there to
// select. It reads the page and writes the clipboard; it makes no request.
for (const pre of document.querySelectorAll("#install pre")) {
  if (!navigator.clipboard) break;
  const command = pre.textContent.trim();
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "Copy";
  button.setAttribute("aria-label", `Copy: ${command}`);
  const said = document.createElement("span");
  said.setAttribute("role", "status");
  let clear;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(command);
      said.textContent = "Copied";
    } catch {
      said.textContent = "Select the text to copy it";
    }
    clearTimeout(clear);
    clear = setTimeout(() => (said.textContent = ""), 4000);
  });
  const row = document.createElement("p");
  row.className = "copy";
  row.append(button, said);
  pre.after(row);
}
