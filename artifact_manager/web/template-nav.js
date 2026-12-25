/* Overlay page list for templates without their own page sidebar.
   The server adds <script src="/template-nav.js" data-template="…" data-page="…">. A button in the
   top-left corner opens a left sidebar listing the template's pages, with a row that opens the search
   window (search.js). It renders in a shadow root, so the page's styles and this list's never meet.
   Optional attributes:
   - data-mount: a selector for an element to hold the button inline, instead of the top-left corner.
   - data-diff-targets (the GitHub diff page): list what that page can review instead of the pages:
     each worktree's uncommitted changes and each branch against the base branch, from
     /api/local-diff/targets. */
(function () {
  "use strict";
  var script = document.currentScript;
  var TEMPLATE = script.getAttribute("data-template");
  var PAGE = script.getAttribute("data-page");
  var DIFF_TARGETS = script.hasAttribute("data-diff-targets");
  var MOUNT = script.getAttribute("data-mount");

  var DOC_ICON = "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath d='M4 1.5h5.2L13 5.3V13a1.5 1.5 0 0 1-1.5 1.5h-7A1.5 1.5 0 0 1 3 13V3a1.5 1.5 0 0 1 1-1.5Zm5 .9V5a.8.8 0 0 0 .8.8h2.6M5.5 8.5h5M5.5 11h3.5' fill='none' stroke='%23000' stroke-width='1.3' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E\")";
  // Octicons file-directory and git-branch, as masks.
  var ICON_WORKTREE = maskIcon("M1.75 1A1.75 1.75 0 0 0 0 2.75v10.5C0 14.216.784 15 1.75 15h12.5A1.75 1.75 0 0 0 16 13.25v-8.5A1.75 1.75 0 0 0 14.25 3H7.5a.25.25 0 0 1-.2-.1l-.9-1.2C6.07 1.26 5.55 1 5 1H1.75Z");
  var ICON_BRANCH = maskIcon("M9.5 3.25a2.25 2.25 0 1 1 3 2.122V6A2.5 2.5 0 0 1 10 8.5H6a1 1 0 0 0-1 1v1.128a2.251 2.251 0 1 1-1.5 0V5.372a2.25 2.25 0 1 1 1.5 0v1.836A2.493 2.493 0 0 1 6 7h4a1 1 0 0 0 1-1v-.628A2.25 2.25 0 0 1 9.5 3.25Zm-6 0a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Zm8.25-.75a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5ZM4.25 12a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Z");
  var ICON_LIST = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 3.5h11M2.5 8h11M2.5 12.5h11" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>';
  var ICON_CLOSE = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>';

  var ICON_SEARCH = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10.7 10.7 14 14M12 7A5 5 0 1 1 2 7a5 5 0 0 1 10 0Z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>';

  function maskIcon(path) {
    return "url(\"data:image/svg+xml," + encodeURIComponent("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><path d='" + path + "'/></svg>") + "\")";
  }

  // Mask for the glass: fully present for `hold` px, then fading to nothing at `end` px along a
  // smootherstep curve sampled at many stops, so the fade has no bands or kinks.
  function fadeMask(hold, end) {
    var steps = 32;
    var stops = ["#000 0"];
    for (var i = 0; i <= steps; i++) {
      var t = i / steps;
      var eased = t * t * t * (t * (t * 6 - 15) + 10);
      var alpha = (1 - eased).toFixed(3);
      var offset = Math.round(hold + (end - hold) * t);
      stops.push("rgba(0,0,0," + alpha + ") " + offset + "px");
    }
    return "linear-gradient(to right," + stops.join(",") + ")";
  }
  var GLASS_MASK = fadeMask(220, 400);
  var CSS = [
    ":host{all:initial;--bg:#fff;--side:#f7f8f9;--text:#172b4d;--subtle:#44546f;--faint:#626f86;--border:#dcdfe4;",
    "--hover:#091e420f;--on-bg:#e9f2ff;--on:#0c66e4;--shadow:0 8px 24px #1e1f2126,0 0 1px #1e1f214f;",
    "font:14px/1.45 'Atlassian Sans',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',sans-serif}",
    ":host(.dark){--bg:#1f1f21;--side:#18191a;--text:#cecfd2;--subtle:#a9abaf;--faint:#96999e;--border:#3d3f43;",
    "--hover:#ceced912;--on-bg:#1c2b42;--on:#669df1;--shadow:0 8px 24px #01040480,0 0 1px #bdbdbd3b}",
    ".open-btn{position:fixed;top:8px;left:12px;z-index:2147483000;display:flex;align-items:center;justify-content:center;",
    "width:30px;height:30px;padding:0;border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--subtle);",
    "box-shadow:0 1px 2px #091e4214;cursor:pointer}",
    ".open-btn:hover{background:var(--side);color:var(--text)}",
    ":host(.inline){display:inline-flex;vertical-align:middle}",
    ":host(.inline) .open-btn{position:static;width:32px;height:32px;box-shadow:none}",
    ".open-btn:focus-visible,a:focus-visible,.close:focus-visible,.find:focus-visible{outline:2px solid var(--on);outline-offset:2px}",
    ".open-btn svg,.close svg{width:16px;height:16px}",
    // Clicking anywhere outside the list closes it.
    ".scrim{position:fixed;inset:0;z-index:2147483000;background:none;pointer-events:none}",
    // The overlay is a sheet of clear glass: no tint, only the page blurred behind it, strongest under
    // the list and fading smoothly to nothing on the right. No edges.
    ".glass{position:fixed;inset:0;z-index:2147483001;pointer-events:none;opacity:0;transition:opacity .22s;",
    "-webkit-backdrop-filter:blur(18px) saturate(160%);backdrop-filter:blur(18px) saturate(160%);",
    "-webkit-mask-image:" + GLASS_MASK + ";mask-image:" + GLASS_MASK + "}",
    ".panel{position:fixed;top:0;bottom:0;left:0;z-index:2147483002;display:flex;flex-direction:column;width:300px;max-width:85vw;",
    "--hover:rgba(255,255,255,.5);--on-bg:rgba(255,255,255,.75);background:none;color:var(--text);",
    "opacity:0;transform:translateX(-16px);transition:opacity .22s,transform .22s ease,visibility .22s;visibility:hidden}",
    ":host(.dark) .panel{--hover:rgba(255,255,255,.08);--on-bg:rgba(255,255,255,.12)}",
    ":host(.open) .glass{opacity:1}",
    ":host(.open) .scrim{pointer-events:auto}",
    ":host(.open) .panel{opacity:1;transform:none;visibility:visible}",
    ".head{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:14px 12px 10px 16px}",
    ".title{min-width:0;font-weight:600;font-size:14px;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
    ".close{display:flex;align-items:center;justify-content:center;width:28px;height:28px;padding:0;border:0;border-radius:4px;",
    "background:none;color:var(--subtle);cursor:pointer}",
    ".close:hover{background:var(--hover);color:var(--text)}",
    ".find{display:flex;align-items:center;gap:8px;margin:0 8px 8px;padding:6px 8px;border:0;border-radius:4px;background:none;",
    "color:var(--subtle);font:inherit;text-align:left;cursor:pointer}",
    ".find:hover{background:var(--hover);color:var(--text)}",
    ".find svg{flex:none;width:16px;height:16px}",
    ".find span{flex:1}",
    ".find kbd{font:inherit;font-size:12px;color:var(--faint)}",
    ".label{padding:6px 16px 4px;font-size:11px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--faint)}",
    "nav{flex:1;overflow-y:auto;padding:0 8px 12px}",
    "a{display:flex;align-items:center;gap:8px;margin:1px 0;padding:6px 8px;border-radius:4px;color:var(--subtle);text-decoration:none}",
    "a:hover{background:var(--hover);color:var(--text)}",
    "a.page::before{content:'';flex:none;width:16px;height:16px;background:currentColor;opacity:.75;",
    "-webkit-mask:" + DOC_ICON + " center/contain no-repeat;mask:" + DOC_ICON + " center/contain no-repeat}",
    "a.on{background:var(--on-bg);color:var(--on);font-weight:500;box-shadow:inset 2px 0 0 var(--on)}",
    "a.on::before{opacity:1}",
    "a span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
    "a.target{align-items:flex-start}",
    "a.target::before{content:'';flex:none;width:16px;height:16px;margin-top:2px;background:currentColor;opacity:.75;",
    "-webkit-mask:var(--icon) center/contain no-repeat;mask:var(--icon) center/contain no-repeat}",
    "a.target.on::before{opacity:1}",
    ".target-text{display:flex;flex-direction:column;min-width:0}",
    ".target-text span{display:block}",
    ".target-meta{font-size:12px;font-weight:400;color:var(--faint)}",
    "a.on .target-meta{color:inherit;opacity:.8}",
    "nav + nav{margin-top:8px}",
    ".repo-name{margin:12px 8px 4px;font-size:12px;font-weight:600;color:var(--faint);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}",
    ".repo-name:first-child{margin-top:0}",
    ".repo-targets + .repo-targets{margin-top:4px}",
    ".foot{padding:10px 8px}",
    ".empty{padding:6px 16px;color:var(--faint)}"
  ].join("");

  function el(tag, props, children) {
    var node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (k) {
      if (k === "text") node.textContent = props[k];
      else if (k === "html") node.innerHTML = props[k];
      else node.setAttribute(k, props[k]);
    });
    (children || []).forEach(function (c) { node.appendChild(c); });
    return node;
  }

  function markCurrent(link) {
    link.classList.add("on");
    link.setAttribute("aria-current", "page");
  }

  function plural(n, one, many) { return n + " " + (n === 1 ? one : many); }

  var host = el("am-template-nav");
  var root = host.attachShadow({ mode: "open" });
  root.appendChild(el("style", { text: CSS }));

  var openTitle = "Pages";
  var openLabel = "Show pages";
  if (DIFF_TARGETS) {
    openTitle = "Worktrees and branches";
    openLabel = "Show worktrees and branches";
  }
  var openBtn = el("button", { class: "open-btn", type: "button", title: openTitle, "aria-label": openLabel,
                               "aria-expanded": "false", "aria-controls": "am-pages", html: ICON_LIST });
  var title = el("div", { class: "title", text: "Pages" });
  var closeBtn = el("button", { class: "close", type: "button", "aria-label": "Close pages", html: ICON_CLOSE });
  var list = el("nav", { "aria-label": "Pages in this template" });
  var worktrees = el("nav", { "aria-label": "Uncommitted changes by worktree" });
  var branches = el("nav", { "aria-label": "Branches" });
  var find = el("button", { class: "find", type: "button", "aria-haspopup": "dialog", html: ICON_SEARCH });
  find.appendChild(el("span", { text: "Search all artifacts" }));
  find.appendChild(el("kbd", { text: /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘⇧F" : "Ctrl+Shift+F" }));
  var scrim = el("div", { class: "scrim" });
  var glass = el("div", { class: "glass" });

  var listing;
  if (DIFF_TARGETS) {
    worktrees.style.flex = "none";
    branches.style.flex = "none";
    listing = [worktrees, branches];
  } else {
    listing = [el("div", { class: "label", text: "Pages" }), list];
  }
  var panel = el("aside", { class: "panel", id: "am-pages", role: "dialog", "aria-modal": "true", "aria-label": "Pages" },
    [el("div", { class: "head" }, [title, closeBtn]), find]
      .concat(listing)
      .concat([el("div", { class: "foot" }, [el("a", { href: "/", text: "← All templates" })])]));

  root.appendChild(openBtn);
  root.appendChild(scrim);
  root.appendChild(glass);
  root.appendChild(panel);

  function setOpen(open) {
    host.classList.toggle("open", open);
    openBtn.setAttribute("aria-expanded", String(open));
    if (open) {
      var focusTarget = list.querySelector("a.on") || list.querySelector("a") || closeBtn;
      focusTarget.focus();
    } else {
      openBtn.focus();
    }
  }
  openBtn.addEventListener("click", function () { setOpen(true); });
  closeBtn.addEventListener("click", function () { setOpen(false); });
  scrim.addEventListener("click", function () { setOpen(false); });
  find.addEventListener("click", function () {
    setOpen(false);
    document.dispatchEvent(new CustomEvent("am-search-open"));
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && host.classList.contains("open")) setOpen(false);
  });

  // Follow the page's theme: an explicit data-theme on <html>, else the system setting.
  var media = matchMedia("(prefers-color-scheme: dark)");
  function applyTheme() {
    var theme = document.documentElement.getAttribute("data-theme");
    var dark = theme ? theme === "dark" : media.matches;
    host.classList.toggle("dark", dark);
  }
  applyTheme();
  if (media.addEventListener) media.addEventListener("change", applyTheme);
  new MutationObserver(applyTheme).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // One server reviews every registered repository. With only one, its targets go straight into the
  // worktrees and branches lists. With more, each gets its own section inside the worktrees list,
  // headed by its folder name, with its worktrees and then its branches.
  function repoSections(repos) {
    var sections = {};
    repos.forEach(function (repo) {
      if (repos.length <= 1) {
        sections[repo.slug] = { worktrees: worktrees, branches: branches };
        return;
      }
      var name = repo.name + (repo.missing ? " (folder not found)" : "");
      var repoWorktrees = el("div", { class: "repo-targets" });
      var repoBranches = el("div", { class: "repo-targets" });
      worktrees.appendChild(el("div", { class: "repo-name", title: repo.path || "", text: name }));
      worktrees.appendChild(repoWorktrees);
      worktrees.appendChild(repoBranches);
      sections[repo.slug] = { worktrees: repoWorktrees, branches: repoBranches };
    });
    return sections;
  }

  // A repository with nothing to review leaves the list entirely.
  function removeEmptyRepos() {
    worktrees.querySelectorAll(".repo-name").forEach(function (head) {
      var repoWorktrees = head.nextElementSibling;
      var repoBranches = repoWorktrees && repoWorktrees.nextElementSibling;
      if (repoWorktrees && repoBranches && !repoWorktrees.children.length && !repoBranches.children.length) {
        head.remove();
        repoWorktrees.remove();
        repoBranches.remove();
      }
    });
  }

  // Only views with something to review: a worktree with uncommitted changes, a branch with commits
  // since the base (with none, its diff is empty or the same as its worktree's, listed already).
  // The open view stays, so the list still shows where you are.
  function worthListing(target, current) {
    if (target.id === current) return true;
    if (target.kind === "uncommitted") return target.changes !== 0;
    return target.commits !== 0;
  }

  function changesText(changes) {
    if (changes == null) return "";
    if (changes) return plural(changes, "changed file", "changed files");
    return "no changes";
  }

  function commitsText(target, base) {
    if (target.commits == null) return "";
    if (target.name === base) return "base branch";
    return plural(target.commits, "commit", "commits") + " ahead";
  }

  function targetLink(target, base, current) {
    var uncommitted = target.kind === "uncommitted";
    var meta;
    var linkTitle;
    if (uncommitted) {
      meta = [target.branch || "detached HEAD", changesText(target.changes)];
      linkTitle = "Uncommitted changes in " + target.name;
    } else {
      meta = [commitsText(target, base), target.path ? "checked out" : ""];
      linkTitle = target.name + (base ? " compared with " + base : "");
    }
    var query = target.id === "local" ? "" : "?target=" + encodeURIComponent(target.id);
    var link = el("a", { class: "target", href: location.pathname + query, title: linkTitle },
      [el("div", { class: "target-text" }, [
        el("span", { text: target.name }),
        el("span", { class: "target-meta", text: meta.filter(Boolean).join(" · ") })
      ])]);
    link.style.setProperty("--icon", uncommitted ? ICON_WORKTREE : ICON_BRANCH);
    if (target.id === current) markCurrent(link);
    return link;
  }

  function loadTargets() {
    var current = new URLSearchParams(location.search).get("target") || "local";
    fetch("/api/local-diff/targets", { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error();
      return r.json();
    }).then(function (data) {
      worktrees.textContent = "";
      branches.textContent = "";
      var repos = data.repos || [{ slug: "", base: data.base }];
      var baseOf = {};
      repos.forEach(function (repo) { baseOf[repo.slug] = repo.base; });
      var sections = repoSections(repos);
      var shown = data.targets.filter(function (target) { return worthListing(target, current); });
      shown.forEach(function (target) {
        var repo = target.repo || "";
        var base = baseOf[repo] || data.base;
        var section = sections[repo] || sections[""];
        var into = target.kind === "uncommitted" ? section.worktrees : section.branches;
        into.appendChild(targetLink(target, base, current));
      });
      removeEmptyRepos();
      if (!shown.length) worktrees.appendChild(el("div", { class: "empty", text: "No changes in any worktree or branch." }));
    }).catch(function () {
      worktrees.textContent = "";
      worktrees.appendChild(el("div", { class: "empty", text: "Couldn't load worktrees and branches." }));
    });
  }
  if (DIFF_TARGETS) {
    loadTargets();
    openBtn.addEventListener("click", loadTargets);
  }

  fetch("/api/catalog", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (catalog) {
    var template = catalog.templates.find(function (t) { return t.id === TEMPLATE; });
    if (!template) return;
    title.textContent = template.name;
    var pages = template.pages.slice().sort(function (a, b) { return a.title.localeCompare(b.title); });
    pages.forEach(function (page) {
      var href = "/?page=" + encodeURIComponent(template.id) + "/" + encodeURIComponent(page.id);
      var link = el("a", { class: "page", href: href, title: page.title }, [el("span", { text: page.title })]);
      if (page.id === PAGE) markCurrent(link);
      list.appendChild(link);
    });
    if (!pages.length) list.appendChild(el("div", { class: "empty", text: "No pages yet." }));
  }).catch(function () {
    list.appendChild(el("div", { class: "empty", text: "Couldn't load the pages." }));
  });

  var mount = MOUNT && document.querySelector(MOUNT);
  if (mount) {
    host.classList.add("inline");
    mount.appendChild(host);
  } else {
    (document.body || document.documentElement).appendChild(host);
  }
})();
