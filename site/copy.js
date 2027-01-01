// A local directory opens a file listing instead of serving its index page.
if (location.protocol === "file:") {
  for (const link of document.querySelectorAll('a[href="./"]')) {
    link.href += "index.html";
  }
}

// Without this script the link leads to the summary, which opens the details.
for (const details of document.querySelectorAll("details[id]")) {
  const hash = "#" + details.id;
  const openLinked = event => {
    if (location.hash !== hash || details.open) return;
    details.open = true;
    // Back can restore the scroll position of the link we left by. Align the
    // newly opened comparison once, using the page's motion preference.
    if (event?.type === "hashchange" && hash === "#benchmarks") details.scrollIntoView();
  };
  openLinked();
  addEventListener("hashchange", openLinked);
  // Following the same link after closing the details fires no hashchange.
  for (const link of document.querySelectorAll(`a[href="${hash}"]`)) {
    link.addEventListener("click", event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      openLinked();
    });
  }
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
      if (pre.hasAttribute("data-install")) document.dispatchEvent(new Event("install-copied"));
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

// Leave all links visible when scripting is off.
const mainNav = document.querySelector("header .top nav");
if (mainNav) {
  const menu = document.createElement("button");
  menu.id = "menu-toggle";
  menu.type = "button";
  menu.className = "menu";
  mainNav.id = "main-nav";
  menu.setAttribute("aria-controls", mainNav.id);
  function expand(open) {
    menu.setAttribute("aria-expanded", String(open));
    menu.textContent = open ? "Close" : "Menu";
  }
  expand(false);
  mainNav.before(menu);
  menu.addEventListener("click", () => expand(menu.getAttribute("aria-expanded") !== "true"));
  mainNav.addEventListener("click", () => expand(false));
  mainNav.parentElement.addEventListener("keydown", event => {
    if (event.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
      expand(false);
      menu.focus();
    }
  });
}
