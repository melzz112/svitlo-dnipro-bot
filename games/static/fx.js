"use strict";
/* Рух і світло: польоти предметів, іскри, монети, свічка й гірлянда на столі. Малюнки — art/*.webp, рендери зі scripts/art. */
const Fx = (() => {
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const wait = ms => new Promise(f => setTimeout(f, calm ? Math.min(ms, 60) : ms));
  const lerp = (a, b, t) => a + (b - a) * t;
  const EASE = {out: t => 1 - (1 - t) ** 3, io: t => t < .5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2, line: t => t, back: t => 1 + 2.2 * (t - 1) ** 3 + 1.2 * (t - 1) ** 2};
  const css = p => `translate3d(${p.x.toFixed(2)}px,${p.y.toFixed(2)}px,0) rotate(${(p.r || 0).toFixed(2)}deg) scale(${(p.s == null ? 1 : p.s).toFixed(4)})`;

  function at(f, t) {  // де предмет у частці t польоту
    const q = EASE[f.ease](t), up = Math.sin(Math.PI * t);
    return {x: lerp(f.a.x, f.b.x, q), y: lerp(f.a.y, f.b.y, q) - f.arc * up, r: lerp(f.a.r || 0, f.b.r || 0, q), s: lerp(f.a.s, f.b.s, q) * (1 + f.lift * up), up};
  }
  const now = el => {
    const f = el._fly;
    if (!f) return el._pose;
    const t = (performance.now() - f.start) / f.ms;
    return t <= 0 ? f.a : t >= 1 ? f.b : at(f, t);
  };
  function put(el, p) {
    el._pose = {s: 1, r: 0, ...p}; el._fly = null;
    el.getAnimations().forEach(a => a.id === "fly" && a.cancel());
    el.style.transform = css(el._pose);
  }

  /* Політ із дугою: предмет підіймається, тінь відстає. Перехоплюється з будь-якого місця. */
  function fly(el, to, {ms = 380, delay = 0, lift = .1, arc = 0, ease = "out"} = {}) {
    const b = {s: 1, r: 0, ...to}, a = {s: 1, r: 0, ...(el._pose ? now(el) : b)};
    const same = Math.abs(a.x - b.x) + Math.abs(a.y - b.y) < .5 && Math.abs(a.r - b.r) < .2 && Math.abs(a.s - b.s) < .005;
    if (same || calm || document.hidden || !el.animate) { put(el, b); return wait(same ? 0 : 30); }
    const f = {a, b, ms, lift, arc, ease, start: performance.now() + delay};
    const n = 14, body = [], shade = [];
    for (let i = 0; i <= n; i++) {
      const p = at(f, i / n);
      body.push({transform: css(p)});
      shade.push({transform: `translate(${4 * p.up * (1 + arc / 24)}px,${(10 + arc * .5) * p.up}px) scale(${1 + .06 * p.up})`, opacity: 1 - .35 * p.up});
    }
    el.getAnimations().forEach(x => x.id === "fly" && x.cancel());
    el._pose = b; el._fly = f;
    el.style.transform = css(b);
    const an = el.animate(body, {duration: ms, delay, fill: "backwards", id: "fly"});
    const sh = el.querySelector(":scope > .sh");
    if (sh) sh.animate(shade, {duration: ms, delay});
    // таймер — на випадок, коли телефон призупинив малювання: партія не має чекати анімації
    return new Promise(done => { const end = () => { if (el._fly === f) el._fly = null; done(); }; an.onfinish = end; an.oncancel = done; setTimeout(end, ms + delay + 120); });
  }

  const pulse = (el, frames, ms, opt) => el && el.animate && !calm ? el.animate(frames, {duration: ms, ...opt}) : null;
  const shake = (el, k = 4) => pulse(el, [0, k, -k * .7, k * .4, -k * .2, 0].map((x, i) => ({transform: `translate(${x * .5}px,${i % 2 ? x : -x}px)`})), 260);

  function count(el, to, ms = 700) {  // число докручується
    const from = el._n == null ? to : el._n;
    el._n = to;
    cancelAnimationFrame(el._raf);
    const show = v => { el.textContent = String(Math.round(v)).replace(/\B(?=(\d{3})+$)/g, "\u00A0") + "\u00A0₴"; };
    if (from === to || calm || document.hidden) return show(to);
    const t0 = performance.now(), step = t => {
      const q = Math.min(1, (t - t0) / ms);
      show(lerp(from, to, EASE.out(q)));
      if (q < 1) el._raf = requestAnimationFrame(step);
    };
    el._raf = requestAnimationFrame(step);
  }

  // ---------- малюнки ----------
  const cache = {};
  function img(name) {
    if (!cache[name]) { const i = cache[name] = new Image(); i.src = `art/${name}.webp`; i.ready = i.decode ? i.decode().catch(() => {}) : Promise.resolve(); }
    return cache[name];
  }
  const load = names => Promise.race([Promise.all(names.map(n => img(n).ready)), new Promise(f => setTimeout(f, 2500))]);

  // ---------- іскри, порох, монети — полотно поверх усього ----------
  const over = document.getElementById("over"), oc = over.getContext("2d");
  let bits = [], running = false, last = 0;
  const dpr = () => Math.min(2, devicePixelRatio || 1);
  function fit(c, w, h) {
    const k = dpr();
    if (c.width !== Math.round(w * k) || c.height !== Math.round(h * k)) { c.width = Math.round(w * k); c.height = Math.round(h * k); c.style.width = w + "px"; c.style.height = h + "px"; }
    c.getContext("2d").setTransform(k, 0, 0, k, 0, 0);
  }
  function add(list) {
    if (calm || document.hidden) return;
    bits.push(...list);
    if (!running) { running = true; last = performance.now(); requestAnimationFrame(tick); }
  }
  function tick(t) {
    const dt = Math.min(.05, (t - last) / 1000);
    last = t;
    fit(over, innerWidth, innerHeight);
    oc.clearRect(0, 0, innerWidth, innerHeight);
    bits = bits.filter(b => (b.t += dt) < b.life);
    for (const b of bits) if (b.t > 0) DRAW[b.k](b, dt);
    oc.globalAlpha = 1; oc.globalCompositeOperation = "source-over";
    if (bits.length) requestAnimationFrame(tick);
    else { running = false; oc.clearRect(0, 0, innerWidth, innerHeight); }
  }
  const DRAW = {
    spark(b, dt) {
      b.vy += b.g * dt; b.vx *= 1 - 1.6 * dt; b.vy *= 1 - 1.2 * dt;
      b.x += b.vx * dt; b.y += b.vy * dt;
      oc.globalCompositeOperation = "lighter"; oc.globalAlpha = Math.min(1, (1 - b.t / b.life) * 1.6);
      oc.strokeStyle = b.c; oc.lineWidth = b.r; oc.lineCap = "round";
      oc.beginPath(); oc.moveTo(b.x, b.y); oc.lineTo(b.x - b.vx * .03, b.y - b.vy * .03); oc.stroke();
    },
    dust(b, dt) {
      b.x += b.vx * dt; b.y += b.vy * dt; b.vx *= 1 - 3 * dt; b.vy *= 1 - 3 * dt;
      const q = b.t / b.life;
      oc.globalCompositeOperation = "source-over"; oc.globalAlpha = .2 * (1 - q); oc.fillStyle = "#d9c3a0";
      oc.beginPath(); oc.arc(b.x, b.y, b.r * (1 + q * 1.6), 0, 7); oc.fill();
    },
    coin(b) {
      const q = EASE.io(b.t / b.life), x = lerp(b.x, b.tx, q) + Math.sin(q * Math.PI) * b.side, y = lerp(b.y, b.ty, q) - Math.sin(q * Math.PI) * b.arc;
      const f = Math.floor((b.t * 22 + b.f) % 10), s = b.r * (1 + .35 * Math.sin(q * Math.PI)), im = img("coin");
      oc.globalCompositeOperation = "source-over"; oc.globalAlpha = q > .92 ? (1 - q) / .08 : 1;
      if (im.naturalWidth) oc.drawImage(im, f * 96, 0, 96, 96, x - s, y - s, 2 * s, 2 * s);
    },
  };
  const rnd = (a, b) => a + Math.random() * (b - a);
  const GOLD = ["#ffd98a", "#ffb347", "#fff1c9"];
  function sparks(x, y, n = 18, {v = 210, g = 420, life = .75, colors = GOLD, up = 0} = {}) {
    add([...Array(n)].map(() => { const a = rnd(0, 6.28), s = rnd(.25, 1) * v; return {k: "spark", x, y, vx: Math.cos(a) * s, vy: Math.sin(a) * s - up, g, r: rnd(1, 2.4), c: colors[Math.floor(rnd(0, colors.length))], t: 0, life: life * rnd(.6, 1.2)}; }));
  }
  function dust(x, y, w = 18, n = 9) {
    add([...Array(n)].map((_, i) => { const a = i / n * 6.28; return {k: "dust", x: x + Math.cos(a) * w * .8, y: y + Math.sin(a) * w * .45, vx: Math.cos(a) * 60, vy: Math.sin(a) * 26 - 8, r: rnd(3, 6), t: 0, life: rnd(.35, .6)}; }));
  }
  function coins(from, to, n = 6) {
    img("coin");
    add([...Array(n)].map((_, i) => ({k: "coin", x: from.x + rnd(-8, 8), y: from.y + rnd(-6, 6), tx: to.x + rnd(-8, 8), ty: to.y + rnd(-4, 4), side: rnd(-26, 26), arc: rnd(26, 70), r: 13, f: rnd(0, 10), t: -i * .055, life: rnd(.55, .7)})));
  }
  function party() {  // бенгальські вогні перемоги
    for (let i = 0; i < 7; i++) setTimeout(() => sparks(rnd(.15, .85) * innerWidth, rnd(.2, .5) * innerHeight, 34, {v: 300, g: 260, life: 1.3, colors: i % 2 ? GOLD : ["#ffffff", "#cfe4ff", "#ffd98a"]}), i * 260);
  }

  // ---------- свічка й гірлянда — полотно на столі ----------
  const back = document.getElementById("flame"), bc = back.getContext("2d");
  // місця лампочок у частках ширини тла, їх рахує scripts/art/table.py
  const BULBS = [[.0116, .0882], [.0975, .0688], [.1764, .1095], [.2574, .119], [.3674, .0836], [.4494, .0792], [.5126, .1259], [.5634, .1353], [.6379, .1755], [.728, .2291], [.7502, .1954], [.8143, .1406], [.8454, .084], [.9323, .113],
    [.9948, .1391], [.9267, .2285], [.9078, .2918], [.8939, .3412], [.9636, .4016], [.9033, .4535], [.901, .4942], [.9254, .5735], [.9609, .6197]];
  const WICK = [.1564, .2025];
  const glow = (() => {
    const c = document.createElement("canvas"); c.width = c.height = 64;
    const x = c.getContext("2d"), g = x.createRadialGradient(32, 32, 0, 32, 32, 32);
    g.addColorStop(0, "rgba(255,226,170,1)"); g.addColorStop(.18, "rgba(255,176,84,.62)"); g.addColorStop(.5, "rgba(255,130,40,.16)"); g.addColorStop(1, "rgba(255,110,20,0)");
    x.fillStyle = g; x.fillRect(0, 0, 64, 64);
    return c;
  })();
  let burning = true, power = 1, mode = "", smoke = [], lastBg = 0, puff = 0;
  function table(t) {
    requestAnimationFrame(table);
    if (document.hidden || t - lastBg < 33 && lastBg) return;
    const dt = Math.min(.1, (t - lastBg) / 1000);
    lastBg = t;
    const s = t / 1000, k = Math.max(innerWidth, innerHeight * 900 / 1950), ox = (innerWidth - k) / 2, h = Math.min(innerHeight, k * .72);
    fit(back, innerWidth, h);
    bc.clearRect(0, 0, innerWidth, h);
    bc.globalCompositeOperation = "lighter";
    BULBS.forEach(([x, y], i) => {
      const slow = .62 + .38 * Math.sin(s * (.7 + i % 5 * .13) + i * 2.4);
      const q = mode === "chase" ? Math.max(.12, Math.cos(s * 5 - i * .75)) : mode === "party" ? (Math.sin(s * 9 + i * 3.1) > 0 ? 1 : .2) : slow;
      const r = k * (.034 + .03 * q);
      bc.globalAlpha = q * .95;
      bc.drawImage(glow, ox + x * k - r, y * k - r, 2 * r, 2 * r);
    });
    power = Math.max(0, Math.min(1, power + (burning ? dt * 2.5 : -dt * 4)));
    const wx = ox + WICK[0] * k, wy = WICK[1] * k;
    if (power > .01) flame(wx, wy, k * .072 * power, s, k);
    else if (puff > 0) {
      puff -= dt;
      if (Math.random() < .5) smoke.push({x: wx, y: wy, t: 0, d: rnd(-4, 4)});
    }
    bc.globalCompositeOperation = "source-over";
    smoke = smoke.filter(p => (p.t += dt) < 2.2);
    for (const p of smoke) {
      const q = p.t / 2.2;
      bc.globalAlpha = .16 * (1 - q); bc.fillStyle = "#cfc8c0";
      bc.beginPath(); bc.arc(p.x + Math.sin(p.t * 3 + p.d) * 7 * q + p.d * q, p.y - q * k * .17, 2 + 9 * q, 0, 7); bc.fill();
    }
    bc.globalAlpha = 1;
  }
  function flame(x, y, h, s, k) {
    const n = Math.sin(s * 7.3) * .5 + Math.sin(s * 11.9 + 1) * .3 + Math.sin(s * 23) * .2, hh = h * (1 + n * .09), w = h * .2, lean = n * h * .07 + Math.sin(s * 1.7) * h * .04;
    const halo = bc.createRadialGradient(x, y - h * .4, 0, x, y - h * .4, k * (.36 + n * .012));
    halo.addColorStop(0, `rgba(255,170,80,${.34 + n * .05})`); halo.addColorStop(.25, `rgba(255,140,50,${.13 + n * .03})`); halo.addColorStop(1, "rgba(255,120,30,0)");
    bc.globalAlpha = 1; bc.fillStyle = halo; bc.fillRect(0, 0, innerWidth, k * .72);
    const body = (ww, top, c) => {
      bc.beginPath(); bc.moveTo(x, y + h * .06);
      bc.bezierCurveTo(x + ww * 1.5, y - h * .02, x + ww * 1.05 + lean * .4, y - top * .5, x + lean, y - top);
      bc.bezierCurveTo(x - ww * 1.05 + lean * .4, y - top * .5, x - ww * 1.5, y - h * .02, x, y + h * .06);
      bc.fillStyle = c; bc.fill();
    };
    const g = bc.createLinearGradient(0, y + h * .06, 0, y - hh);
    g.addColorStop(0, "rgba(70,110,255,.75)"); g.addColorStop(.2, "rgba(255,120,30,.85)"); g.addColorStop(.55, "rgba(255,190,90,1)"); g.addColorStop(1, "rgba(255,130,30,.0)");
    body(w, hh, g);
    body(w * .55, hh * .7, "rgba(255,244,214,.9)");
  }
  requestAnimationFrame(table);

  return {
    calm, wait, put, fly, now, pulse, shake, count, img, load, sparks, dust, coins, party, rnd,
    light(dark) { if (burning && !dark) puff = 1.6; burning = dark; },
    blow() { burning = false; puff = 1.6; },
    garland(m) { mode = m; },
    mid(el) { const b = el.getBoundingClientRect(); return {x: b.left + b.width / 2, y: b.top + b.height / 2}; },
  };
})();
