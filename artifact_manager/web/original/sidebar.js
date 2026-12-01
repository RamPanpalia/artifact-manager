/* Sidebar page list, shared by doc pages (via confluence.js) and history.html. */
(function () {
  "use strict";
  function h(tag, props) {
    var node = document.createElement(tag);
    Object.keys(props || {}).forEach(function (k) {
      if (k === "text") node.textContent = props[k];
      else node.setAttribute(k, props[k]);
    });
    for (var i = 2; i < arguments.length; i++) if (arguments[i]) node.appendChild(arguments[i]);
    return node;
  }
  var esc = function (s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); };
  // scope/design first, then release plan, test cases, then the rest (contracts) alphabetically
  var rank = function (t) { return /scop|design|rfc/i.test(t) ? 0 : /release plan/i.test(t) ? 1 : /test case/i.test(t) ? 2 : 3; };

  // activeFile: the current page's path ("confluence-docs/<page>.html") or its doc id. Only Confluence docs are listed.
  window.cfRenderPages = function (container, activeFile) {
    fetch("/api/pages").then(function (r) { return r.json(); }).then(function (list) {
      var groups = {}, order = [];
      list.filter(function (p) { return p.kind === "doc"; }).forEach(function (p) {
        var g = p.group || "Other";
        if (!groups[g]) { groups[g] = []; order.push(g); }
        groups[g].push(p);
      });
      order.sort(function (a, b) { return (a === "Other") - (b === "Other") || a.localeCompare(b); });
      // groups stay open or closed across pages, per viewer; the current page's group always opens
      var openGroups = {};
      try { openGroups = JSON.parse(localStorage.getItem("cf-groups-open") || "{}") || {}; } catch (e) {}
      order.forEach(function (g) {
        var box = h("details", { class: "side-group" }), pages = h("div", { class: "g-pages" });
        box.open = !!openGroups[g];
        box.addEventListener("toggle", function () {
          openGroups[g] = box.open;
          try { localStorage.setItem("cf-groups-open", JSON.stringify(openGroups)); } catch (e) {}
        });
        box.appendChild(h("summary", { title: g }, h("span", { class: "g-name", text: g }),
          h("span", { class: "g-count", text: String(groups[g].length) })));
        // drop the group name from titles ("Release Plan - <group>" → "Release Plan") and show [Draft] as a dot
        var strip = new RegExp("\\s*[-–:]\\s*" + esc(g) + "\\s*$", "i");
        groups[g].sort(function (a, b) { return rank(a.title) - rank(b.title) || a.title.localeCompare(b.title); });
        groups[g].forEach(function (p) {
          var name = p.title, tag = (name.match(/\s*\[(\w+)\]\s*$/) || [])[1];
          if (tag) name = name.replace(/\s*\[\w+\]\s*$/, "");
          name = name.replace(strip, "") || name;
          var a = h("a", { href: "/" + p.file, title: p.title }, h("span", { class: "p-name", text: name }),
            tag ? h("span", { class: "p-tag", title: tag, text: tag }) : null);
          if (activeFile === p.file || activeFile === p.doc) { a.classList.add("on"); box.open = true; }
          pages.appendChild(a);
        });
        box.appendChild(pages);
        container.appendChild(box);
      });
    }).catch(function () {});
  };
})();
