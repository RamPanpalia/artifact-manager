/* Word-level HTML diff shared by doc pages ("Changes" toggle) and history.html (compare view).
   window.cfDiffHtml(oldHtml, newHtml) -> { html, changes } */
(function () {
  "use strict";

  /* ---------- token diff (Myers) ---------- */
  var VOID = /^<(br|hr|img|input|meta|link|wbr|col|area|base|source)\b/i;
  function tokenize(html) { return html.match(/<[^>]+>|[^<\s]+|\s+/g) || []; }
  function isTag(t) { return t.charAt(0) === "<"; }
  function myers(a, b) {
    var n = a.length, m = b.length, v = { 1: 0 }, trace = [], d, k, x, y;
    outer:
    for (d = 0; d <= n + m; d++) {
      trace.push(Object.assign({}, v));
      for (k = -d; k <= d; k += 2) {
        x = (k === -d || (k !== d && v[k - 1] < v[k + 1])) ? v[k + 1] : v[k - 1] + 1;
        y = x - k;
        while (x < n && y < m && a[x] === b[y]) { x++; y++; }
        v[k] = x;
        if (x >= n && y >= m) break outer;
      }
    }
    var ops = [];
    x = n; y = m;
    for (d = trace.length - 1; d >= 0; d--) {
      var tv = trace[d];
      k = x - y;
      var pk = (k === -d || (k !== d && tv[k - 1] < tv[k + 1])) ? k + 1 : k - 1;
      var px = tv[pk], py = px - pk;
      while (x > px && y > py) { ops.push(["=", a[x - 1]]); x--; y--; }
      if (d > 0) {
        if (x === px) ops.push(["+", b[y - 1]]); else ops.push(["-", a[x - 1]]);
      }
      x = px; y = py;
    }
    return ops.reverse();
  }
  function balanced(toks) {
    var depth = 0, sawTag = false;
    for (var i = 0; i < toks.length; i++) {
      var t = toks[i];
      if (!isTag(t) || VOID.test(t) || /\/>$/.test(t)) continue;
      sawTag = true;
      depth += t.charAt(1) === "/" ? -1 : 1;
      if (depth < 0) return false;
    }
    return sawTag && depth === 0;
  }
  function renderRun(type, toks) {
    var keepTags = type === "+" || balanced(toks);
    var markTags = balanced(toks);
    var wrap = type === "+" ? "ins" : "del";
    var out = "", buf = [];
    function flush() {
      if (!buf.length) return;
      var text = buf.join("");
      if (/^\s*$/.test(text)) { if (type === "+") out += text; }
      else out += "<" + wrap + ' class="diff">' + text + "</" + wrap + ">";
      buf = [];
    }
    toks.forEach(function (t) {
      if (!isTag(t)) { buf.push(t); return; }
      flush();
      if (!keepTags) return;
      if (markTags && t.charAt(1) !== "/") t = t.replace(/^<([a-z0-9-]+)/i, '<$1 data-diff="' + (type === "+" ? "ins" : "del") + '"');
      out += t;
    });
    flush();
    return out;
  }
  // A short unchanged gap (up to two words, no tags) between two edits is folded into the edit,
  // so a reworded phrase reads as one removal and one addition instead of alternating words.
  function smallGap(toks) {
    var words = 0;
    for (var i = 0; i < toks.length; i++) {
      if (isTag(toks[i])) return false;
      if (/\S/.test(toks[i])) words++;
    }
    return words <= 2;
  }
  // Myers can place a pure insert/delete anywhere along a stretch of repeated tokens, e.g. a removed
  // table row may come out as "…</td></tr><tr><td>…" and lose its structure (its text then lands in
  // one cell of a neighbouring row). Slide each such run along the equal tokens around it until it
  // covers whole elements; if no position does, leave it where it was.
  function hasTag(toks) { return toks.some(isTag); }
  function slide(ops) {
    var i = 0;
    while (i < ops.length) {
      var t = ops[i][0], j = i;
      while (j < ops.length && ops[j][0] === t) j++;
      var pure = t !== "=" && (i === 0 || ops[i - 1][0] === "=") && (j === ops.length || ops[j][0] === "=");
      var toks = ops.slice(i, j).map(function (o) { return o[1]; });
      if (!pure || !hasTag(toks) || balanced(toks)) { i = j; continue; }
      var a = i, b = j;
      while (a > 0 && ops[a - 1][0] === "=" && ops[a - 1][1] === ops[b - 1][1]) {
        ops[b - 1] = ["=", ops[b - 1][1]]; ops[a - 1] = [t, ops[a - 1][1]]; a--; b--;
      }
      var found = false;
      for (;;) {
        if (balanced(ops.slice(a, b).map(function (o) { return o[1]; }))) { found = true; break; }
        if (b >= ops.length || ops[b][0] !== "=" || ops[b][1] !== ops[a][1]) break;
        ops[a] = ["=", ops[a][1]]; ops[b] = [t, ops[b][1]]; a++; b++;
      }
      if (!found) {
        while (a > i) { ops[b - 1] = ["=", ops[b - 1][1]]; ops[a - 1] = [t, ops[a - 1][1]]; a--; b--; }
        while (a < i) { ops[a] = ["=", ops[a][1]]; ops[b] = [t, ops[b][1]]; a++; b++; }
      }
      i = b;
    }
    return ops;
  }
  window.cfDiffHtml = function (oldHtml, newHtml) {
    var ops = slide(myers(tokenize(oldHtml), tokenize(newHtml)));
    var runs = [], i = 0;
    while (i < ops.length) {
      var type = ops[i][0], run = [];
      while (i < ops.length && ops[i][0] === type) { run.push(ops[i][1]); i++; }
      runs.push([type, run]);
    }
    var out = "", changes = 0, r = 0;
    while (r < runs.length) {
      if (runs[r][0] === "=") { out += runs[r][1].join(""); r++; continue; }
      var del = [], ins = [];
      while (r < runs.length) {
        var cur = runs[r];
        if (cur[0] === "-") del = del.concat(cur[1]);
        else if (cur[0] === "+") ins = ins.concat(cur[1]);
        else if (r + 1 < runs.length && smallGap(cur[1])) { del = del.concat(cur[1]); ins = ins.concat(cur[1]); }
        else break;
        r++;
      }
      changes++;
      if (del.length) out += renderRun("-", del);
      if (ins.length) out += renderRun("+", ins);
    }
    return { html: out, changes: changes };
  };
})();
