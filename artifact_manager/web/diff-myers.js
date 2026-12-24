  // Served in place of diff.js's own myers(), with the same result. The original copies its whole state
  // at every step, which freezes the page on a long document with many changes; this keeps one bit per
  // step and diagonal: whether the path got there by an insertion.
  function myers(a, b) {
    var n = a.length, m = b.length, mid = n + m + 1, v = new Int32Array(2 * mid + 1), trace = [], d, k, i, x, y;
    outer:
    for (d = 0; d <= n + m; d++) {
      var row = new Uint8Array((d >> 3) + 1);
      trace.push(row);
      for (k = -d; k <= d; k += 2) {
        var insert = k === -d || (k !== d && v[mid + k - 1] < v[mid + k + 1]);
        i = (k + d) >> 1;
        if (insert) row[i >> 3] |= 1 << (i & 7);
        x = insert ? v[mid + k + 1] : v[mid + k - 1] + 1;
        y = x - k;
        while (x < n && y < m && a[x] === b[y]) { x++; y++; }
        v[mid + k] = x;
        if (x >= n && y >= m) break outer;
      }
    }
    // Follow the diagonals back from the end, then replay the edits forward with the equal tokens between them.
    var edits = [];
    for (k = n - m; d > 0; d--) {
      i = (k + d) >> 1;
      var inserted = (trace[d][i >> 3] >> (i & 7)) & 1;
      edits.push(inserted);
      k += inserted ? 1 : -1;
    }
    var ops = [];
    x = y = 0;
    for (;;) {
      while (x < n && y < m && a[x] === b[y]) { ops.push(["=", a[x]]); x++; y++; }
      if (!edits.length) return ops;
      if (edits.pop()) ops.push(["+", b[y++]]); else ops.push(["-", a[x++]]);
    }
  }
