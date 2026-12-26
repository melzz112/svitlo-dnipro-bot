"use strict";
/* Рух і світло: польоти предметів, іскри, монети, зорі, сніг і вогники міста. Малюнки — art/*.webp, їх готує scripts/art. */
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
      oc.globalCompositeOperation = "source-over"; oc.globalAlpha = .2 * (1 - q); oc.fillStyle = "#dbe7f5";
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

  // ---------- зорі, сніг і вогники за столом ----------
  const kyiv = new Intl.DateTimeFormat("en-US", {timeZone: "Europe/Kyiv", month: "numeric", day: "numeric"}).formatToParts(new Date());
  const [month, day] = ["month", "day"].map(k => +kyiv.find(p => p.type === k).value);
  const fest = month === 12 || month === 1 && day <= 7;  // сніг, ялинка й гірлянди — грудень і по 7 січня; саме місто лишається
  document.body.classList.toggle("fest", fest);
  const back = document.getElementById("flame"), bc = back.getContext("2d"), shore = document.getElementById("shore");
  const glow = (() => {
    const c = document.createElement("canvas"); c.width = c.height = 64;
    const x = c.getContext("2d"), g = x.createRadialGradient(32, 32, 0, 32, 32, 32);
    g.addColorStop(0, "rgba(255,226,170,1)"); g.addColorStop(.18, "rgba(255,190,100,.6)"); g.addColorStop(.5, "rgba(255,160,70,.16)"); g.addColorStop(1, "rgba(255,140,50,0)");
    x.fillStyle = g; x.fillRect(0, 0, 64, 64);
    return c;
  })();
  const stars = [...Array(30)].map(() => ({x: Math.random(), y: Math.random() * .62, r: rnd(.4, 1.1), p: rnd(0, 6)}));
  const snow = fest ? [...Array(56)].map(() => ({x: Math.random(), y: Math.random(), z: rnd(.35, 1), p: rnd(0, 6)})) : [];
  // вогники моста — як у scripts/art/city.py, решта — на ялинці; усе в пікселях смуги завширшки 390 від берега
  const LIGHTS = fest ? [...[...Array(20)].map((_, k) => [9.75 + k * 19.5, 11 + 3 * Math.sin(k * Math.PI / 2.5), 1]), [224, -112, 3], [218, -78, 1], [231, -64, 1], [213, -46, 1], [237, -38, 1], [224, -26, 1], [205, -16, 1], [241, -14, 1]] : [];
  let dusk = true, mode = "", lastBg = 0, hz = 0, wide = 0, looked = -1e4;
  function town(t) {
    requestAnimationFrame(town);
    if (document.hidden || document.body.dataset.scene === "dnipro" || t - lastBg < (calm ? 1000 : 33) && lastBg) return;
    const dt = Math.min(.1, (t - lastBg) / 1000), s = t / 1000;
    lastBg = t;
    if (t - looked > 400) { looked = t; hz = shore.offsetHeight; wide = shore.offsetWidth; }
    const W = innerWidth, H = innerHeight, k = wide / 390;
    fit(back, W, H);
    bc.clearRect(0, 0, W, H);
    bc.fillStyle = "#dce8f7";
    for (const q of stars) {
      bc.globalAlpha = (dusk ? .62 : .3) * (.7 + .3 * Math.sin(s * .9 + q.p));
      bc.beginPath(); bc.arc(q.x * W, q.y * hz, q.r, 0, 7); bc.fill();
    }
    bc.globalCompositeOperation = "lighter";
    const lobby = !document.body.dataset.scene;
    if (mode !== "off") LIGHTS.forEach(([x, y, z], i) => {
      if (lobby && y > 0) return;  // у лобі гірлянда висить над вікнами, а не на мосту
      const q = mode === "chase" ? Math.max(.1, Math.cos(s * 5 - i * .75)) : mode === "party" ? (Math.sin(s * 9 + i * 3.1) > 0 ? 1 : .15) : .5 + .4 * Math.sin(s * (.7 + i % 5 * .13) + i * 2.4);
      const r = k * z * (6 + 5 * q);
      bc.globalAlpha = q * .9;
      bc.drawImage(glow, W / 2 + (x - 195) * k - r, hz + y * k - r, 2 * r, 2 * r);
    });
    bc.globalCompositeOperation = "source-over"; bc.fillStyle = "#f0f6ff";
    for (const f of snow) {
      f.y += dt * .045 * f.z; f.x += Math.sin(s * .6 + f.p) * dt * .01;
      if (f.y > 1.01) { f.y = -.01; f.x = Math.random(); }
      bc.globalAlpha = .15 + .5 * f.z;
      bc.beginPath(); bc.arc(f.x * W, f.y * H, 1.8 * f.z, 0, 7); bc.fill();
    }
    bc.globalAlpha = 1;
  }
  requestAnimationFrame(town);
  const garland = m => { mode = m; document.body.dataset.lights = m; };

  return {
    calm, wait, put, fly, now, pulse, shake, count, img, load, sparks, dust, coins, party, rnd,
    light(dark) { dusk = dark; },
    blow() { garland("off"); },  // програш: вогники гаснуть
    garland, fest, month,
    mid(el) { const b = el.getBoundingClientRect(); return {x: b.left + b.width / 2, y: b.top + b.height / 2}; },
  };
})();
