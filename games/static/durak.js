"use strict";
/* Дурень. Кожна гра — об'єкт із show(r, first, resized), result(r), tap(target) і текстами для лобі; спільне — в app.js.
   Кожна карта — один елемент на всю партію: він літає між колодою, рукою, столом і відбоєм. */
const Durak = (() => {
  const RANK = {T: "10", J: "валет", Q: "дама", K: "король", A: "туз"}, NAMES = {S: "піка", C: "трефа", H: "черва", D: "бубна"}, SIGN = {S: "♠", C: "♣", H: "♥", D: "♦"};
  let felt, els = new Map(), shown = null, pick = null, seenBout = 0, seenGame = "", wasMine = false, held = null, skipClick = false, L = {};

  const MANY = 15, ROW = .42;  // від стількох карт рука у два ряди, і задній ряд вищий на таку частку карти
  const label = c => `${RANK[c[0]] || c[0]} ${NAMES[c[1]]}`;
  const jit = (c, k = 1) => ((c.charCodeAt(0) * 7 + c.charCodeAt(1) * 13) % 11 / 10 - .5) * 2 * k;  // сталий «недбалий» нахил

  // ---------- розкладка ----------
  function lay(r, g) {
    const two = g.hand.length > MANY, W = app.clientWidth, H = app.clientHeight, cw = Math.round(Math.max(50, Math.min(86, W * .205, H * .118))), ch = cw * 1.4;
    const low = app.querySelector(".bottom");
    const fan = Math.round(ch * (.92 + (two ? ROW : 0)) + 26);  // рядок із підказкою й кнопкою завжди над рукою
    low.style.height = `${fan}px`;
    felt.style.setProperty("--cw", `${cw}px`);
    const handY = H - ch * .5 - 12, top = H < 620 ? 88 : 122, end = H - fan - 66, stacked = end - top > ch * 3;
    L = {W, H, cw, ch, handY, top, end, stacked, deck: {x: cw * .62, y: stacked ? top + ch * .62 : (top + end) / 2}, drop: {x: W - cw * .12, y: stacked ? top + ch * .55 : top + ch * .5}, line: end + 20};
  }
  const rivalAt = (r, seat) => { const o = others(r), k = o.indexOf(seat), n = o.length; return {x: n === 1 ? L.W / 2 : L.W * (k + .5 + (n === 2 ? .12 : 0) * (k ? -.6 : 1)) / n, y: L.H < 620 ? 14 : 30}; };

  function wanted(r, g) {
    const want = new Map(), n = g.hand.length;
    // рука — віялом
    const rows = n > MANY ? [g.hand.slice(0, n >> 1), g.hand.slice(n >> 1)] : [g.hand];
    const can = new Set(g.moves.filter(m => m.c).map(m => m.c)), mine = !g.quiet && r.phase === "play" && g.actors.includes(r.me);
    rows.forEach((row, q) => row.forEach((c, i) => {
      const m = row.length, gap = Math.min(L.cw * .74, (L.W - L.cw - 14) / Math.max(1, m - 1)), t = i - (m - 1) / 2, deg = Math.min(4.6, 30 / m);
      const lift = pick === c ? L.ch * .26 : mine && can.has(c) ? L.ch * .09 : 0;
      want.set(c, {x: L.W / 2 + t * gap, y: L.handY + (t * deg) ** 2 * .055 - lift - (rows.length - 1 - q) * L.ch * ROW, r: t * deg, s: 1, z: 100 + q * 40 + i, face: 1, kind: `mine ${mine ? can.has(c) ? "can" : "no" : ""}`});
    }));
    // стіл
    const k = g.table.length, cols = k <= 3 ? k : Math.ceil(k / 2), lines = k > 3 ? 2 : 1, x0 = L.stacked ? 0 : L.cw * 1.7, w = L.W - x0;
    const y0 = L.stacked ? L.deck.y + L.ch * .62 : L.top, h = L.end - y0, s = Math.min(1.12, w / cols / (L.cw * 1.42), h / lines / (L.ch * 1.24));
    L.slot = {x: x0 + w / 2, y: y0 + h / 2};
    const aim = pick ? new Set(g.moves.filter(m => m.c === pick && m.a === "beat").map(m => m.on)) : new Set();
    g.table.forEach(([a, d], i) => {
      const inRow = lines === 2 && i >= cols ? k - cols : cols, col = i % cols, line = Math.floor(i / cols);
      const x = x0 + w / 2 + (col - (inRow - 1) / 2) * Math.min(L.cw * 1.62 * s, w / cols), y = y0 + h * (line + .5) / lines;
      want.set(a, {x: x - L.cw * .13 * s, y: y - L.ch * .08 * s, r: -3 + jit(a, 5), s, z: 20 + i * 2, face: 1, kind: aim.has(i) ? "aim" : "", on: i});
      if (d) want.set(d, {x: x + L.cw * .17 * s, y: y + L.ch * .1 * s, r: 9 + jit(d, 5), s, z: 21 + i * 2, face: 1, kind: "", on: i});
    });
    // козир лежить під колодою боком
    if (g.deck && !want.has(g.trump_card)) want.set(g.trump_card, {x: L.deck.x + L.ch * .3, y: L.deck.y, r: 90, s: .86, z: 1, face: 1, kind: ""});
    // чужі карти
    for (const seat of others(r)) {
      const m = Math.min(g.counts[seat], r.seats.length > 2 ? 7 : 10), p = rivalAt(r, seat), deg = Math.min(9, 62 / Math.max(1, m)), R = L.cw * 1.5;
      for (let j = 0; j < m; j++) {
        const a = (j - (m - 1) / 2) * deg, q = a * Math.PI / 180;
        want.set(`o${seat}:${j}`, {x: p.x + Math.sin(q) * R * 1.25, y: p.y + (Math.cos(q) - 1) * R, r: -a, s: .62, z: 40 + j, face: 0, kind: "", seat});
      }
    }
    return want;
  }

  // ---------- елементи ----------
  function make(key, face) {
    const el = document.createElement("div"), back = key[1] === ":" || key.includes(":");
    el.className = "c";
    el.innerHTML = `<i class="sh"></i><div class="in"><i class="f"></i><i class="b"></i></div>`;
    if (!back) {
      el.dataset.card = key;
      el.querySelector(".f").style.backgroundPosition = `${"6789TJQKA".indexOf(key[0]) * 100 / 8}% ${"SHDC".indexOf(key[1]) * 100 / 3}%`;
    }
    el._in = el.children[1]; el._face = face;
    el._in.style.transform = `rotateY(${face ? 0 : 180}deg)`;
    felt.append(el);
    return el;
  }
  function flip(el, face, ms, delay) {
    if (el._face === face) return;
    el._face = face;
    el._in.style.transform = `rotateY(${face ? 0 : 180}deg)`;
    Fx.pulse(el._in, [{transform: `rotateY(${face ? 180 : 0}deg)`}, {transform: `rotateY(${face ? 0 : 180}deg)`}], ms, {delay, fill: "backwards", easing: "cubic-bezier(.4,0,.3,1)"});
  }

  /* Порівнює бажане з тим, що на столі, і відправляє кожну карту на місце. gone — куди йдуть зниклі: {x, y, r, s, seat}. */
  function sync(r, g, {gone = null, fast = false, deal = false} = {}) {
    lay(r, g);
    const want = wanted(r, g), before = shown || {counts: g.counts, table: []}, was = new Set(before.table.flat().filter(Boolean));
    let nth = 0;
    for (const [key, el] of els) if (!want.has(key)) {
      els.delete(key);
      if (gone && !key.includes(":")) {
        el.className = "c"; el.style.zIndex = 300 + nth;
        const i = nth++;
        flip(el, 0, 300, i * 35);
        Fx.fly(el, {...gone, r: (gone.r || 0) + jit(key, 24), x: gone.x + jit(key, 5), y: gone.y + jit(key, 8)}, {ms: 460, delay: i * 35, lift: .12, arc: 14, ease: "io"}).then(() => el.remove());
      } else el.remove();
    }
    nth = 0;
    let hit = null;
    for (const [key, p] of want) {
      let el = els.get(key), ms = 340, delay = 0, lift = .06, arc = 0, ease = "out";
      const back = key.includes(":"), onTable = p.on != null;
      if (!el) {
        el = make(key, back || onTable || p.kind.startsWith("mine") ? 0 : 1);
        els.set(key, el);
        if (onTable && !fast) {  // хтось поклав карту: летить із його віяла
          const pair = g.table[p.on], seat = pair[1] === key ? g.defender : others(r).find(i => g.counts[i] < before.counts[i] && i !== g.defender) ?? g.attacker;
          Fx.put(el, seat === r.me ? {x: L.W / 2, y: L.H} : {...rivalAt(r, seat), y: rivalAt(r, seat).y + 20, r: jit(key, 30), s: .62});
          ms = 430; lift = .2; arc = 10;
        } else if (!fast && (deal || shown)) {
          Fx.put(el, {...L.deck, s: .86, r: 0});
          delay = nth++ * (deal ? 55 : 80); ms = 420; lift = .12; arc = 16;
          setTimeout(() => Sound.play("slip"), delay + 60);
        } else { Fx.put(el, p); }
      } else if (onTable && !was.has(key)) { ms = 260; lift = .16; arc = 6; }
      if (onTable && !was.has(key)) hit = {key, p, beat: g.table[p.on][1] === key, ms: ms + delay};
      el.className = `c ${p.kind}${held && held.el === el ? " held" : ""}`;
      el.dataset.on = onTable ? p.on : "";
      if (p.kind.startsWith("mine")) { el.tabIndex = 0; el.setAttribute("role", "button"); el.setAttribute("aria-label", label(key)); }
      else { el.removeAttribute("tabindex"); if (!back) { el.setAttribute("role", "img"); el.setAttribute("aria-label", label(key)); } }
      el.style.zIndex = p.z + (delay || onTable && !was.has(key) ? 200 : 0);
      if (delay || onTable) setTimeout(() => { if (els.get(key) === el) el.style.zIndex = p.z; }, ms + delay);
      flip(el, p.face, ms * .9, delay);
      if (held && held.el === el) continue;
      if (fast) Fx.put(el, p); else Fx.fly(el, p, {ms, delay, lift, arc, ease});
    }
    if (hit && !fast) setTimeout(() => {
      Sound.play(hit.beat ? "beat" : "play");
      const b = felt.getBoundingClientRect(), x = b.left + hit.p.x, y = b.top + hit.p.y;
      Fx.dust(x, y + L.ch * .3 * hit.p.s, L.cw * .4 * hit.p.s, 7);
      if (hit.beat && hit.key[1] === g.trump) { Fx.sparks(x, y, 22); Fx.shake(app.querySelector(".stage"), 5); buzz("medium"); }
    }, hit.ms * .72);

    const pile = felt.querySelector(".deck"), n = Math.min(5, Math.max(0, g.deck - 1));
    pile.style.transform = `translate(${L.deck.x}px,${L.deck.y}px) scale(.86)`;
    if (pile._n !== n) { pile._n = n; pile.innerHTML = [...Array(n)].map((_, i) => `<i class="b" style="transform:translate(${-i * .8}px,${-i * 1.5}px)"></i>`).join(""); }
    const slot = felt.querySelector(".slot");  // порожній стіл і твій хід: видно, куди кидати
    slot.style.transform = `translate(${L.slot.x}px,${L.slot.y}px)`;
    slot.classList.toggle("on", !g.quiet && r.phase === "play" && !g.table.length && g.actors.includes(r.me));
    const tag = felt.querySelector(".left"), suit = `<span class="${"HD".includes(g.trump) ? "r" : ""}">${SIGN[g.trump]}\uFE0E</span>`;
    tag.style.transform = `translate(${L.deck.x}px,${L.deck.y + L.ch * .5}px) translate(-50%,0)`;
    tag.innerHTML = g.deck ? `${g.deck} ${suit}` : `${suit} козир`;
    tag.setAttribute("aria-label", `Козир ${NAMES[g.trump]}, у колоді ${g.deck}`);
    const drop = felt.querySelector(".drop"), d = g.dropped || 0;
    drop.style.transform = `translate(${L.drop.x}px,${L.drop.y}px) scale(.86)`;
    if (drop._n !== d) { drop._n = d; drop.innerHTML = [...Array(Math.min(6, Math.ceil(d / 3)))].map((_, i) => `<i class="b" style="transform:translate(${(i * 7) % 5 - 6}px,${(i * 5) % 9 - 4}px) rotate(${i * 47 % 70 - 35}deg)"></i>`).join(""); }
    shown = {counts: g.counts.slice(), table: g.table, hand: g.hand, deck: g.deck, trump_card: g.trump_card};
  }

  function phrase(r) {
    const g = r.game, mine = g.actors.includes(r.me);
    if (mine) {
      if (!g.table.length) return ["Твій хід", "Кинь карту на стіл"];
      if (g.defender === r.me) return ["Відбивайся", pick ? "Обери, яку карту бити" : "Або забирай карти"];
      return g.taking ? ["Можна докинути", "Карти того ж рангу"] : ["Можна підкинути", "Або натисни «Бито»"];
    }
    const i = g.actors[0];
    if (i === undefined) return ["", ""];
    const what = !g.table.length ? "ходить" : i === g.defender ? "відбивається" : "вирішує, чи підкинути";
    return [`${name(r, i)} ${what}`, g.defender === r.me && !g.table.length ? "Ти відбиваєшся" : ""];
  }

  function plates(r, g, quiet) {
    app.querySelector(".top").innerHTML = others(r).map(i => {
      const p = rivalAt(r, i), n = g.counts[i];
      return `<div class="plate ${!quiet && r.phase === "play" && g.actors.includes(i) ? "act" : ""}" style="max-width:${Math.min(150, L.W / others(r).length - 8)}px;left:${p.x}px;top:${p.y + L.ch * .31 + 7}px"><b>${esc(r.seats[i].name)}</b>
        <span>${trouble(r, i) || (!n && !g.deck ? "без карт" : `${n} ${plural(n, "карта", "карти", "карт")}`)}</span></div>`;
    }).join("");
  }

  function draw(r, opt = {}) {
    const g = r.game, mine = !g.quiet && r.phase === "play" && g.actors.includes(r.me);
    if (!mine || !g.hand.includes(pick)) pick = null;
    // бито — усе, чого немає ні в кого
    g.dropped = Math.max(0, 36 - g.deck - g.counts.reduce((a, b) => a + b, 0) - g.table.flat().filter(Boolean).length);
    sync(r, g, opt);
    plates(r, g, g.quiet);
    const [head, sub] = g.note ? [g.note, ""] : phrase(r), act = g.moves.find(m => m.a === "take" || m.a === "pass");
    say(r, head, sub, mine && act ? `<button class="main" data-durak="${act.a}">${act.a === "take" ? "Беру" : g.taking ? "Досить" : "Бито"}</button>` : "", !!g.quiet);
    if (mine && !wasMine) Sound.play("turn");
    if (!g.quiet) wasMine = mine;
  }

  // спершу показуємо, чим скінчився кін: останню карту, прибирання столу, і лише тоді роздачу
  async function endBout(r) {
    const g = r.game, last = g.last, mine = last.who === r.me, flat = new Set(last.table.flat()), old = shown;
    busy = true; wasMine = false; pick = null;
    const was = {...g, table: last.table, hand: old.hand.filter(c => !flat.has(c)), counts: old.counts, deck: old.deck, trump_card: old.trump_card || g.trump_card, moves: [], quiet: true,
      note: last.took ? (mine ? "Ти забираєш карти" : `${name(r, last.who)} забирає карти`) : "Бито"};
    was.counts = old.counts.map((n, i) => i === r.me ? was.hand.length : n);
    draw({...r, game: was});
    await Fx.wait(820);
    if (room !== r) return release();
    Sound.play(last.took ? "take" : "done");
    if (last.took && mine) draw({...r, game: {...was, table: [], hand: [...was.hand, ...flat].filter(Boolean)}});
    else if (last.took) { const p = rivalAt(r, last.who); draw({...r, game: {...was, table: []}}, {gone: {x: p.x, y: p.y, s: .62}}); }
    else draw({...r, game: {...was, table: []}}, {gone: {...L.drop, s: .86}});
    await Fx.wait(520);
    release();
  }

  // ---------- палець ----------
  function down(e) {
    const el = e.target.closest(".c.can");
    if (!el || busy || e.button) return;
    const p = Fx.now(el);
    held = {el, id: e.pointerId, x: e.clientX, y: e.clientY, p, on: false, vx: 0, lx: e.clientX};
  }
  function drag(e) {
    if (!held || e.pointerId !== held.id) return;
    const dx = e.clientX - held.x, dy = e.clientY - held.y;
    if (!held.on) {
      if (Math.hypot(dx, dy) < 8) return;
      held.on = true; held.el.classList.add("held"); held.el.style.zIndex = 600;
      try { held.el.setPointerCapture(held.id); } catch (x) {}
      buzz("light"); Sound.play("slip");
    }
    held.vx = held.vx * .7 + (e.clientX - held.lx) * .3; held.lx = e.clientX;
    Fx.put(held.el, {x: held.p.x + dx, y: held.p.y + dy - 14, r: Math.max(-18, Math.min(18, held.vx * 1.6)), s: 1.14});
    felt.classList.toggle("ready", held.p.y + dy < L.line);
  }
  function up(e) {
    if (!held || e.pointerId !== held.id) return;
    const h = held, c = h.el.dataset.card, p = h.el._pose;
    held = null; felt.classList.remove("ready"); h.el.classList.remove("held");
    if (!h.on) return;
    skipClick = true; setTimeout(() => { skipClick = false; }, 60);
    const ms = room.game.moves.filter(m => m.c === c);
    if (e.type === "pointerup" && !busy && ms.length && p.y < L.line) {
      const near = m => { const a = m.on == null ? null : els.get(room.game.table[m.on][0]); return a ? Math.hypot(a._pose.x - p.x, a._pose.y - p.y) : 0; };
      pick = null;
      return move(ms.sort((a, b) => near(a) - near(b))[0]);
    }
    draw(room);
  }
  function tapCard(c) {
    const g = room.game, ms = g.moves.filter(m => m.c === c);
    if (!ms.length) { const el = els.get(c); if (el && g.hand.includes(c)) Fx.pulse(el._in, [0, -4, 4, -2, 0].map(x => ({transform: `translateX(${x}px)`})), 200); return; }
    if (ms.length === 1) { pick = null; return move(ms[0]); }
    pick = pick === c ? null : c;  // цією картою можна побити кілька: просимо показати яку
    Sound.play("slip");
    draw(room);
  }

  return {
    title: "Дурень", players: "2–4 гравці", line: "Підкидний, 36 карт", invite: "Зіграймо в дурня, поки темно",
    bots: [1, 2, 3], art: ["deck", Fx.fest ? "shirt_fest" : "shirt"],
    rules: ["Відбивай карту старшою тієї ж масті або козирем. Козир лежить під колодою.",
      "Підкидати можна карти тих рангів, що вже на столі.", "Не можеш або не хочеш відбитися — забирай усе зі столу.",
      "Хто останній лишився з картами, той і дурень.", "Карту можна торкнутися або кинути на стіл пальцем."],
    show(r, first, resized) {
      const g = r.game;
      let deal = false;
      if (first) {
        frame("durak", "", `<div class="felt"><div class="slot"></div><div class="drop"></div><div class="deck"></div><div class="left"></div></div>`);
        felt = app.querySelector(".felt"); els = new Map(); shown = null; held = null; pick = null; wasMine = false;
        felt.onpointerdown = down; felt.onpointermove = drag; felt.onpointerup = felt.onpointercancel = up;
        if (r.phase === "play" && !g.last) { seenBout = 0; deal = !g.table.length; }
        if (g.last && seenGame !== r.code) seenBout = g.last.n;  // повернулися посеред партії: старе не показуємо
        seenGame = r.code;
        if (deal) {
          busy = true;
          Fx.load(this.art).then(() => { if (room !== r || !felt.isConnected) return release(); draw(r, {deal: true}); setTimeout(release, 900); });
          return false;
        }
        Fx.load(this.art);
      }
      if (g.last && g.last.n > seenBout) { seenBout = g.last.n; if (shown) { endBout(r); return false; } }
      draw(r, {fast: first || resized});
      return true;
    },
    result(r) {
      const g = r.game, lost = g.loser === r.me;
      return g.loser == null ? ["Нічия", "Карти скінчилися в усіх одразу.", false]
        : lost ? ["Цього разу дурень ти", "", true] : ["Перемога", `З картами лишається ${name(r, g.loser)}.`, false];
    },
    tap(t) {
      if (skipClick || busy) return;
      const c = t.closest("[data-card]"), b = t.closest("[data-durak]");
      if (b) return move({a: b.dataset.durak});
      if (!c) { if (pick) { pick = null; draw(room); } return; }
      if (c.classList.contains("aim") && pick) { const m = {a: "beat", c: pick, on: +c.dataset.on}; pick = null; return move(m); }
      if (c.classList.contains("mine")) tapCard(c.dataset.card);
    },
  };
})();
