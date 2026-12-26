"use strict";
/* Шашки. Дошка — 40x38 умовних одиниць, клітинка 4.4 (по вертикалі стиснута нахилом камери). */
const Checkers = (() => {
  const CELL = 4.4, TILT = .866, ART = {wm: 0, wk: 1, bm: 2, bk: 3};
  let path = [], seen = 0, wasMine = false, brd, men = new Map(), shownBoard = "", walked = 0, U = 9.75, held = null, skipClick = false;

  const flip = r => r.game.white !== r.me;  // свої завжди внизу
  const spot = (r, n) => { const k = flip(r) ? 63 - n : n; return [k % 8, k >> 3]; };
  const pose = (r, n) => { const [i, j] = spot(r, n); return {x: (20 + (i - 3.5) * CELL) * U, y: (19 + (j - 3.5) * CELL * TILT) * U}; };
  const fits = m => path.every((n, i) => m.p[i] === n);
  const kind = p => p.toLowerCase() + (p === p.toUpperCase() ? "k" : "m");
  const icon = k => `<i class="man" style="background-position:${ART[k] * 100 / 3}% 0"></i>`;

  function make(r, n, p) {
    const el = document.createElement("div");
    el.className = "pc"; el._p = p;
    el.innerHTML = `<i class="sh"></i><i class="ring"></i>${icon(kind(p))}`;
    brd.append(el);
    Fx.put(el, pose(r, n));
    return el;
  }
  function look(el, p) { el._p = p; el.lastElementChild.style.backgroundPosition = `${ART[kind(p)] * 100 / 3}% 0`; }
  const deep = (r, el, n) => { el.style.zIndex = 10 + spot(r, n)[1] * 2; };

  // розставляє все рівно так, як каже сервер
  function settle(r, fast) {
    const b = r.game.board;
    for (const [n, el] of men) if (b[n] === ".") { el.remove(); men.delete(n); }
    [...b].forEach((p, n) => {
      if (p === ".") return;
      let el = men.get(n);
      if (!el) men.set(n, el = make(r, n, p));
      if (el._p !== p) look(el, p);
      deep(r, el, n);
      if (held && held.el === el) return;
      const to = path.length > 1 && path[0] === n ? path[path.length - 1] : n;
      fast ? Fx.put(el, pose(r, to)) : Fx.fly(el, pose(r, to), {ms: 200, lift: 0});
    });
    shownBoard = b;
  }

  function size() {
    const box = app.querySelector(".stage"), w = Math.min(box.clientWidth, box.clientHeight * 40 / 38);
    U = w / 40;
    brd.style.setProperty("--u", `${U}px`);
  }

  function mount(r) {
    frame("checkers", `<div class="side foe"></div>`, `<div class="brd" role="group" aria-label="Дошка"></div>`, `<div class="side own"></div>`);
    brd = app.querySelector(".brd"); men = new Map(); path = []; held = null; walked = 0; wasMine = false;
    let cells = "";
    for (let n = 0; n < 64; n++) if (((n >> 3) + n) % 2) {
      const [i, j] = spot(r, n);
      cells += `<button class="sq" data-sq="${n}" style="left:calc(var(--u)*${20 + (i - 4) * CELL});top:calc(var(--u)*${19 + (j - 4) * CELL * TILT})" aria-label="${"abcdefgh"[n % 8]}${8 - (n >> 3)}"></button>`;
    }
    brd.innerHTML = cells;
    brd.onpointerdown = down; brd.onpointermove = drag; brd.onpointerup = brd.onpointercancel = up;
    size();
  }

  function draw(r) {
    const g = r.game, mine = !busy && r.phase === "play" && g.actors.includes(r.me), my = g.white === r.me ? "w" : "b", foe = my === "w" ? "b" : "w", ms = mine ? g.moves : [];
    if (!mine || !ms.some(fits)) { path = []; walked = 0; }
    const starts = new Set(ms.map(m => m.p[0])), live = path.length ? ms.filter(fits) : [];
    const steps = new Set(live.map(m => m.p[path.length])), last = new Set(g.last ? g.last.p : []);
    const must = ms.some(m => m.p.length > 2 || Math.abs((m.p[0] >> 3) - (m.p[1] >> 3)) > 1 && g.board[m.p[0]] === my);
    for (const s of brd.querySelectorAll(".sq")) { const n = +s.dataset.sq; s.className = `sq ${last.has(n) ? "last" : ""} ${steps.has(n) ? "to" : ""}`; }
    for (const [n, el] of men) el.className = `pc ${path[0] === n ? "up" : !path.length && starts.has(n) ? (must ? "must" : "can") : ""}`;
    const count = s => [...shownBoard].filter(p => p.toLowerCase() === s).length;
    const row = (sel, k, side, enemy, title, note) => {
      const el = app.querySelector(sel), lost = 12 - count(enemy);
      el.classList.toggle("act", r.phase === "play" && g.actors.includes(k));
      const html = `<span class="who"><b>${title}</b><span class="note">${note}</span></span><span class="tray${lost > 6 ? " many" : ""}">${icon(enemy + "m").repeat(lost)}</span>`;
      if (el._h !== html) { el._h = html; el.innerHTML = html; }
    };
    const i = 1 - r.me;
    const left = s => `${count(s)} ${plural(count(s), "шашка", "шашки", "шашок")}`;
    row(".foe", i, foe, my, esc(r.seats[i].name), trouble(r, i) || left(foe));
    row(".own", r.me, my, foe, "Ти", left(my));
    say(r, mine ? "Твій хід" : r.phase === "play" ? `${name(r, i)} думає` : "",
      !mine ? "" : path.length ? (path.length > 1 ? "Бий далі" : "Обери, куди ходити") : must ? "Є що бити, а бити обов'язково" : "Обери шашку", "", busy);
    if (mine && !wasMine) Sound.play("turn");
    if (!busy) wasMine = mine;
  }

  /* Хід: шашка стрибає з клітинки на клітинку, побиті злітають з дошки в лоток. */
  async function play(r) {
    const {p, x, who} = r.game.last, el = men.get(p[0]), mine = who === r.me, from = mine && walked ? walked : 0;
    busy = true; path = [];
    draw(r);
    if (!el) { settle(r, true); return done(r); }
    men.delete(p[0]);
    el.className = "pc"; el.style.zIndex = 90;
    const hits = new Set(x), between = (a, b) => {  // кого перестрибнули на цьому відрізку
      const di = Math.sign((b % 8) - (a % 8)), dj = Math.sign((b >> 3) - (a >> 3));
      for (let q = a + di + dj * 8; q !== b; q += di + dj * 8) if (hits.has(q)) return q;
      return -1;
    };
    for (let i = 1; i < p.length; i++) {
      const to = pose(r, p[i]), hit = x.length ? between(p[i - 1], p[i]) : -1;
      if (i > from) {
        const far = Math.abs((p[i] >> 3) - (p[i - 1] >> 3));
        await Fx.fly(el, to, x.length ? {ms: 270 + far * 25, lift: .22, arc: 3.4 * U, ease: "io"} : {ms: 210 + far * 30, lift: .07, arc: .5 * U, ease: "io"});
        if (!el.isConnected) return release();
        land(to, x.length > 0);
      }
      if (hit >= 0) knock(r, hit, who, hits);
      if (i < p.length - 1) await Fx.wait(40);
    }
    const end = p[p.length - 1], now = r.game.board[end];
    men.set(end, el);
    if (now !== "." && el._p !== now) await crown(el, now, pose(r, end));
    if (x.length) await Fx.wait(170);
    walked = 0;
    settle(r);
    done(r);
  }
  function done() { busy = false; release(); }

  const screen = p => { const b = brd.getBoundingClientRect(); return {x: b.left + p.x, y: b.top + p.y}; };
  function land(p, hard) {
    const s = screen(p);
    Sound.play(hard ? "knock" : "hop"); Fx.dust(s.x, s.y + U, 1.7 * U, hard ? 11 : 6);
    if (hard) { Fx.shake(brd, 3); buzz("light"); }
  }
  function knock(r, n, who, hits) {
    const el = men.get(n);
    hits.delete(n);
    if (!el) return;
    men.delete(n);
    const tray = app.querySelector(who === r.me ? ".own" : ".foe"), b = brd.getBoundingClientRect(), t = tray.getBoundingClientRect();
    el.className = "pc gone"; el.style.zIndex = 95;
    Fx.fly(el, {x: t.right - 40 - b.left, y: t.top + t.height / 2 - b.top, r: Fx.rnd(-220, 220), s: .45}, {ms: 460, lift: .5, arc: 5 * U, ease: "out"}).then(() => el.remove());
  }
  async function crown(el, p, at) {  // стала дамкою: згори лягає друга половина
    const top = document.createElement("i"), s = screen(at);
    top.className = "man drop"; top.style.backgroundPosition = `${ART[kind(p)] * 100 / 3}% 0`;
    el.append(top);
    await Fx.wait(20);
    const an = Fx.pulse(top, [{transform: `translateY(${-9 * U}px) scale(1.35)`, opacity: 0}, {opacity: 1, offset: .3}, {transform: "none", opacity: 1}], 380, {easing: "cubic-bezier(.5,0,.9,.6)"});
    if (an) await Fx.wait(390);
    top.remove(); look(el, p);
    Sound.play("knock"); Sound.play("crown"); buzz("medium");
    Fx.sparks(s.x, s.y - U, 26); Fx.shake(brd, 4);
  }

  // ---------- палець ----------
  function down(e) {
    const b = e.target.closest("[data-sq]"), g = room.game;
    if (!b || busy || e.button || !g.actors.includes(room.me) || path.length > 1) return;
    const n = +b.dataset.sq, el = men.get(n);
    if (el && g.moves.some(m => m.p[0] === n)) held = {el, n, id: e.pointerId, x: e.clientX, y: e.clientY, p: Fx.now(el), on: false};
  }
  function drag(e) {
    if (!held || held.id !== e.pointerId) return;
    const dx = e.clientX - held.x, dy = e.clientY - held.y;
    if (!held.on) {
      if (Math.hypot(dx, dy) < 7) return;
      held.on = true; path = [held.n]; draw(room); buzz("light");
      try { brd.setPointerCapture(held.id); } catch (x) {}
    }
    held.el.style.zIndex = 99;
    Fx.put(held.el, {x: held.p.x + dx, y: held.p.y + dy - U * 1.2, s: 1.12});
  }
  function up(e) {
    if (!held || held.id !== e.pointerId) return;
    const h = held;
    held = null;
    if (!h.on) return;
    skipClick = true; setTimeout(() => { skipClick = false; }, 60);
    const near = room.game.moves.filter(fits).map(m => m.p[1]).map(n => { const q = pose(room, n); return [Math.hypot(q.x - h.el._pose.x, q.y - h.el._pose.y), n]; }).sort((a, b) => a[0] - b[0])[0];
    if (e.type === "pointerup" && !busy && near && near[0] < CELL * U * .8) return step(near[1]);
    path = [];
    settle(room); draw(room);
  }

  function step(n) {
    const g = room.game, live = path.length ? g.moves.filter(fits) : [], next = live.filter(m => m.p[path.length] === n);
    if (next.length) {
      const whole = next.find(m => m.p.length === path.length + 1), el = men.get(path[0]);
      if (whole) { path = [...path, n]; const m = whole; for (const s of brd.querySelectorAll(".to")) s.classList.remove("to"); return move(m); }
      path = [...path, n]; walked = path.length - 1;
      el.style.zIndex = 90;
      Fx.fly(el, pose(room, n), {ms: 290, lift: .22, arc: 3.4 * U, ease: "io"}).then(() => land(pose(room, n), true));
      return draw(room);
    }
    if (g.moves.some(m => m.p[0] === n)) { const same = path.length === 1 && path[0] === n; path = same ? [] : [n]; if (!same) Sound.play("slip"); }
    else path = [];
    walked = 0;
    settle(room); draw(room);
  }

  return {
    title: "Шашки", players: "2 гравці", line: "Бити обов’язково", invite: "Зіграймо в шашки, поки темно", bots: [1], art: ["table", Fx.fest ? "disc_fest" : "disc"],
    rules: ["Проста шашка ходить на одну клітинку вперед, а б'є і вперед, і назад.", "Бити обов'язково. Якщо можна бити далі, бий до кінця.",
      "Дійшла до останнього ряду — стає дамкою і ходить на будь-яку відстань.", "Програє той, кому нічим ходити. Довга гра самими дамками — нічия."],
    show(r, first, resized) {
      const g = r.game, n = g.last ? g.last.n : 0;
      if (first) {
        mount(r); seen = n;
        const deal = !n && r.phase === "play";
        Fx.load(this.art);
        settle(r, true);
        if (deal && !Fx.calm) {  // шашки лягають на дошку рядами
          let k = 0;
          for (const [q, el] of [...men].sort((a, b) => spot(r, a[0])[1] - spot(r, b[0])[1])) {
            const p = pose(r, q);
            Fx.put(el, {x: p.x, y: p.y - 26 * U, s: 1.3});
            Fx.fly(el, p, {ms: 420, delay: 120 + k * 26, lift: 0, ease: "back"});
            if (k++ % 4 === 0) setTimeout(() => Sound.play("hop"), 420 + k * 26);
          }
        }
      } else if (resized) { size(); settle(r, true); }
      if (n > seen) { seen = n; play(r); return false; }
      if (g.board !== shownBoard) settle(r);
      draw(r);
      return true;
    },
    result(r) {
      const w = r.game.winner;
      return w == null ? ["Нічия", "Ніхто вже не міг виграти.", false] : w === r.me ? ["Перемога", `У ${name(r, 1 - r.me)} не лишилося ходів.`, false]
        : ["Поразка", "У тебе не лишилося ходів.", true];
    },
    tap(t) {
      const b = t.closest("[data-sq]");
      if (skipClick || busy || !room.game.actors.includes(room.me)) return;
      if (b) step(+b.dataset.sq);
    },
  };
})();
