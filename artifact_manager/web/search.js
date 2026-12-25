/* The search window: finds any artifact by its title, group and text (GET /api/search).
   The server adds this script to every page. Ctrl+Shift+F (Cmd+Shift+F on a Mac) opens it, and so does
   an "am-search-open" event on the document, which the app's own search buttons send. Nothing is added
   to the page until then, and it renders in a shadow root, so the page's styles and its own never meet. */
(function () {
  "use strict";
  var MAC = /Mac|iPhone|iPad/.test(navigator.platform);
  var TYPING_PAUSE = 120;   // ms without typing before searching
  var SLOW = 400;           // ms before saying that a search is under way

  var CSS = [
    ":host{all:initial;--bg:#fff;--text:#172b4d;--subtle:#44546f;--faint:#626f86;--border:#dcdfe4;--on-bg:#e9f2ff;",
    "--on:#0c66e4;--scrim:#091e427a;--shadow:0 8px 24px #1e1f2140,0 0 1px #1e1f214f;",
    "font:14px/1.5 'Atlassian Sans',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',sans-serif}",
    ":host(.dark){--bg:#1f1f21;--text:#cecfd2;--subtle:#a9abaf;--faint:#96999e;--border:#3d3f43;--on-bg:#1c2b42;",
    "--on:#669df1;--scrim:#10121499;--shadow:0 8px 24px #010404a0,0 0 1px #bdbdbd3b}",
    ":host([hidden]){display:none}",
    ".scrim{position:fixed;inset:0;z-index:2147483003;display:flex;align-items:flex-start;justify-content:center;",
    "padding:12vh 12px 12px;box-sizing:border-box;background:var(--scrim)}",
    ".box{display:flex;flex-direction:column;width:640px;max-width:100%;max-height:100%;box-sizing:border-box;",
    "border:1px solid var(--border);border-radius:8px;background:var(--bg);color:var(--text);box-shadow:var(--shadow);overflow:hidden}",
    ".top{display:flex;align-items:center;gap:12px;padding:0 16px;border-bottom:1px solid var(--border)}",
    "input{flex:1;min-width:0;height:48px;padding:0;border:0;outline:0;background:none;color:inherit;font:inherit;font-size:16px}",
    "input::placeholder{color:var(--faint);opacity:1}",
    ".count{flex:none;color:var(--faint);font-size:12px}",
    ".list{overflow-y:auto;overscroll-behavior:contain}",
    ".list:empty{display:none}",
    "a{display:block;padding:10px 16px;color:var(--text);text-decoration:none;cursor:pointer}",
    "a.on{background:var(--on-bg);box-shadow:inset 2px 0 0 var(--on)}",
    ".title,.where{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
    ".where{color:var(--faint);font-size:12px}",
    ".line{color:var(--subtle);font-size:13px;overflow-wrap:anywhere}",
    "b{font-weight:700;color:var(--text)}",
    ".note{padding:20px 16px;color:var(--faint)}",
    ".keys{padding:8px 16px;border-top:1px solid var(--border);color:var(--faint);font-size:12px}"
  ].join("");

  function el(tag, props, children) {
    var node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (k) {
      if (k === "text") node.textContent = props[k];
      else node.setAttribute(k, props[k]);
    });
    (children || []).forEach(function (c) { node.appendChild(c); });
    return node;
  }

  var host, input, count, list, note;   // built when the window first opens
  var links = [];                       // the results shown
  var active = -1;                      // which of them Enter opens
  var shown = null;                     // the search they answer
  var enter = null;                     // Enter was pressed before its results came: {newTab}
  var request = 0;                      // the latest search; answers to earlier ones are dropped
  var pause, slow;
  var before = null;                    // what had the focus before the window opened

  function build() {
    input = el("input", { type: "text", role: "combobox", maxlength: "200", placeholder: "Search all artifacts",
                          "aria-label": "Search all artifacts", "aria-expanded": "true", "aria-controls": "list",
                          "aria-autocomplete": "list", autocomplete: "off", spellcheck: "false" });
    count = el("span", { class: "count", role: "status" });
    list = el("div", { class: "list", id: "list", role: "listbox", "aria-label": "Artifacts" });
    note = el("div", { class: "note", hidden: "" });
    var newTab = MAC ? "⌘+Enter" : "Ctrl+Enter";
    var box = el("div", { class: "box", role: "dialog", "aria-modal": "true", "aria-label": "Search all artifacts" }, [
      el("div", { class: "top" }, [input, count]), list, note,
      el("div", { class: "keys", text: "↑ ↓ to move · Enter to open · " + newTab + " for a new tab · Esc to close" })
    ]);
    var scrim = el("div", { class: "scrim" }, [box]);
    host = el("am-search", { hidden: "" });
    var root = host.attachShadow({ mode: "open" });
    root.appendChild(el("style", { text: CSS }));
    root.appendChild(scrim);

    scrim.addEventListener("mousedown", function (e) {
      if (e.target === scrim) { e.preventDefault(); close(); }
      else if (e.target !== input && !e.target.closest("a")) e.preventDefault();  // keep typing in the box
    });
    input.addEventListener("input", function () {
      enter = null;
      clearTimeout(pause);
      pause = setTimeout(search, TYPING_PAUSE);
    });
    list.addEventListener("mousemove", function (e) {
      var link = e.target.closest("a");
      if (link) setActive(links.indexOf(link));
    });
    list.addEventListener("click", function (e) {
      // The link itself opens the page; a new tab leaves the window open.
      if (e.target.closest("a") && !(e.ctrlKey || e.metaKey || e.shiftKey)) close();
    });
    // The page has its own keys; typing here is not for them.
    ["keydown", "keyup", "keypress"].forEach(function (type) {
      root.addEventListener(type, function (e) { e.stopPropagation(); });
    });
    document.body.appendChild(host);
  }

  function isOpen() { return !!host && !host.hidden; }

  function open() {
    if (!host) build();
    if (!isOpen()) {
      before = document.activeElement;
      while (before && before.shadowRoot && before.shadowRoot.activeElement) before = before.shadowRoot.activeElement;
      var theme = document.documentElement.getAttribute("data-theme");
      host.classList.toggle("dark", theme ? theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches);
      host.hidden = false;
      search();
    }
    input.focus();
    input.select();
  }

  function close() {
    host.hidden = true;
    enter = null;
    request++;
    clearTimeout(pause);
    clearTimeout(slow);
    if (before && before.isConnected && before.focus) before.focus({ preventScroll: true });
    before = null;
  }

  function setActive(index) {
    if (links[active]) {
      links[active].classList.remove("on");
      links[active].setAttribute("aria-selected", "false");
    }
    active = index;
    var link = links[active];
    if (!link) { input.removeAttribute("aria-activedescendant"); return; }
    link.classList.add("on");
    link.setAttribute("aria-selected", "true");
    input.setAttribute("aria-activedescendant", link.id);
  }

  function move(step) {
    if (!links.length) return;
    setActive((active + step + links.length) % links.length);
    links[active].scrollIntoView({ block: "nearest" });
  }

  function openResult(newTab) {
    var link = links[active];
    if (!link) return;
    if (newTab) { window.open(link.href, "_blank", "noopener"); return; }
    close();
    location.href = link.href;
  }

  // The text with the matching parts in bold. Matches count characters as the server does, by code
  // point; a JavaScript string counts an emoji as two.
  function marked(cls, text, matches) {
    var node = el("div", { class: cls }), chars = Array.from(text), at = 0;
    matches.forEach(function (m) {
      node.appendChild(document.createTextNode(chars.slice(at, m[0]).join("")));
      node.appendChild(el("b", { text: chars.slice(m[0], m[1]).join("") }));
      at = m[1];
    });
    node.appendChild(document.createTextNode(chars.slice(at).join("")));
    return node;
  }

  function show(found) {
    list.textContent = "";
    active = -1;
    links = found.results.map(function (r, i) {
      var parts = [marked("title", r.title, r.title_matches),
                   el("div", { class: "where", text: r.group === r.template ? r.group : r.group + " · " + r.template })];
      if (r.snippet) parts.push(marked("line", r.snippet, r.matches));
      var link = el("a", { href: "/" + r.file + r.fragment, id: "r" + i, role: "option", tabindex: "-1",
                           "aria-selected": "false", title: r.title }, parts);
      list.appendChild(link);
      return link;
    });
    list.scrollTop = 0;
    if (!found.query) count.textContent = links.length ? "Recently changed" : "";
    else if (found.total > links.length) count.textContent = links.length + " of " + found.total + " artifacts";
    else count.textContent = found.total + (found.total === 1 ? " artifact" : " artifacts");
    note.hidden = links.length > 0;
    note.textContent = found.query ? "No artifacts match" : "No artifacts yet";
    setActive(links.length ? 0 : -1);
  }

  function search() {
    var query = input.value.trim(), mine = ++request;
    clearTimeout(pause);
    clearTimeout(slow);
    slow = setTimeout(function () { count.textContent = "Searching…"; }, SLOW);
    fetch("/api/search?q=" + encodeURIComponent(query), { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error("search failed: " + r.status);
      return r.json();
    }).then(function (found) {
      if (mine !== request) return;
      clearTimeout(slow);
      shown = query;
      show(found);
      if (enter) { var newTab = enter.newTab; enter = null; openResult(newTab); }
    }).catch(function () {
      if (mine !== request) return;
      clearTimeout(slow);
      show({ query: query, total: 0, results: [] });
      shown = null;
      enter = null;
      count.textContent = "";
      note.textContent = "Couldn't search. Is Artifact Manager running?";
    });
  }

  function isShortcut(e) {
    if (!(e.ctrlKey || e.metaKey) || !e.shiftKey || e.altKey) return false;
    // By the letter typed, or by the key's place on a keyboard that types no Latin letters.
    return /^[a-z]$/i.test(e.key) ? e.key.toLowerCase() === "f" : e.code === "KeyF";
  }

  // Before the page's own handlers, so Escape closes only this window.
  addEventListener("keydown", function (e) {
    if (isShortcut(e)) open();
    else if (!isOpen() || e.isComposing) return;
    else if (e.key === "Escape") close();
    else if (e.key === "ArrowDown") move(1);
    else if (e.key === "ArrowUp") move(-1);
    else if (e.key === "Tab") input.focus();
    else if (e.key === "Enter") {
      var newTab = e.ctrlKey || e.metaKey;
      // The results may still be those of the search before the last letters.
      if (shown === input.value.trim()) openResult(newTab);
      else if (!e.repeat) { search(); enter = { newTab: newTab }; }
    } else return;
    e.preventDefault();
    e.stopPropagation();
  }, true);
  document.addEventListener("am-search-open", open);
})();
