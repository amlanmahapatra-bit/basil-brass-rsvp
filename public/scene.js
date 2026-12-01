/* Lantern arcade scene: scaling, nav/monogram layout, lantern reveal, layer parallax. No libraries. */
(function () {
  "use strict";
  var root = document.documentElement;
  var stage = document.getElementById("top");
  var frame = document.getElementById("frame");
  var lit = document.getElementById("lit");
  var orb = document.getElementById("orb");
  var navLinks = Array.prototype.slice.call(document.querySelectorAll(".nav a"));
  var mono = document.querySelector(".mono");
  var layers = Array.prototype.slice.call(document.querySelectorAll(".L"));
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)");

  var HALF_W = { sky: 1120, arcade: 848.85, statue: Infinity };
  var W = 0, H = 0, u = 1, fx = 0, fy = 0, halfVis = 720, small = false;
  var target = { x: 720, y: 470 }, pos = { x: 720, y: 470 }, par = 0;

  function clamp(v, a, b) { return Math.min(b, Math.max(a, v)); }

  var ratioCache = {};
  function baseRatio(font) {
    if (ratioCache[font]) return ratioCache[font];
    var r = 0.8;
    try {
      var ctx = document.createElement("canvas").getContext("2d");
      ctx.font = font;
      var m = ctx.measureText("Hxg");
      if (m.fontBoundingBoxAscent != null) {
        var a = m.fontBoundingBoxAscent, d = m.fontBoundingBoxDescent;
        r = ((100 - (a + d)) / 2 + a) / 100;
      }
    } catch (e) { /* keep fallback */ }
    return (ratioCache[font] = r);
  }

  function layout() {
    W = window.innerWidth; H = window.innerHeight;
    var extra = Math.min(250, Math.max(0, (W / H - 1.6) * 400));
    u = Math.max(W / (1440 + extra), H / 960);
    fx = (W - 1440 * u) / 2;
    fy = Math.min(0, Math.max(H - 960 * u, H - 900 * u, -90 * u));
    halfVis = W / (2 * u);
    small = W < 820 || W / H < 1.05;
    root.style.setProperty("--u", u + "px");
    root.style.setProperty("--r", Math.min(320 * u, 0.45 * Math.min(W, 1.2 * H)) + "px");
    frame.style.transform = "translate3d(" + fx + "px," + fy + "px,0)";

    var nu = clamp(u, 0.62, 1.6);
    root.style.setProperty("--nu", nu);
    if (!small) {
      var fs = 19.2 * nu, br = baseRatio("italic 200 100px Montserrat");
      var baselineY = Math.max(fy + 54.1 * u, 16 + fs * br);
      navLinks.forEach(function (a) {
        a.style.fontSize = fs + "px";
        a.style.left = (fx + parseFloat(a.dataset.x) * u) + "px";
        a.style.top = (baselineY - fs * br) + "px";
      });
    } else {
      var size = clamp(W / 30, 11.5, 15);
      var widths = navLinks.map(function (a) { a.style.fontSize = size + "px"; a.style.left = "0px"; return a.getBoundingClientRect().width; });
      var total = widths.reduce(function (s, w) { return s + w; }, 0);
      var gap = clamp((W - 24 - total) / 5, 6, 26);
      var x = (W - total - 5 * gap) / 2;
      navLinks.forEach(function (a, i) { a.style.left = x + "px"; a.style.top = "22px"; x += widths[i] + gap; });
    }
    var qfs = Math.max(H < 420 ? 28 : 34, 50 * u);
    mono.style.fontSize = qfs + "px";
    mono.style.left = (fx + 725 * u) + "px";
    mono.style.top = Math.min(fy + 791 * u + 0.56 * qfs - baseRatio("400 100px Italianno") * qfs, H - qfs - 18) + "px";
    render();
  }

  function render() {
    lit.style.setProperty("--mx", ((pos.x + 400) * u) + "px");
    lit.style.setProperty("--my", (pos.y * u) + "px");
    layers.forEach(function (el) {
      var shift = 0;
      if (!reduce.matches) {
        var k = parseFloat(el.dataset.k);
        var key = el.classList.contains("sky") ? "sky" : el.classList.contains("arcade") ? "arcade" : "statue";
        var lim = Math.max(0, HALF_W[key] - halfVis);
        shift = clamp(k * par, -lim, lim);
      }
      el.style.setProperty("--tx", (shift * u).toFixed(2) + "px");
    });
  }

  function toFrame(e) { target.x = (e.clientX - fx) / u; target.y = (e.clientY - fy) / u; }
  function onPointer(e) {
    toFrame(e);
    if (e.pointerType === "mouse") root.classList.add("has-pointer");
    orb.style.transform = "translate3d(" + e.clientX + "px," + e.clientY + "px,0)";
  }
  window.addEventListener("pointermove", onPointer, { passive: true });
  window.addEventListener("pointerdown", onPointer, { passive: true });
  document.addEventListener("pointerleave", function () { root.classList.remove("has-pointer"); });
  document.addEventListener("mouseleave", function () { root.classList.remove("has-pointer"); });

  var last = performance.now();
  function tick(now) {
    var dt = Math.min(0.05, (now - last) / 1000); last = now;
    var k = reduce.matches ? 1 : 1 - Math.exp(-dt / 0.13);
    pos.x += (target.x - pos.x) * k; pos.y += (target.y - pos.y) * k;
    if (reduce.matches) par = 0;
    else { var kp = 1 - Math.exp(-dt / 0.18); par += ((pos.x - 720) - par) * kp; }
    render();
    requestAnimationFrame(tick);
  }

  // fade the frame in once every scene image has loaded (or failed), with a failsafe
  var imgs = Array.prototype.slice.call(stage.querySelectorAll("img")), pending = imgs.length, done = false;
  function ready() { if (!done) { done = true; root.classList.add("ready"); } }
  imgs.forEach(function (im) {
    if (im.complete) { pending--; }
    else { var f = function () { if (--pending <= 0) ready(); }; im.addEventListener("load", f, { once: true }); im.addEventListener("error", f, { once: true }); }
  });
  if (pending <= 0) ready();
  setTimeout(ready, 2500);

  window.addEventListener("resize", layout);
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(layout);
  layout();
  requestAnimationFrame(tick);
  window.__scene = { layout: layout, state: function () { return { u: u, fx: fx, fy: fy, par: par, pos: pos, shifts: layers.map(function (l) { return l.style.getPropertyValue("--tx"); }) }; } };
})();
