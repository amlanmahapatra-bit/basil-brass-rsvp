/* Home: wires, 3D hand (WebGL chroma key), parallax, card tilt, about reveal, live numbers. No libraries. */
(function () {
  "use strict";
  var root = document.documentElement;
  var reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  function clamp(v, a, b) { return Math.min(b, Math.max(a, v)); }
  function remPx() { return parseFloat(getComputedStyle(root).fontSize) || 10; }
  var VIDEO = "https://d8j0ntlcm91z4.cloudfront.net/user_38xzZboKViGWJOttwIXH07lWA1P/hf_20261201_070502_bacae70d-69f5-465a-a251-724e51cef5d2.mp4";
  var STILL = "https://images.higgs.ai/?default=1&output=webp&url=https%3A%2F%2Fd8j0ntlcm91z4.cloudfront.net%2Fuser_38xzZboKViGWJOttwIXH07lWA1P%2Fhf_20261201_070316_b451f241-844e-4014-9990-8d306472fdfd.png&w=900&q=90";

  /* ---------------------------------------------------------------- wires */
  var NS = "http://www.w3.org/2000/svg";
  var WIRES = [
    [[0, 262], [140, 262], [140, 444], [296, 444]],
    [[0, 318], [296, 318], [296, 860]],
    [[0, 500], [86, 500], [86, 452], [1136, 452]],
    [[0, 556], [114, 556], [114, 510], [1300, 510], [1300, 564], [1432, 564]],
    [[0, 618], [120, 618]],
    [[140, 606], [140, 556], [1280, 556], [1280, 622], [1432, 622]],
    [[1432, 262], [1290, 262], [1290, 444], [1136, 444]],
    [[1432, 318], [1136, 318], [1136, 860]],
    [[1340, 452], [1340, 500], [1432, 500]]
  ];
  var PULSES = [[2, 7, -1.2], [3, 8, -3.4], [5, 9, -5.1], [0, 11, -7.7]];   // [wire index, seconds, delay]
  function rounded(pts, r) {
    var d = "M" + pts[0][0] + " " + pts[0][1];
    for (var i = 1; i < pts.length - 1; i++) {
      var p0 = pts[i - 1], p1 = pts[i], p2 = pts[i + 1];
      var l1 = Math.hypot(p1[0] - p0[0], p1[1] - p0[1]), l2 = Math.hypot(p2[0] - p1[0], p2[1] - p1[1]);
      var rr = Math.min(r, l1 / 2, l2 / 2);
      var a = [p1[0] - (p1[0] - p0[0]) / l1 * rr, p1[1] - (p1[1] - p0[1]) / l1 * rr];
      var b = [p1[0] + (p2[0] - p1[0]) / l2 * rr, p1[1] + (p2[1] - p1[1]) / l2 * rr];
      d += " L" + a[0] + " " + a[1] + " Q" + p1[0] + " " + p1[1] + " " + b[0] + " " + b[1];
    }
    var last = pts[pts.length - 1];
    return d + " L" + last[0] + " " + last[1];
  }
  (function buildWires() {
    var svg = $("#wires");
    if (!svg) return;
    var paths = WIRES.map(function (pts) {
      var p = document.createElementNS(NS, "path"); p.setAttribute("d", rounded(pts, 16)); svg.appendChild(p); return p;
    });
    PULSES.forEach(function (c) {
      var base = paths[c[0]], len = base.getTotalLength();
      var p = document.createElementNS(NS, "path");
      p.setAttribute("d", base.getAttribute("d")); p.setAttribute("class", "pulse");
      p.style.strokeDasharray = "60 " + (len + 60);
      p.style.setProperty("--end", (-len) + "px"); p.style.setProperty("--dur", c[1] + "s"); p.style.setProperty("--delay", c[2] + "s");
      svg.appendChild(p);
    });
  })();

  /* ---------------------------------------------------------------- hand */
  var canvas = $("#hand"), CW = 660, CH = 880;
  var hand = { mode: "init", frames: [], dur: 5.04, ended: false, pose: 0.36, playing: false, drawn: "" };
  var gl = null, prog = null, stillTex = null, stillReady = false, work = document.createElement("canvas");
  work.width = CW; work.height = CH;
  var wctx = work.getContext("2d", { willReadFrequently: false });

  function initGL() {
    try { gl = canvas.getContext("webgl", { premultipliedAlpha: true, alpha: true, antialias: false, preserveDrawingBuffer: true }); } catch (e) { gl = null; }
    if (!gl) return false;
    function sh(type, src) { var s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); return s; }
    var vs = sh(gl.VERTEX_SHADER, "attribute vec2 p;varying vec2 uv;void main(){uv=vec2(p.x*.5+.5,p.y*.5+.5);gl_Position=vec4(p,0.,1.);}");
    var fs = sh(gl.FRAGMENT_SHADER,
      "precision mediump float;uniform sampler2D tex;varying vec2 uv;" +
      "void main(){vec4 c=texture2D(tex,uv);float m=max(c.r,c.b);float d=c.g-m;" +
      "float a=1.0-smoothstep(0.10,0.38,d);float sp=smoothstep(0.05,0.16,d);" +
      "float g=mix(c.g,min(c.g,0.96*m),sp);gl_FragColor=vec4(vec3(c.r,g,c.b)*a,a);}");
    prog = gl.createProgram(); gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return false;
    gl.useProgram(prog);
    var buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    var loc = gl.getAttribLocation(prog, "p"); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.clearColor(0, 0, 0, 0);
    return true;
  }
  function makeTex(src) {
    var t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, src);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return t;
  }
  function coverDraw(el, w, h) {
    var s = Math.max(CW / w, CH / h), dw = w * s, dh = h * s;
    wctx.clearRect(0, 0, CW, CH); wctx.drawImage(el, (CW - dw) / 2, (CH - dh) / 2, dw, dh);
  }
  function drawTex(tex) {
    gl.viewport(0, 0, CW, CH); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.bindTexture(gl.TEXTURE_2D, tex); gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }
  function fail(why) { hand.mode = "unavailable:" + why; canvas.style.visibility = "hidden"; }

  function loadStill() {
    var img = new Image(); img.crossOrigin = "anonymous";
    img.onload = function () {
      try { coverDraw(img, img.naturalWidth, img.naturalHeight); stillTex = makeTex(work); stillReady = true; hand.mode = hand.mode === "init" ? "still" : hand.mode; hand.drawn = ""; }
      catch (e) { fail("still"); }
    };
    img.onerror = function () { fail("still-load"); };
    img.src = STILL;
  }

  function startClip() {
    var v = document.createElement("video");
    v.muted = true; v.playsInline = true; v.preload = "auto"; v.crossOrigin = "anonymous"; v.setAttribute("muted", ""); v.setAttribute("playsinline", "");
    v.src = VIDEO; hand.video = v;
    var last = -1;
    function capture(t) {
      if (hand.frames.length >= 70) return;
      if (last >= 0 && t - last < 0.068 && !hand.ended) return;
      try { coverDraw(v, v.videoWidth, v.videoHeight); hand.frames.push({ t: t, tex: makeTex(work) }); last = t; hand.drawn = ""; }
      catch (e) { hand.frames.length = 0; fail("video-cors"); }
    }
    function loop(now, meta) {
      if (hand.mode.indexOf("unavailable") === 0) return;
      capture(meta && meta.mediaTime != null ? meta.mediaTime : v.currentTime);
      if (!v.ended) v.requestVideoFrameCallback(loop);
    }
    function poll() { if (v.ended || hand.mode.indexOf("unavailable") === 0) return; capture(v.currentTime); requestAnimationFrame(poll); }
    v.addEventListener("loadedmetadata", function () { if (isFinite(v.duration) && v.duration > 1) hand.dur = v.duration; });
    v.addEventListener("ended", function () { hand.ended = true; hand.mode = "cached"; try { capture(hand.dur); } catch (e) { /* ignore */ } });
    function go() {
      var p = v.play(); hand.playing = true;
      if (p && p.catch) p.catch(function () { hand.playing = false; window.addEventListener("pointerdown", function once() { window.removeEventListener("pointerdown", once); go(); }); });
      if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(loop); else requestAnimationFrame(poll);
      hand.mode = "caching";
    }
    v.addEventListener("canplay", function once() { v.removeEventListener("canplay", once); go(); });
    v.load();
  }

  if (canvas) {
    if (initGL()) { loadStill(); if (!reduce && !(navigator.connection && navigator.connection.saveData)) startClip(); }
    else fail("webgl");
  }

  /* ---------------------------------------------------------------- pointer + motion */
  var raw = { x: 0.5, y: 0.5 }, sm = { x: 0.5, y: 0.5 }, lastMove = -1e9, hasMoved = false, inside = true, pose = 0.36;
  window.addEventListener("pointermove", function (e) {
    raw.x = e.clientX / window.innerWidth; raw.y = e.clientY / window.innerHeight; lastMove = performance.now(); hasMoved = true; inside = true;
    var br = $("#bronze"); if (br) br.style.setProperty("--sx", (20 + 60 * raw.x) + "%");
  }, { passive: true });
  document.addEventListener("mouseleave", function () { inside = false; });
  document.addEventListener("pointerleave", function () { inside = false; });
  document.addEventListener("mouseenter", function () { inside = true; });

  var layers = $$(".layer[data-d]"), wrap = $("#handwrap"), node = $("#node"), cards = $$(".fcard"), cardRects = [];
  var small = window.matchMedia("(max-width:760px)");
  function measureCards() { cardRects = cards.map(function (c) { var t = c.style.transform; c.style.transform = ""; var r = c.getBoundingClientRect(); c.style.transform = t; return r; }); }
  window.addEventListener("resize", measureCards); measureCards();

  function poseFor(x) {
    var xd = clamp(0.5 + (x - 0.5) * 1.12, 0, 1);
    return xd < 0.5 ? 0.36 * (xd / 0.5) : 0.36 + 0.64 * ((xd - 0.5) / 0.5);
  }
  function pickFrame(p) {
    var fr = hand.frames; if (!fr.length) return null;
    var t = p * hand.dur, best = 0, bd = 1e9;
    for (var i = 0; i < fr.length; i++) { var d = Math.abs(fr[i].t - t); if (d < bd) { bd = d; best = i; } }
    return fr[best];
  }
  var lastT = performance.now();
  function frame(now) {
    requestAnimationFrame(frame);
    var dt = Math.min(0.05, (now - lastT) / 1000); lastT = now;
    if (root.classList.contains("route-app")) return;                       // nothing to animate while an app screen is open
    var tsec = now / 1000;
    var idle = !hasMoved || now - lastMove > 4000 || !inside;
    var vx = idle ? 0.5 + 0.34 * Math.sin(tsec * 0.7) : raw.x, vy = idle ? 0.5 + 0.2 * Math.sin(tsec * 0.45) : raw.y;
    var k = 1 - Math.exp(-(idle ? 2.2 : 7) * dt);
    sm.x += (vx - sm.x) * k; sm.y += (vy - sm.y) * k;
    var ox = sm.x - 0.5, oy = sm.y - 0.5, rem = remPx(), mob = small.matches;
    // parallax layers
    for (var i = 0; i < layers.length; i++) {
      var d = parseFloat(layers[i].dataset.d);
      layers[i].style.transform = mob ? "" : "translate3d(" + (-ox * d * 1.6 * rem).toFixed(2) + "px," + (-oy * d * 1.2 * rem).toFixed(2) + "px,0)";
    }
    if (node && !mob) node.style.transform = "translate3d(" + (-ox * 1.9 * 1.6 * rem).toFixed(2) + "px," + (-oy * 1.9 * 1.2 * rem).toFixed(2) + "px,2rem) rotateY(" + (ox * 2 * 17).toFixed(2) + "deg) rotateX(" + (-oy * 2 * 15).toFixed(2) + "deg)";
    // hand wrapper moves in space
    if (wrap) wrap.style.transform = "translate3d(" + (ox * 2 * 0.8 * rem).toFixed(2) + "px," + (oy * 2 * 0.4 * rem).toFixed(2) + "px,0) rotateX(" + (-oy * 2 * 3.5).toFixed(2) + "deg) rotateZ(" + (ox * 2 * 1.1).toFixed(2) + "deg)";
    // the hand turns to look at the cursor
    pose += (poseFor(sm.x) - pose) * (1 - Math.exp(-9 * dt)); hand.pose = pose;
    if (gl && hand.mode.indexOf("unavailable") !== 0) {
      var f = pickFrame(pose), key = f ? "f" + f.t.toFixed(3) : (stillReady ? "still" : "");
      if (key && key !== hand.drawn) { drawTex(f ? f.tex : stillTex); hand.drawn = key; }
    }
    // cards tilt toward the cursor
    if (!mob) {
      var vw = window.innerWidth, vh = window.innerHeight, mx = sm.x * vw, my = sm.y * vh;
      for (var c = 0; c < cards.length; c++) {
        var r = cardRects[c]; if (!r) continue;
        var cx = r.left + r.width / 2, cy = r.top + r.height / 2;
        var ex = clamp((mx - cx) / vw, -1, 1), ey = clamp((my - cy) / vh, -1, 1);
        cards[c].style.transform = "translate3d(" + (ox * 2 * 0.6 * rem).toFixed(2) + "px," + (oy * 2 * 0.6 * rem).toFixed(2) + "px,0) rotateY(" + (ex * 22).toFixed(2) + "deg) rotateX(" + (-ey * 18).toFixed(2) + "deg)";
        cards[c].style.setProperty("--gx", clamp((mx - r.left) / r.width * 100, 0, 100) + "%");
        cards[c].style.setProperty("--gy", clamp((my - r.top) / r.height * 100, 0, 100) + "%");
      }
    } else cards.forEach(function (c) { c.style.transform = ""; });
    // about reveal
    revealWords();
  }
  if (reduce) { if (gl) { (function waitStill() { if (stillReady) drawTex(stillTex); else setTimeout(waitStill, 60); })(); } }
  else requestAnimationFrame(frame);

  /* ---------------------------------------------------------------- menu */
  var mbtn = $("#menuBtn"), menu = $("#menu");
  function setMenu(open) { menu.classList.toggle("open", open); mbtn.setAttribute("aria-expanded", open ? "true" : "false"); mbtn.setAttribute("aria-label", open ? "Close menu" : "Open menu"); }
  mbtn.addEventListener("click", function (e) { e.stopPropagation(); setMenu(!menu.classList.contains("open")); });
  document.addEventListener("click", function (e) { if (!e.target.closest(".navwrap")) setMenu(false); else if (e.target.closest(".menu a")) setMenu(false); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") setMenu(false); });
  var how = $("#howBtn");
  if (how) how.addEventListener("click", function (e) { e.preventDefault(); $("#about").scrollIntoView({ behavior: reduce ? "auto" : "smooth" }); });

  /* ---------------------------------------------------------------- about: word reveal + counters */
  var stmt = $("#statement"), words = [];
  (function splitWords() {
    if (!stmt) return;
    var nodes = Array.prototype.slice.call(stmt.childNodes);
    stmt.textContent = "";
    nodes.forEach(function (n) {
      if (n.nodeType === 3) {
        n.textContent.split(/(\s+)/).forEach(function (part) {
          if (!part) return;
          if (/^\s+$/.test(part)) { stmt.appendChild(document.createTextNode(" ")); return; }
          var s = document.createElement("span"); s.className = "sw"; s.textContent = part; stmt.appendChild(s); words.push(s);
        });
      } else { n.classList.add("sw"); stmt.appendChild(n); words.push(n); }
    });
  })();
  function revealWords() {
    if (!stmt || !words.length) return;
    var top = stmt.getBoundingClientRect().top, vh = window.innerHeight;
    var p = clamp((vh * 0.95 - top) / (vh * 0.75), 0, 1), n = Math.round(p * words.length);
    for (var i = 0; i < words.length; i++) words[i].classList.toggle("on", i < n);
  }
  if (reduce) { words.forEach(function (w) { w.classList.add("on"); }); }
  window.addEventListener("scroll", revealWords, { passive: true });

  var statsEl = $("#stats"), counted = false, totals = null;
  function countUp() {
    if (counted || !totals || !statsEl) return; counted = true;
    var t0 = performance.now();
    $$("[data-count]", statsEl).forEach(function (el) {
      var target = totals[el.dataset.count] || 0;
      (function step(now) {
        var p = reduce ? 1 : clamp((now - t0) / 1400, 0, 1), e = 1 - Math.pow(1 - p, 3);
        el.textContent = Math.round(target * e).toLocaleString("en-IN");
        if (p < 1) requestAnimationFrame(step);
      })(t0);
    });
  }
  var visible = false;
  if (statsEl && "IntersectionObserver" in window) {
    new IntersectionObserver(function (es) { es.forEach(function (e) { if (e.isIntersecting) { visible = true; countUp(); } }); }, { threshold: 0.4 }).observe(statsEl);
  } else { visible = true; }

  /* ---------------------------------------------------------------- live numbers (real data only) */
  function fmtIST(iso) { return iso ? new Date(iso).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: true }) + " IST" : "—"; }
  function setCard(card, f) {
    Object.keys(f.text).forEach(function (k) { var el = card.querySelector('[data-f="' + k + '"]'); if (el) el.textContent = f.text[k]; });
    var arc = card.querySelector(".arc"); if (arc) setTimeout(function () { arc.setAttribute("stroke-dasharray", clamp(f.pct, 0, 100).toFixed(1) + " " + (100 - clamp(f.pct, 0, 100)).toFixed(1)); }, 60);
  }
  function fillHome() {
    var tok = null; try { tok = sessionStorage.getItem("bb_token"); } catch (e) { /* ignore */ }
    fetch("/api/dashboard", { headers: tok ? { Authorization: "Bearer " + tok } : {} }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      if (!d) return;
      totals = { events: d.total_events, guests: d.total_guests, headcount: d.confirmed_attendance };
      if (visible) { counted = false; countUp(); }
      var ev = d.events && d.events[0], c1 = $("#card1"), c2 = $("#card2");
      if (!ev) {
        setCard(c1, { pct: 0, text: { date: "Create an event to see live numbers", amount: "0", badge: "0%", badgesub: "of capacity", l1: "0", l2: "0", l3: "0" } });
        setCard(c2, { pct: 0, text: { date: "Create an event to see live numbers", amount: "0", badge: "0%", badgesub: "replied", l1: "0", l2: "0", l3: "0" } });
        return;
      }
      var k = ev.counts, cap = ev.venue_capacity || 1, date = ev.name + " · " + (ev.status === "ACTIVE" ? "closes " : "closed ") + fmtIST(ev.closes_at);
      var pct1 = 100 * k.headcount / cap, replied = k.invited - k.pending - k.no_reply + k.no_reply * 0, pct2 = k.invited ? 100 * (k.invited - k.pending) / k.invited : 0;
      setCard(c1, { pct: pct1, text: { date: date, amount: String(k.headcount), badge: Math.round(pct1) + "%", badgesub: "of " + cap + " seats", l1: String(k.attending_guests), l2: String(k.plus_ones), l3: String(Math.max(0, k.seats_left)) } });
      setCard(c2, { pct: pct2, text: { date: date, amount: (k.invited - k.pending) + " / " + k.invited, badge: Math.round(pct2) + "%", badgesub: "replied", l1: String(k.attending_guests), l2: String(k.declined), l3: String(k.pending) } });
    }).catch(function () { /* keep zeros */ });
  }
  fillHome();
  window.__home = { refresh: fillHome, remeasure: measureCards,
    state: function () { return { mode: hand.mode, cached: hand.frames.length, ended: hand.ended, pose: pose, dur: hand.dur, still: stillReady, gl: !!gl, idle: !hasMoved || performance.now() - lastMove > 4000 || !inside }; },
    canvasHasPixels: function () { try { var c = document.createElement("canvas"); c.width = 66; c.height = 88; var x = c.getContext("2d"); x.drawImage(canvas, 0, 0, 66, 88); var d = x.getImageData(0, 0, 66, 88).data, n = 0; for (var i = 3; i < d.length; i += 4) if (d[i] > 20) n++; return n; } catch (e) { return -1; } } };
})();
