// A local directory opens a file listing instead of serving its index page.
if (location.protocol === "file:") {
  for (const link of document.querySelectorAll('a[href="./"]')) {
    link.href += "index.html";
  }
}

// A link to the Markdown opens it, from this page or from elsewhere. Without this script
// the link leads to its heading, which opens it.
const markdown = document.getElementById("markdown");
function openMarkdown() {
  if (location.hash === "#markdown") markdown.open = true;
}
openMarkdown();
addEventListener("hashchange", openMarkdown);
// Followed again after closing the lines, the link changes no address.
for (const link of document.querySelectorAll('a[href="#markdown"]')) {
  link.addEventListener("click", openMarkdown);
}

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

// The example is self-contained. Without JS the three entries read in sequence.
const example = document.querySelector(".example");
const people = example.querySelectorAll(".orbit button");
function selectPerson(selected) {
  for (const person of people) {
    const active = person === selected;
    person.setAttribute("aria-pressed", String(active));
    document.getElementById(person.getAttribute("aria-controls")).hidden = !active;
  }
}
for (const person of people) {
  person.addEventListener("click", () => selectPerson(person));
}
selectPerson(people[0]);
example.classList.add("interactive");
