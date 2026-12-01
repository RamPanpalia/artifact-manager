(function () {
  "use strict";

  var DOC = document.body.getAttribute("data-doc") || location.pathname.replace(/^\//, "").replace(/\.html$/, "");
  var GROUP = document.body.getAttribute("data-group") || "";
  var content = document.getElementById("content");
  // data-comments-only: a page with its own layout (e.g. a PR review checklist) that only gets the comments panel
  var LITE = document.body.hasAttribute("data-comments-only");
  // data-item-comments: comments go on a whole item (self-review pages), never on selected text.
  // The page provides window.cfItems = { label(id), focus(id) } and listens for "cf-comments" events.
  var ITEMS = document.body.hasAttribute("data-item-comments");
  var API = "/api/comments";
  var state = { comments: [], tab: "open", active: null, pending: null, snapshot: "", item: null };
  function itemLabel(id) { return window.cfItems && window.cfItems.label ? window.cfItems.label(id) : id; }

  function $(sel, root) { return (root || document).querySelector(sel); }
  function store(key, value) {
    try { if (value === undefined) return localStorage.getItem(key); localStorage.setItem(key, value); } catch (e) { return null; }
  }
  function h(tag, props) {
    var node = document.createElement(tag);
    props = props || {};
    Object.keys(props).forEach(function (k) {
      if (k === "text") node.textContent = props[k];
      else if (k.slice(0, 2) === "on") node.addEventListener(k.slice(2), props[k]);
      else node.setAttribute(k, props[k]);
    });
    for (var i = 2; i < arguments.length; i++) if (arguments[i]) node.appendChild(arguments[i]);
    return node;
  }
  function fullDate(iso) {
    return new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
  }
  function ago(iso) {
    var s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 60) return "just now";
    if (s < 3600) return Math.floor(s / 60) + "m ago";
    if (s < 86400) return Math.floor(s / 3600) + "h ago";
    if (s < 172800) return "yesterday";
    return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
  }
  function time(iso) { return h("span", { text: ago(iso), title: fullDate(iso) }); }
  var currentAgentAuthor = "";
  function refreshAgentAuthor() {
    if (!GROUP) return;
    fetch("/api/leases", { cache: "no-store" }).then(function (res) {
      if (!res.ok) throw new Error("lease request failed");
      return res.json();
    }).then(function (leases) {
      var name = (leases[GROUP] && leases[GROUP].agent_author) || "";
      if (name !== currentAgentAuthor) { currentAgentAuthor = name; renderPanel(); }
    }).catch(function () { /* Keep the most recent label during a transient failure. */ });
  }
  refreshAgentAuthor();
  setInterval(refreshAgentAuthor, 5000);
  var WORKING_TTL = 3 * 60 * 1000;
  function isWorking(c) { return !!c.working_at && Date.now() - new Date(c.working_at).getTime() < WORKING_TTL; }
  function workingRow(comment) {
    var name = comment.working_author || currentAgentAuthor || "Agent";
    return h("div", { class: "c-working", role: "status", "aria-live": "polite" },
      avatar(name),
      h("span", { text: name + " is replying" }),
      h("span", { class: "dots", "aria-hidden": "true" }, h("i"), h("i"), h("i")));
  }
  function initials(name) { return (name || "?").trim().charAt(0).toUpperCase(); }
  var CLAUDE_ICON = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><g stroke="currentColor" stroke-width="2.4" stroke-linecap="round">' +
    '<line x1="12" y1="3" x2="12" y2="21"/><line x1="3" y1="12" x2="21" y2="12"/>' +
    '<line x1="5.6" y1="5.6" x2="18.4" y2="18.4"/><line x1="18.4" y1="5.6" x2="5.6" y2="18.4"/></g></svg>';
  function avatar(name) {
    if (name === "OpenAI") {
      return h("span", { class: "cf-avatar openai", title: "OpenAI" },
        h("img", { src: "/openai-blossom-white.svg", alt: "", width: "16", height: "16" }));
    }
    if (name === "Claude") {
      var a = h("span", { class: "cf-avatar claude", title: "Claude" });
      a.innerHTML = CLAUDE_ICON;
      return a;
    }
    return h("span", { class: "cf-avatar", text: initials(name) });
  }

  function api(method, path, body) {
    return fetch(path, {
      method: method,
      headers: { "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    });
  }
  function offline(on) { $("#cf-banner").classList.toggle("show", on); }

  /* ---------- text boxes ---------- */
  function grow(ta) {
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight + 2, 240) + "px";
  }
  /* Auto-grow, Cmd/Ctrl+Enter sends, Esc cancels, send button disabled while empty. */
  function wireBox(ta, sendBtn, onSend, onCancel) {
    function sync() { grow(ta); if (sendBtn) sendBtn.disabled = !ta.value.trim(); }
    ta.addEventListener("input", sync);
    ta.addEventListener("keydown", function (e) {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); if (ta.value.trim()) onSend(); }
      else if (e.key === "Escape" && onCancel) { e.preventDefault(); onCancel(); }
    });
    sync();
    return sync;
  }

  /* ---------- "Commenting as" ---------- */
  var asLines = [];
  function author() { return (store("cf-author") || "You").trim() || "You"; }
  function renderAs(line) {
    line.textContent = "";
    line.appendChild(document.createTextNode("Commenting as "));
    line.appendChild(h("b", { text: author() }));
    line.appendChild(document.createTextNode(" · "));
    line.appendChild(h("a", { href: "#", text: "change", onclick: function (e) {
      e.preventDefault();
      e.stopPropagation();
      var input = h("input", { type: "text", value: author(), "aria-label": "Your name" });
      function done() {
        store("cf-author", input.value.trim() || "You");
        asLines.forEach(renderAs);
      }
      input.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") { ev.preventDefault(); done(); }
        else if (ev.key === "Escape") { ev.preventDefault(); asLines.forEach(renderAs); }
      });
      input.addEventListener("blur", done);
      line.textContent = "Commenting as ";
      line.appendChild(input);
      input.focus();
      input.select();
    } }));
  }
  function asLine() {
    var line = h("span", { class: "c-as" });
    asLines.push(line);
    renderAs(line);
    return line;
  }

  /* ---------- theme, panel toggle ---------- */
  var root = document.documentElement;
  var savedTheme = store("cf-theme");
  if (savedTheme) root.setAttribute("data-theme", savedTheme);
  if (!LITE) $("#theme-btn").addEventListener("click", function () {
    var cur = root.getAttribute("data-theme") || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    var next = cur === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    store("cf-theme", next);
  });
  if (store("cf-panel") !== "closed") document.body.classList.add("panel-open");
  $("#panel-btn").addEventListener("click", function () {
    var open = document.body.classList.toggle("panel-open");
    store("cf-panel", open ? "open" : "closed");
  });

  /* ---------- sidebar: pages + on this page ---------- */
  var heads = [];
  function spy() {
    var toc = $("#side-toc"), cur = null;
    if (!toc) return;
    heads.forEach(function (hd) { if (hd.getBoundingClientRect().top <= 110) cur = hd.id; });
    [].forEach.call(toc.children, function (a) { a.classList.toggle("on", a.dataset.target === cur); });
  }
  function buildToc() {
    var toc = $("#side-toc");
    toc.textContent = "";
    heads = [].filter.call(content.querySelectorAll("h2,h3"), function (hd) { return !hd.closest('del,[data-diff="del"]'); });
    toc.parentNode.hidden = !heads.length;
    heads.forEach(function (hd, i) {
      if (!hd.id) hd.id = "s" + i;
      var a = h("a", { href: "#" + hd.id, text: hd.textContent, class: hd.tagName === "H3" ? "sub" : "" });
      a.dataset.target = hd.id;
      toc.appendChild(a);
    });
    spy();
  }
  function buildSidebar() {
    var side = $("#cf-side");
    var pages = h("div", { id: "side-pages" });
    // collapsible sections; open/closed is remembered per viewer
    function section(title, key, body) {
      var box = h("details", { class: "side-sec" }, h("summary", { text: title }), body);
      try { box.open = localStorage.getItem(key) !== "0"; } catch (e) { box.open = true; }
      box.addEventListener("toggle", function () {
        try { localStorage.setItem(key, box.open ? "1" : "0"); } catch (e) {}
      });
      side.appendChild(box);
    }
    section("Pages", "cf-pages-open", pages);
    section("On this page", "cf-toc-open", h("div", { id: "side-toc" }));
    buildToc();
    addEventListener("scroll", spy, { passive: true });

    // the page list lives in sidebar.js so history.html renders the same one
    var render = function () { window.cfRenderPages(pages, location.pathname.slice(1)); };
    if (window.cfRenderPages) render();
    else document.head.appendChild(h("script", { src: "/sidebar.js", onload: render }));
  }

  /* ---------- text marks ---------- */
  function textNodes() {
    var w = document.createTreeWalker(content, NodeFilter.SHOW_TEXT, null), out = [], n;
    while ((n = w.nextNode())) out.push(n);
    return out;
  }
  function fullText() { return textNodes().map(function (n) { return n.nodeValue; }).join(""); }
  function unwrap() {
    [].forEach.call(content.querySelectorAll("mark.ic-mark"), function (m) {
      var p = m.parentNode;
      while (m.firstChild) p.insertBefore(m.firstChild, m);
      p.removeChild(m);
    });
    content.normalize();
  }
  function wrap(start, end, cid) {
    var pos = 0, todo = [];
    textNodes().forEach(function (n) {
      var len = n.nodeValue.length, s = Math.max(start, pos), e = Math.min(end, pos + len);
      var structural = /^(TABLE|THEAD|TBODY|TR|UL|OL)$/.test(n.parentNode.nodeName);
      if (s < e && !(structural && /^\s*$/.test(n.nodeValue))) todo.push([n, s - pos, e - pos]);
      pos += len;
    });
    todo.forEach(function (t) {
      var mid = t[0];
      if (t[1] > 0) mid = mid.splitText(t[1]);
      if (t[2] - t[1] < mid.nodeValue.length) mid.splitText(t[2] - t[1]);
      var m = document.createElement("mark");
      m.className = "ic-mark";
      m.setAttribute("data-cid", cid);
      mid.parentNode.insertBefore(m, mid);
      m.appendChild(mid);
    });
  }
  function applyMarks() {
    unwrap();
    // comment offsets are against the clean page, so no marks while changes are shown
    if (diffOn) { updateMarkToggle(); return; }
    var full = fullText();
    state.comments.forEach(function (c) {
      c._orphan = false;
      if (!c.quote || c.item || c.resolved) return;
      var at = c.start != null && full.substr(c.start, c.quote.length) === c.quote ? c.start : full.indexOf(c.quote);
      if (at < 0) { c._orphan = true; return; }
      wrap(at, at + c.quote.length, c.id);
    });
    setActive(state.active);
    updateMarkToggle();
  }

  /* ---------- show / hide highlights ---------- */
  var markToggle = h("button", { class: "mark-toggle", type: "button", title: "Show or hide comment highlights" });
  document.body.appendChild(markToggle);
  if (store("cf-hide-marks") === "1") document.body.classList.add("hide-marks");
  function updateMarkToggle() {
    var n = new Set([].map.call(content.querySelectorAll("mark.ic-mark"), function (m) { return m.getAttribute("data-cid"); })).size;
    var hidden = document.body.classList.contains("hide-marks");
    markToggle.textContent = "";
    markToggle.appendChild(h("i"));
    markToggle.appendChild(document.createTextNode((hidden ? "Show highlights" : "Hide highlights") + " (" + n + ")"));
    markToggle.classList.toggle("show", n > 0);
  }
  markToggle.addEventListener("click", function () {
    var hidden = document.body.classList.toggle("hide-marks");
    store("cf-hide-marks", hidden ? "1" : "0");
    updateMarkToggle();
  });
  function setActive(id) {
    state.active = id;
    [].forEach.call(content.querySelectorAll("mark.ic-mark"), function (m) {
      m.classList.toggle("active", m.getAttribute("data-cid") === id);
    });
    [].forEach.call(document.querySelectorAll(".c-card"), function (c) {
      c.classList.toggle("active", c.getAttribute("data-cid") === id);
    });
  }

  /* ---------- panel ---------- */
  function card(c) {
    var node = h("div", { class: "c-card", "data-cid": c.id });
    node.appendChild(h("div", { class: "c-who" }, avatar(c.author), h("b", { text: c.author }), time(c.created_at)));
    if (c.item) node.appendChild(h("button", { class: "c-item", type: "button", text: itemLabel(c.item), title: "Go to the item", onclick: function (e) {
      e.stopPropagation();
      if (window.cfItems && window.cfItems.focus) window.cfItems.focus(c.item);
    } }));
    if (c.quote && !c.item) node.appendChild(h("div", { class: "c-quote", text: c.quote }));
    if (c._orphan) node.appendChild(h("div", { class: "c-orphan", text: "The commented text has changed or was removed." }));
    node.appendChild(h("p", { class: "c-body", text: c.body }));

    function replyBox(parentId, toName) {
      var wrapEl = h("div", { class: "c-replybox" });
      var area = h("textarea", { placeholder: "Write a reply…  (⌘/Ctrl+Enter to send)", rows: "2" });
      var send = h("button", { class: "btn btn-primary", type: "button", text: "Reply" });
      var cancel = h("button", { class: "btn btn-subtle", type: "button", text: "Cancel" });
      function close() { area.value = ""; wrapEl.classList.remove("open"); sync(); }
      function submit() {
        var body = area.value.trim();
        if (!body) return;
        send.disabled = true;
        api("POST", API + "/" + c.id + "/replies", { body: body, author: author(), parent_id: parentId })
          .then(refresh).catch(function () { offline(true); send.disabled = false; });
      }
      send.addEventListener("click", function (e) { e.stopPropagation(); submit(); });
      cancel.addEventListener("click", function (e) { e.stopPropagation(); close(); });
      area.addEventListener("click", function (e) { e.stopPropagation(); });
      var sync = wireBox(area, send, submit, close);
      wrapEl.appendChild(h("div", { class: "c-replyto", text: "Replying to " + toName }));
      wrapEl.appendChild(area);
      wrapEl.appendChild(h("div", { class: "c-boxrow" }, asLine(), cancel, send));
      return {
        box: wrapEl,
        toggle: function () {
          var open = wrapEl.classList.toggle("open");
          if (open) { sync(); area.focus(); }
        },
      };
    }

    var byParent = {}, names = {};
    c.replies.forEach(function (r) {
      names[r.id] = r.author;
      var key = r.parent_id || "";
      (byParent[key] = byParent[key] || []).push(r);
    });
    function renderReplies(parentKey, container, depth) {
      (byParent[parentKey] || []).forEach(function (r) {
        var who = h("div", { class: "c-who" }, avatar(r.author), h("b", { text: r.author }), time(r.created_at));
        if (depth > 3 && r.parent_id) who.appendChild(h("span", { class: "c-to", text: "↳ " + names[r.parent_id] }));
        var rb = replyBox(r.id, r.author);
        var el = h("div", { class: "c-reply" }, who, h("p", { class: "c-body", text: r.body }),
          h("div", { class: "c-actions" }, h("button", { class: "btn-link btn", type: "button", text: "Reply", onclick: function (e) {
            e.stopPropagation(); rb.toggle();
          } })),
          rb.box);
        container.appendChild(el);
        renderReplies(r.id, depth < 3 ? el : container, depth + 1);
      });
    }
    renderReplies("", node, 1);

    if (isWorking(c)) node.appendChild(workingRow(c));

    var top = replyBox(null, c.author);
    var actions = h("div", { class: "c-actions" },
      h("button", { class: "btn-link btn", type: "button", text: "Reply", onclick: function (e) { e.stopPropagation(); top.toggle(); } }),
      h("button", { class: "btn-link btn", type: "button", text: c.resolved ? "Reopen" : "Resolve", onclick: function (e) {
        e.stopPropagation();
        api("PATCH", API + "/" + c.id, { resolved: !c.resolved }).then(refresh).catch(function () { offline(true); });
      } }),
      c.addressed ? h("span", { class: "c-badge", text: "Addressed" }) : null,
      h("span", { class: "sp" }),
      h("button", { class: "btn-link btn danger", type: "button", text: "Delete", onclick: function (e) {
        e.stopPropagation();
        if (confirm("Delete this comment?")) api("DELETE", API + "/" + c.id).then(refresh).catch(function () { offline(true); });
      } }));
    node.appendChild(actions);
    node.appendChild(top.box);

    node.addEventListener("click", function () {
      setActive(c.id);
      var m = content.querySelector('mark.ic-mark[data-cid="' + c.id + '"]');
      if (m) m.scrollIntoView({ block: "center", behavior: "smooth" });
    });
    return node;
  }
  // on item pages the panel can be narrowed to one item's threads, which is also where a new comment goes
  var itemBar = h("div", { class: "c-filter" });
  if (ITEMS) $(".c-head").appendChild(itemBar);
  function renderItemBar() {
    itemBar.textContent = "";
    itemBar.hidden = !state.item;
    if (!state.item) return;
    itemBar.appendChild(h("span", { text: "Comments on " }));
    itemBar.appendChild(h("button", { class: "c-item", type: "button", text: itemLabel(state.item), onclick: function () {
      if (window.cfItems && window.cfItems.focus) window.cfItems.focus(state.item);
    } }));
    itemBar.appendChild(h("a", { href: "#", text: "Show all", onclick: function (e) { e.preventDefault(); window.cfComment(null); } }));
  }
  function renderPanel() {
    var scoped = state.comments.filter(function (c) { return !state.item || c.item === state.item; });
    var open = scoped.filter(function (c) { return !c.resolved; });
    var done = scoped.filter(function (c) { return c.resolved; });
    renderItemBar();
    $("#tab-open").textContent = "Open (" + open.length + ")";
    $("#tab-done").textContent = "Resolved (" + done.length + ")";
    $("#tab-open").classList.toggle("on", state.tab === "open");
    $("#tab-done").classList.toggle("on", state.tab === "done");
    $("#panel-count").textContent = state.comments.filter(function (c) { return !c.resolved; }).length;
    asLines = asLines.filter(function (l) { return !$("#c-list").contains(l); });
    var list = $("#c-list");
    list.textContent = "";
    var shown = state.tab === "open" ? open : done;
    var hint = ITEMS ? "No open comments. Use Comment on an item to add one." : "No open comments. Select text on the page to add one.";
    if (!shown.length) list.appendChild(h("p", { class: "c-empty", text: state.tab === "open" ? hint : "Nothing resolved yet." }));
    shown.forEach(function (c) { list.appendChild(card(c)); });
    setActive(state.active);
  }
  $("#tab-open").addEventListener("click", function () { state.tab = "open"; renderPanel(); });
  $("#tab-done").addEventListener("click", function () { state.tab = "done"; renderPanel(); });

  /* ---------- page comment composer ---------- */
  var pageText = $("#c-page-text"), pageSend = $("#c-page-send");
  var oldAuthor = $("#c-author");
  if (oldAuthor) oldAuthor.parentNode.replaceChild(asLine(), oldAuthor);
  pageText.setAttribute("placeholder", "Add a page comment…  (⌘/Ctrl+Enter to send)");
  pageText.setAttribute("rows", "2");
  function sendPageComment() {
    var body = pageText.value.trim();
    if (!body) return;
    pageSend.disabled = true;
    api("POST", API, { doc: DOC, body: body, author: author(), item: state.item || undefined })
      .then(function () { pageText.value = ""; syncPage(); return refresh(); })
      .catch(function () { offline(true); syncPage(); });
  }
  var syncPage = wireBox(pageText, pageSend, sendPageComment, function () { pageText.value = ""; syncPage(); pageText.blur(); });
  pageSend.addEventListener("click", sendPageComment);
  // open the panel on one item's threads (null shows all), with the composer aimed at that item
  window.cfComment = function (itemId) {
    state.item = itemId || null;
    state.tab = "open";
    document.body.classList.add("panel-open");
    store("cf-panel", "open");
    pageText.setAttribute("placeholder", state.item ? "Comment on " + itemLabel(state.item) + "…  (⌘/Ctrl+Enter to send)" : "Add a page comment…  (⌘/Ctrl+Enter to send)");
    renderPanel();
    if (state.item) pageText.focus();
  };

  function refresh() {
    return api("GET", API + "?doc=" + encodeURIComponent(DOC)).then(function (list) {
      offline(false);
      var snap = JSON.stringify(list) + "|" + list.map(isWorking).join(",");
      if (snap === state.snapshot) return;
      state.snapshot = snap;
      state.comments = list;
      applyMarks();
      renderPanel();
      document.dispatchEvent(new CustomEvent("cf-comments", { detail: list }));
    }).catch(function () { offline(true); });
  }

  /* ---------- selecting text to comment ---------- */
  var fab = $("#ic-fab"), pop = $("#ic-pop"), popText = $("#ic-text"), popSave = $("#ic-save");
  var oldPopAuthor = $("#ic-author");
  if (oldPopAuthor) oldPopAuthor.parentNode.removeChild(oldPopAuthor);
  pop.insertBefore(h("div", { class: "hd", text: "Comment on selection" }), pop.firstChild);
  var popRow = $(".row", pop);
  popRow.insertBefore(asLine(), popRow.firstChild);
  popText.setAttribute("rows", "2");
  popText.setAttribute("placeholder", "Add a comment…  (⌘/Ctrl+Enter to save)");

  function hideUi() { fab.style.display = "none"; pop.style.display = "none"; }
  function cancelPending() { state.pending = null; popText.value = ""; hideUi(); }
  document.addEventListener("mouseup", function (e) {
    if (e.target.closest(".ic-fab,.ic-pop")) return;
    if (diffOn || ITEMS) { hideUi(); return; }
    setTimeout(function () {
      var sel = getSelection();
      if (!sel || sel.isCollapsed || !sel.rangeCount) { if (pop.style.display !== "block") hideUi(); return; }
      var r = sel.getRangeAt(0);
      if (!content.contains(r.commonAncestorContainer)) { hideUi(); return; }
      var raw = r.toString();
      var pre = document.createRange();
      pre.selectNodeContents(content);
      pre.setEnd(r.startContainer, r.startOffset);
      var lead = raw.length - raw.replace(/^\s+/, "").length;
      var quote = raw.trim();
      if (!quote) { hideUi(); return; }
      state.pending = { quote: quote, start: pre.toString().length + lead };
      var rect = r.getBoundingClientRect();
      fab.style.left = Math.min(rect.right, innerWidth - 150) + "px";
      fab.style.top = rect.bottom + 8 + "px";
      fab.style.display = "block";
      pop.style.display = "none";
    }, 0);
  });
  fab.addEventListener("mousedown", function (e) { e.preventDefault(); });
  fab.addEventListener("click", function () {
    if (!state.pending) return;
    $("#ic-quote").textContent = state.pending.quote;
    popText.value = "";
    pop.style.left = Math.max(12, Math.min(parseFloat(fab.style.left), innerWidth - 352)) + "px";
    pop.style.top = fab.style.top;
    pop.style.display = "block";
    fab.style.display = "none";
    syncPop();
    popText.focus();
  });
  function savePending() {
    var body = popText.value.trim();
    if (!body || !state.pending) return;
    popSave.disabled = true;
    api("POST", API, { doc: DOC, quote: state.pending.quote, start: state.pending.start, body: body, author: author() })
      .then(function (c) {
        state.active = c.id;
        state.tab = "open";
        cancelPending();
        getSelection().removeAllRanges();
        document.body.classList.add("panel-open");
        state.snapshot = "";
        return refresh();
      }).catch(function () { offline(true); syncPop(); });
  }
  var syncPop = wireBox(popText, popSave, savePending, cancelPending);
  popSave.addEventListener("click", savePending);
  $("#ic-cancel").addEventListener("click", cancelPending);

  content.addEventListener("click", function (e) {
    var m = e.target.closest("mark.ic-mark");
    if (!m) return;
    state.tab = "open";
    document.body.classList.add("panel-open");
    renderPanel();
    setActive(m.getAttribute("data-cid"));
    var c = document.querySelector('.c-card[data-cid="' + m.getAttribute("data-cid") + '"]');
    if (c) c.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
  // comments-only pages can have text inside labels: selecting it or clicking a highlight must not toggle them
  if (LITE) content.addEventListener("click", function (e) {
    var sel = getSelection();
    if (e.target.tagName === "INPUT") return;
    if (e.target.closest("mark.ic-mark") || (sel && !sel.isCollapsed && content.contains(sel.anchorNode))) e.preventDefault();
  }, true);

  /* ---------- page header meta ---------- */
  // comments-only pages show just the chips (group, published), and only if they have a #cf-meta
  var meta = $("#cf-meta") || h("div");
  var by = document.body.getAttribute("data-author") || "You";
  var upd = document.body.getAttribute("data-updated");
  var metaText = h("span", { text: by + (upd ? " · Last updated " + upd : "") });
  if (!LITE) {
    meta.appendChild(avatar(by));
    meta.appendChild(metaText);
  }
  var historyLink = h("a", { href: "/history.html?doc=" + encodeURIComponent(DOC), text: "Page history" });
  function loadMeta() {
    return api("GET", "/api/versions?doc=" + encodeURIComponent(DOC)).then(function (info) {
      var vs = info.versions;
      if (!vs.length) return;
      var last = vs[vs.length - 1];
      var date = new Date(last.date).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
      metaText.textContent = by + " · v" + last.v + " · Last updated " + date + " · ";
      if (!historyLink.parentNode) meta.appendChild(historyLink);
    }).catch(function () {});
  }
  loadMeta();

  var chips = h("span", { class: "meta-chips" });
  meta.appendChild(chips);

  /* ---------- published copies: data-published="<url> [<url> …]" ---------- */
  var pubBox = h("span", { class: "pub-chips" });
  chips.appendChild(pubBox);
  var PUB_SITES = [[/atlassian\.net$/, "Confluence"], [/(^|\.)github\.com$/, "GitHub"], [/^docs\.google\.com$/, "Google Docs"], [/notion\.(so|site)$/, "Notion"]];
  function renderPublished() {
    pubBox.textContent = "";
    (document.body.getAttribute("data-published") || "").split(/\s+/).filter(Boolean).forEach(function (url) {
      var host = "";
      try { host = new URL(url).hostname; } catch (e) { return; }
      var site = PUB_SITES.filter(function (s) { return s[0].test(host); })[0];
      pubBox.appendChild(h("a", { class: "pub-chip", href: url, target: "_blank", rel: "noopener", title: "Published copy: " + url },
        h("span", { text: "Published on " + (site ? site[1] : host.replace(/^www\./, "")) }), h("i")));
    });
  }
  renderPublished();

  /* ---------- group chip: the task this page belongs to, and whether a session is answering its comments; click copies the name ---------- */
  var GROUP = document.body.getAttribute("data-group") || "";
  var groupName = h("span", { text: GROUP || "No group" });
  var groupChip = h("button", { class: "grp-chip", type: "button" }, h("i"), groupName, h("b", { class: "grp-copy", "aria-hidden": "true" }));
  chips.appendChild(groupChip);
  var leaseNote = "";
  function chipTitle() {
    groupChip.title = GROUP ? "Group: " + GROUP + " (click to copy)\n" + leaseNote : "This page has no data-group, so no session watches its comments";
  }
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    var ta = h("textarea", { style: "position:fixed;opacity:0" });
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    var ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok ? Promise.resolve() : Promise.reject();
  }
  groupChip.addEventListener("click", function () {
    if (!GROUP) return;
    copyText(GROUP).then(function () {
      groupName.textContent = "Copied";
      groupChip.classList.add("copied");
      setTimeout(function () { groupName.textContent = GROUP; groupChip.classList.remove("copied"); }, 1200);
    }).catch(function () {});
  });
  function loadLease() {
    if (!GROUP) { chipTitle(); return; }
    api("GET", "/api/leases").then(function (leases) {
      var l = leases[GROUP];
      groupChip.classList.toggle("on", !!l);
      leaseNote = l ? "Comments answered by session " + l.session + " (active " + l.age + "s ago)" : "No session is watching this group's comments";
      chipTitle();
    }).catch(function () {});
  }
  loadLease();
  setInterval(loadLease, 10000);

  /* ---------- refresh content without reloading ---------- */
  var lastHtml = content.innerHTML;
  var refreshBtn = h("button", { class: "btn btn-subtle", id: "refresh-btn", type: "button", text: "Refresh", title: "Load the latest version of this page" });
  if (!LITE) $("#theme-btn").parentNode.insertBefore(refreshBtn, $("#theme-btn"));
  function flash(text) {
    refreshBtn.textContent = text;
    setTimeout(function () { refreshBtn.textContent = "Refresh"; refreshBtn.disabled = false; }, 1500);
  }
  refreshBtn.addEventListener("click", function () {
    refreshBtn.disabled = true;
    refreshBtn.textContent = "Refreshing…";
    var y = scrollY;
    fetch(location.pathname + "?_=" + Date.now(), { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (text) {
        var d = new DOMParser().parseFromString(text, "text/html");
        var fresh = d.getElementById("content"), title = d.querySelector(".cf-title");
        var changed = !!fresh && fresh.innerHTML !== lastHtml;
        if (changed) {
          lastHtml = fresh.innerHTML;
          if (!diffOn) { content.innerHTML = lastHtml; buildToc(); state.snapshot = ""; }
        }
        if (title) $(".cf-title").textContent = title.textContent;
        var pub = d.body && d.body.getAttribute("data-published");
        if (pub !== (document.body.getAttribute("data-published") || null)) {
          if (pub) document.body.setAttribute("data-published", pub); else document.body.removeAttribute("data-published");
          renderPublished();
        }
        // a new snapshot can move the diff base even when the content is unchanged
        return Promise.all([loadMeta(), refresh(), diffOn ? showContent() : null]).then(function () {
          scrollTo(0, y);
          flash(changed ? "Updated" : "Up to date");
        });
      })
      .catch(function () { flash("Refresh failed"); });
  });

  /* ---------- changes since the previous version ---------- */
  var diffOn = !LITE && (/[?&]changes\b/.test(location.search) || store("cf-show-diff") === "1"), diffSeq = 0, diffAt = -1;
  var diffBtn = h("button", { class: "btn btn-subtle", id: "diff-btn", type: "button", text: "Changes", title: "Highlight what changed since the published Confluence version (or the previous version if unpublished)" });
  if (!LITE) $("#theme-btn").parentNode.insertBefore(diffBtn, $("#theme-btn"));
  var diffBar = h("div", { class: "diff-bar" });
  diffBar.hidden = true;
  content.parentNode.insertBefore(diffBar, content);

  function loadVersion(n) {
    return fetch("/versions/" + encodeURIComponent(DOC) + "/v" + n + ".html", { cache: "no-store" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (text) {
        var c = new DOMParser().parseFromString(text, "text/html").getElementById("content");
        return c ? c.innerHTML : "";
      });
  }
  function needDiffJs() {
    return window.cfDiffHtml ? Promise.resolve() : new Promise(function (ok, fail) {
      document.head.appendChild(h("script", { src: "/diff.js", onload: ok, onerror: fail }));
    });
  }
  function squash(s) { return s.replace(/\s+/g, " ").trim(); }
  // The base is the version before what is on screen: v(N-1) when the page matches vN, vN when it has unsaved edits.
  // With a published version recorded, Changes shows everything since what is on Confluence; otherwise
  // it falls back to the previous saved version.
  function diffBase() {
    return api("GET", "/api/versions?doc=" + encodeURIComponent(DOC)).then(function (info) {
      var vs = info.versions, n = vs.length;
      if (!n) return null;
      if (info.published && info.published <= n) {
        return loadVersion(info.published).then(function (html) {
          return { v: info.published, html: html, published: true, cur: n };
        });
      }
      return loadVersion(n).then(function (html) {
        if (squash(html) !== squash(lastHtml)) return { v: n, html: html, unsaved: true };
        if (n < 2) return null;
        return loadVersion(n - 1).then(function (prev) { return { v: n - 1, html: prev, cur: n, note: vs[n - 1].note }; });
      });
    });
  }
  function diffTargets() {
    var all = [].slice.call(content.querySelectorAll("ins.diff,del.diff,[data-diff]"));
    return all.filter(function (el) { return !el.parentNode.closest("ins.diff,del.diff,[data-diff]"); });
  }
  function nextChange() {
    var els = diffTargets();
    if (!els.length) return;
    diffAt = (diffAt + 1) % els.length;
    var el = els[diffAt];
    el.scrollIntoView({ block: "center", behavior: "smooth" });
    el.classList.remove("diff-flash");
    void el.offsetWidth;
    el.classList.add("diff-flash");
    $(".diff-pos", diffBar).textContent = diffAt + 1 + " / " + els.length;
  }
  function renderBar(base, changes) {
    diffBar.textContent = "";
    if (!base) {
      diffBar.appendChild(h("span", { class: "diff-sum", text: "No earlier version to compare with yet." }));
    } else {
      var title = base.published ? "Changes since the published Confluence version (v" + base.v + ")"
        : base.unsaved ? "Unsaved changes since v" + base.v : "Changes in v" + base.cur;
      var sum = h("span", { class: "diff-sum" }, h("b", { text: title }));
      sum.appendChild(document.createTextNode(" · " + changes + " change" + (changes === 1 ? "" : "s")));
      if (base.note) sum.appendChild(h("span", { class: "diff-note", text: base.note }));
      diffBar.appendChild(sum);
      diffBar.appendChild(h("span", { class: "legend" }, h("ins", { class: "diff", text: "added" }), h("del", { class: "diff", text: "removed" })));
      if (changes) {
        diffBar.appendChild(h("span", { class: "diff-pos", text: "" }));
        diffBar.appendChild(h("button", { class: "btn btn-subtle", type: "button", text: "Next change", onclick: nextChange }));
      }
      if (!base.unsaved && base.cur > base.v) diffBar.appendChild(h("a", { href: "/history.html?doc=" + encodeURIComponent(DOC) + "&v=" + base.v + "&compare=" + base.cur, text: "Open in history" }));
    }
    diffBar.appendChild(h("button", { class: "btn btn-subtle", type: "button", text: "Hide", onclick: toggleDiff }));
  }
  function showContent() {
    var seq = ++diffSeq;
    diffBtn.classList.toggle("on", diffOn);
    diffBtn.setAttribute("aria-pressed", String(diffOn));
    if (!diffOn) {
      document.body.classList.remove("diff-on");
      diffBar.hidden = true;
      content.innerHTML = lastHtml;
      buildToc();
      state.snapshot = "";
      return refresh();
    }
    return Promise.all([needDiffJs(), diffBase()]).then(function (r) {
      if (seq !== diffSeq || !diffOn) return;
      var base = r[1], res = base ? window.cfDiffHtml(base.html, lastHtml) : null;
      document.body.classList.add("diff-on");
      hideUi();
      content.innerHTML = res ? res.html : lastHtml;
      diffAt = -1;
      renderBar(base, res ? res.changes : 0);
      diffBar.hidden = false;
      buildToc();
      applyMarks();
    }).catch(function () {
      diffOn = false;
      showContent();
      diffBtn.textContent = "Changes unavailable";
      setTimeout(function () { diffBtn.textContent = "Changes"; }, 1500);
    });
  }
  function toggleDiff() {
    diffOn = !diffOn;
    store("cf-show-diff", diffOn ? "1" : "0");
    showContent();
  }
  diffBtn.addEventListener("click", toggleDiff);

  if (!LITE) buildSidebar();
  var rs = document.createElement("script");
  rs.src = "/resize.js";
  document.body.appendChild(rs);
  refresh();
  if (diffOn) showContent();
  setInterval(function () {
    var a = document.activeElement;
    if (a && a.closest && a.closest("#c-panel") && (a.tagName === "TEXTAREA" || a.tagName === "INPUT") && a.value) return;
    refresh();
  }, 2000);
})();
