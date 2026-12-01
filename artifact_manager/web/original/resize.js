(function () {
  "use strict";

  var root = document.documentElement;
  var LIMITS = { side: [180, 480], panel: [280, 640] };

  function stored(key) {
    try { return parseInt(localStorage.getItem("cf-" + key + "-w"), 10) || 0; } catch (e) { return 0; }
  }
  function remember(key, value) {
    try {
      if (value) localStorage.setItem("cf-" + key + "-w", value);
      else localStorage.removeItem("cf-" + key + "-w");
    } catch (e) {}
  }
  function apply(key, width) {
    var w = Math.max(LIMITS[key][0], Math.min(LIMITS[key][1], width));
    root.style.setProperty("--" + key + "-w", w + "px");
    return w;
  }
  Object.keys(LIMITS).forEach(function (key) {
    var w = stored(key);
    if (w) apply(key, w);
  });

  var placers = [];
  function placeAll() { placers.forEach(function (p) { p(); }); }

  function addHandle(el, key, edge) {
    if (!el) return;
    var handle = document.createElement("div");
    handle.className = "rz";
    handle.title = "Drag to resize, double-click to reset";
    document.body.appendChild(handle);

    function place() {
      var r = el.getBoundingClientRect();
      var visible = r.width > 0 && getComputedStyle(el).display !== "none";
      handle.style.display = visible ? "block" : "none";
      if (visible) handle.style.left = (edge === "right" ? r.right : r.left) - 3 + "px";
    }
    placers.push(place);

    handle.addEventListener("pointerdown", function (e) {
      e.preventDefault();
      handle.setPointerCapture(e.pointerId);
      handle.classList.add("on");
      document.body.classList.add("rz-drag");
      var startX = e.clientX, startW = el.getBoundingClientRect().width;
      function move(ev) {
        var dx = ev.clientX - startX;
        apply(key, edge === "right" ? startW + dx : startW - dx);
        placeAll();
      }
      function up() {
        handle.classList.remove("on");
        document.body.classList.remove("rz-drag");
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
        remember(key, Math.round(el.getBoundingClientRect().width));
      }
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
    });

    handle.addEventListener("dblclick", function () {
      root.style.removeProperty("--" + key + "-w");
      remember(key, 0);
      placeAll();
    });
  }

  addHandle(document.getElementById("cf-side"), "side", "right");  addHandle(document.getElementById("c-panel"), "panel", "left");

  addEventListener("resize", placeAll);
  new MutationObserver(placeAll).observe(document.body, { attributes: true, attributeFilter: ["class"] });
  placeAll();
})();
