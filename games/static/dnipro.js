"use strict";
/* «Дніпрополія». Клітинки кільцем 8x14 (усього 40), у центрі кубики, історія, кнопки й гірлянда: лампочки біля вулиць гаснуть разом із районом. */
const Dnipro = (() => {
  const COLORS = ["#dd3b45", "#2f86e0", "#eda41c", "#35a853"], LIVE = ["#c22f3b", "#2169b8", "#9c6505", "#217d3b"], DEEP = ["#8c1a25", "#144a89", "#744a02", "#14592a"], PALE = ["#f7a9ac", "#a5d0f8", "#fbd98e", "#abe0b4"], FULL = ["#ec7b80", "#6fb2f1", "#f5bf56", "#73c983"];
  const AREA = ["#0d7f78", "#5a7a1c", "#c23a7a", "#b85410", "#7a56c9", "#97283f", "#566a7c", "#234f91", "#6f5040", "#87670b"];  // на кожному біле слово читається (контраст від 4,5)
  // порядок картинок у смугах art/wide, tall, nook — див. scripts/art/logos.py
  const WIDE = ["news", "bill", "Набережна", "Цирк", "ДТЕК", "Оперний театр", "Дніпро-Арена", "Метро", "EVA", "VARUS", "АТБ", "Axelhof", "Водоканал", "Гранд Готель Україна", "Алюмаш", "ЮМЗ", "Інтерпайп", "Аеропорт", "КБ «Південне»", "Південмаш"];
  const TALL = ["news", "АЛЛО", "COMFY", "Трамвай", "Парк Шевченка", "Монастирський острів", "Озерка", "Караван", "МОСТ-Сіті", "Вокзал", "Готель «Парус»"];
  const NOOK = ["start", "dark", "park", "go_dark"];
  const RIDE = 8, UTIL = 9;  // транспорт і комунальні: без рівнів, оренда росте з кількістю
  const NEWS = {early: "Світло дали раніше графіка", recalc: "Перерахунок за квитанцію", cashback: "Кешбек за новий лічильник",
    neighbour: "Сусід віддячив за генератор", bulbs: "Згоріли лампочки", powerbank: "Новий павербанк", lift: "Скинулися на ліфт", stabilizer: "Довелося купити стабілізатор"};
  let brd, prev = null, seen = 0, info = null, wasMine = false, tokens = [], U = 9.5, dark = null, cells = [], mid = null, alive = 0, cheer = 0, swap = null;  // swap — обмін, який людина зараз складає: {to, give, take, sum}

  const X = 7, Y = 13, A = X, B = X + Y, C = 2 * X + Y, ALL = 2 * (X + Y);  // кути кільця: 0, A, B, C
  const place = i => i <= A ? [i, 0] : i <= B ? [X, i - A] : i <= C ? [C - i, Y] : [0, ALL - i];
  const edge = i => [0, A, B, C].includes(i) ? "corner" : i < A ? "t" : i < B ? "r side2" : i < C ? "b" : "l side2";
  const money = n => String(n).replace(/\B(?=(\d{3})+$)/g, "\u00A0") + "\u00A0₴";
  const badge = i => `<i class="ball" style="background-position:${i * 100 / 3}% 0"></i>`;
  const pic = (c, at = "") => {
    const key = c[0] === "street" ? c[1] : c[0], [cls, set, cols, rows] = NOOK.includes(key) ? ["nook", NOOK, 4, 1] : /^[tb]$/.test(at) ? ["tall", TALL, 6, 2] : ["wide", WIDE, 5, 4], k = set.indexOf(key);
    return `<i class="pic2 ${cls}" style="background-position:${k % cols * 100 / (cols - 1)}% ${rows > 1 ? Math.floor(k / cols) * 100 / (rows - 1) : 0}%"></i>`;
  };

  function line(r, e) {
    const g = r.game, me = e.i === r.me, who = `<b style="color:${tint(e.i)}">${name(r, e.i)}</b>`, st = e.c != null ? g.cells[e.c][1] : "";
    const v = (a, b) => me ? a : b;
    const sum = `<em>${money(e.sum || 0)}</em>`;
    switch (e.k) {
      case "roll": return `${who}: ${e.dice[0]} і ${e.dice[1]}`;
      case "lap": return `${who}: ${sum} за коло`;
      case "buy": return `${who} ${v("купуєш", "купує")}: ${st}, ${sum}`;
      case "up": return `${who} ${v("відкриваєш", "відкриває")} філію: ${st}`;
      case "sell": return `${who} ${v("продаєш", "продає")}: ${st}, ${sum}`;
      case "rent": return `${who}: оренда ${sum} ${e.to === r.me ? "тобі" : `→ ${name(r, e.to)}`}, ${st}`;
      case "no_rent": return `${who}: ${st} без світла, оренди немає`;
      case "bill": return `${who} ${v("платиш", "платить")} за світло ${sum}`;
      case "dark": return `${who}: відключення, далі в темряві`;
      case "fuse": return `${who}: третій дубль, вибило автомат`;
      case "wait": return `${who} ${v("чекаєш", "чекає")} на світло`;
      case "out_pay": return `${who}: світло за ${sum}`;
      case "out_gen": return `${who} ${v("заводиш", "заводить")} генератор`;
      case "lit": return `${g.areas[e.area]}: світло дали`;
      case "offer": return `${who} ${v("пропонуєш", "пропонує")} обмін ${e.to === r.me ? "тобі" : `→ ${name(r, e.to)}`}`;
      case "deal": return `${who} і ${e.to === r.me ? "ти" : name(r, e.to)}: обмін відбувся`;
      case "no_deal": return `<b style="color:${tint(e.to)}">${name(r, e.to)}</b> ${e.to === r.me ? "відмовляєшся" : "відмовляється"} від обміну`;
      case "bankrupt": return `${who}: гроші скінчилися, вихід із гри`;
      case "news":
        return e.code === "outage" ? `Новина: ${g.areas[e.area]} без світла, оренди там немає` : e.code === "start" ? `Новина: ${who} одразу на «Старт»`
          : e.code === "gen" ? `Новина: ${who} ${v("маєш", "має")} генератор` : `${NEWS[e.code]}. ${who}: <em>${e.sum > 0 ? "+" : "−"}${money(Math.abs(e.sum))}</em>`;
    }
    return "";
  }
  const tint = i => ["#f4737b", "#6db4f5", "#f5bf4a", "#6fd088"][i];

  // ---------- поле ----------
  /* Де стоїть фішка: на внутрішньому краю клітинки, щоб не закривати назву; mates — хто стоїть там само. */
  function stand(p, i, mates = [i]) {
    const c = cells[p], at = edge(p)[0], k = mates.indexOf(i), m = mates.length;
    if (at === "c") { const [dx, dy] = m === 1 ? [0, 0] : m === 2 ? [[-.2, 0], [.2, 0]][k] : [[-.2, -.2], [.2, -.2], [-.2, .18], [.2, .18]][k]; return {x: c.x + c.w * (.5 + dx), y: c.y + c.h * (.5 + dy)}; }
    const side = at === "l" || at === "r", along = (k - (m - 1) / 2) * Math.min(2.5, ((side ? c.h : c.w) / U + 1.6) / m) * U, out = .5 * U;
    return side ? {x: at === "l" ? c.x + c.w - out : c.x + out, y: c.y + c.h / 2 + along} : {x: c.x + c.w / 2 + along, y: at === "t" ? c.y + c.h + out : c.y - out};
  }
  const setTok = (i, p) => { tokens[i].style.zIndex = 40 + Math.round(p.y); return p; };

  /* Ширину ділимо на 40 частин; висота бокових клітинок підлаштовується під екран, щоб поле займало його весь. */
  function size() {
    const box = app.querySelector(".stage"), sw = box.clientWidth, sh = box.clientHeight, T = 1.7, CW = 6.9, CH = 6.4, w = 3.8, rows = Y - 1;
    U = Math.min(sw / 40, sh / (2 * T + 2 * CH + rows * 3.3));
    const h = Math.max(3.3, Math.min(4.9, (sh / U - 2 * T - 2 * CH) / rows)), n = X - 1;
    const col = x => x === 0 ? [T, CW] : x === X ? [T + CW + n * w, CW] : [T + CW + (x - 1) * w, w], row = y => y === 0 ? [T, CH] : y === Y ? [T + CH + rows * h, CH] : [T + CH + (y - 1) * h, h];
    cells = [...Array(ALL)].map((_, i) => { const [x, y] = place(i), [a, b] = col(x), [c, d] = row(y); return {x: a * U, y: c * U, w: b * U, h: d * U}; });
    mid = {x: (T + CW) * U, y: (T + CH) * U, w: n * w * U, h: rows * h * U};
    brd.style.setProperty("--u", `${U}px`);
    const fit = (name, a, b, pw, ph) => { const k = Math.min((a * U - 6) / pw, (b * U - 6) / ph); brd.style.setProperty(`--${name}w`, `${pw * k}px`); brd.style.setProperty(`--${name}h`, `${ph * k}px`); };
    fit("w", CW, h, 132, 84); fit("t", w, CH, 78, 120); fit("n", CW, CH, 132, 120);  // картинка вписується у свою клітинку
    brd.style.width = `${40 * U}px`; brd.style.height = `${(2 * T + 2 * CH + rows * h) * U}px`;
    for (const el of brd.querySelectorAll(".tile")) { const c = cells[+el.dataset.i]; el.style.cssText += `;left:${c.x + 1}px;top:${c.y + 1}px;width:${c.w - 2}px;height:${c.h - 2}px`; }
    brd.querySelector(".mid").style.cssText = `left:${mid.x}px;top:${mid.y}px;width:${mid.w}px;height:${mid.h}px`;
  }
  const over = (el, top, k = 6) => { el.style.left = `${mid.x + k}px`; el.style.width = `${mid.w - 2 * k}px`; el.style.top = `${mid.y + top}px`; };

  function mount(r) {
    const g = r.game, n = r.seats.length;
    frame("dnipro", `<div class="purses n${n}">${r.seats.map((s, i) => `<div class="purse" data-seat="${i}" style="--own:${COLORS[i]};--live:${LIVE[i]};--deep:${DEEP[i]}">${badge(i)}<b>${i === r.me ? "Ти" : esc(s.name)}</b><span></span><small></small><i class="has"></i></div>`).join("")}</div>`,
      `<div class="field"><div class="mid"><canvas></canvas><p class="round"></p><div class="tick"></div></div>
        ${g.cells.map((c, i) => {
    const [kind, title, area] = c, at = edge(i);
    return kind === "street" ? `<button class="tile ${at}" data-i="${i}" data-tile="${i}" style="--area:${AREA[area]}" aria-label="${title}"><i class="paint"></i>${pic(c, at)}<em class="tag"></em><div class="stars"></div></button>`
      : `<div class="tile ${at}" data-i="${i}" role="img" aria-label="${title}">${pic(c, at)}</div>`;
  }).join("")}
        <div class="toks"></div><div class="dice"></div></div>`);
    brd = app.querySelector(".field"); dark = null; info = null;
    brd.querySelector(".mid").append(app.querySelector(".sound"), app.querySelector(".time"), app.querySelector(".say"));  // як у великих монополіях: усе важливе в центрі
    size();
    tokens = r.seats.map((_, i) => {
      const el = document.createElement("div");
      el.className = "piece"; el.innerHTML = `<i class="sh"></i>${badge(i)}`;
      brd.querySelector(".toks").append(el);
      return el;
    });
    if (!r.game.steps) for (const el of brd.querySelectorAll(".tile"))  // клітинки викладаються по колу
      Fx.pulse(el, [{opacity: 0, transform: "scale(.5) rotate(-8deg)"}, {opacity: 1, transform: "scale(1.06)", offset: .7}, {opacity: 1, transform: "none"}], 380, {delay: el.dataset.i * 17, fill: "backwards", easing: "ease-out"});
    scenery(brd.querySelector("canvas"));
  }

  const lamp = (() => {
    const c = document.createElement("canvas"); c.width = c.height = 48;
    const x = c.getContext("2d"), g = x.createRadialGradient(24, 24, 0, 24, 24, 24);
    g.addColorStop(0, "rgba(255,240,205,1)"); g.addColorStop(.16, "rgba(255,205,120,.95)"); g.addColorStop(.34, "rgba(255,160,60,.34)"); g.addColorStop(1, "rgba(255,130,40,0)");
    x.fillStyle = g; x.fillRect(0, 0, 48, 48);
    return c;
  })();
  /* Гірлянда по краю центру показує, у яких районах є світло, тож вона тут завжди; сніг — лише на свята. */
  function scenery(c) {
    const id = ++alive, x = c.getContext("2d"), glow = {};
    const flakes = [...Array(Fx.fest ? 34 : 0)].map(() => ({x: Math.random(), y: Math.random(), z: Fx.rnd(.3, 1), p: Fx.rnd(0, 6)}));
    let last = 0;
    const step = t => {
      if (id !== alive || !c.isConnected) return;
      if (!Fx.calm) requestAnimationFrame(step); else setTimeout(() => requestAnimationFrame(step), 500);
      if (t - last < 40 || document.hidden) return;
      const dt = Math.min(.1, (t - last) / 1000), w = c.clientWidth, h = c.clientHeight, s = t / 1000;
      last = t;
      if (c.width !== w * 2 || c.height !== h * 2) { c.width = w * 2; c.height = h * 2; }
      x.setTransform(2, 0, 0, 2, 0, 0); x.clearRect(0, 0, w, h); x.fillStyle = "#dfe9f5";
      if (!Fx.calm) for (const f of flakes) {
        f.y += dt * .05 * f.z; f.x += Math.sin(s * .7 + f.p) * dt * .012;
        if (f.y > 1.02) { f.y = -.02; f.x = Math.random(); }
        x.globalAlpha = .1 + .3 * f.z;
        x.beginPath(); x.arc(f.x * w, f.y * h, 1.4 * f.z, 0, 7); x.fill();
      }
      const spots = [], m = 6, off = dark || new Set(), cs = prev ? prev.cells : [];
      const run = (n, from, at) => { for (let q = 0; q < n * 2; q++) spots.push([...at((q + .5) / (n * 2)), from + Math.floor(q / 2)]); };  // по дві лампочки на клітинку
      run(X - 1, 1, u => [u * w, m]); run(Y - 1, A + 1, u => [w - m, u * h]); run(X - 1, B + 1, u => [(1 - u) * w, h - m]); run(Y - 1, C + 1, u => [m, (1 - u) * h]);
      x.globalAlpha = 1; x.strokeStyle = "#35507a"; x.lineWidth = 1.3; x.beginPath();
      spots.forEach(([a, b], k) => { const [a1, b1] = spots[(k + 1) % spots.length], horizontal = Math.abs(b1 - b) < 2; if (!k) x.moveTo(a, b); x.quadraticCurveTo((a + a1) / 2 + (horizontal ? 0 : (a < w / 2 ? 3 : -3)), (b + b1) / 2 + (horizontal ? 3 : 0), a1, b1); });
      x.stroke();
      x.globalCompositeOperation = "lighter";
      spots.forEach(([a, b, tile], k) => {
        const area = cs[tile] && cs[tile][0] === "street" ? cs[tile][2] : null, on = area == null || !off.has(area);
        glow[k] = (glow[k] == null ? 1 : glow[k]) + ((on ? 1 : 0) - (glow[k] == null ? 1 : glow[k])) * Math.min(1, dt * 6);
        const wave = t < cheer ? Math.max(.25, Math.cos(s * 9 - k * .55)) * 1.25 : .72 + .28 * Math.sin(s * 1.1 + k * 2.3), v = glow[k] * wave, z = 7 + 4 * v;
        x.globalAlpha = Math.min(1, .06 + v * .94);
        x.drawImage(lamp, a - z, b - z, 2 * z, 2 * z);
      });
      x.globalCompositeOperation = "source-over"; x.globalAlpha = 1;
    };
    requestAnimationFrame(step);
  }

  function sheet(r) {
    const g = r.game, [, title, area, price] = g.cells[info], own = g.owner[info], can = a => g.moves.some(m => m.a === a && m.c === info);
    const flat = area >= RIDE, have = flat && own != null ? Object.keys(g.owner).filter(c => g.owner[c] === own && g.cells[c][2] === area).length - 1 : -1;
    const lv = area === RIDE ? ["Один транспорт", "Два", "Три", "Усі чотири"] : area === UTIL ? ["Одна служба", "Обидві"] : ["Одна клітинка", "Уся група", "1 філія", "2 філії", "3 філії"];
    return `<header style="background:${AREA[area]}"><u>${pic(g.cells[info], edge(info))}</u><div><b>${title}</b><span>${g.areas[area]}</span></div></header>
      <table>${g.rents[info].map((n, k) => `<tr class="${own != null && (flat ? have : g.full.includes(info) ? g.level[info] + 1 : 0) === k ? "now" : ""}"><td>${lv[k]}</td><td>${area === UTIL ? `кубики ×${n}` : money(n)}</td></tr>`).join("")}</table>
      <p>${own == null ? `Вільна, коштує ${money(price)}` : own === r.me ? "Це твоє" : `Власник: ${name(r, own)}`}${g.full.includes(info) ? `. ${own === r.me ? "Уся група твоя" : "Уся група в одних руках"}` : area < RIDE ? `. Філії — коли зібрано всю групу: ${g.cells.filter(x => x[2] === area && x[0] === "street").map(x => x[1]).join(", ")}` : ""}</p>
      ${can("up") ? `<button class="main" data-dn="up" data-c="${info}">Відкрити філію, ${money(g.up_cost[info])}</button>` : ""}
      ${can("sell") ? `<button class="main" data-dn="sell" data-c="${info}">Продати, ${money(g.sell[info])}</button>` : ""}
      <button data-dn="close">Закрити</button>`;
  }

  // ---------- обмін ----------
  const chips = (g, list, sum, tap) => list.map(c => `<${tap ? `button data-chip="${c}"` : "u"} class="chip" style="--area:${AREA[g.cells[c][2]]}" aria-label="${g.cells[c][1]}">${pic(g.cells[c], edge(c))}</${tap ? "button" : "u"}>`).join("") + (sum > 0 ? `<em class="chip">${money(sum)}</em>` : "");
  function whole(g, o, who) {  // які групи збере гравець who після обміну
    const after = {...g.owner};
    o.give.forEach(c => { after[c] = o.to; }); o.take.forEach(c => { after[c] = o.i; });
    return g.areas.filter((_, a) => a < RIDE && [...o.give, ...o.take].some(c => g.cells[c][2] === a) && g.cells.every((c, k) => c[0] !== "street" || c[2] !== a || after[k] === who));
  }
  function sides(r, o, tap) {  // o — очима того, хто пропонує; картка завжди очима того, хто дивиться
    const g = r.game, mine = o.i === r.me, give = mine ? o.give : o.take, take = mine ? o.take : o.give, sum = mine ? o.sum : -o.sum, he = mine ? o.to : o.i;
    const got = whole(g, o, r.me), his = whole(g, o, he), q = a => a.map(x => `«${x}»`).join(", ");
    return `<section><b>Віддаєш</b><div>${chips(g, give, sum, tap) || "<small>Торкнись своїх клітинок на полі</small>"}</div></section>
      <section><b>Отримуєш</b><div>${chips(g, take, -sum, tap) || "<small>Торкнись клітинок суперника</small>"}</div></section>
      ${got.length ? `<p class="good">Збереш <i>групу</i> ${q(got)}</p>` : ""}${his.length ? `<p class="risk">${name(r, he)} збере <i>групу</i> ${q(his)}</p>` : ""}`;
  }
  const ready = o => (o.give.length || o.take.length) && (o.give.length || o.sum > 0) && (o.take.length || o.sum < 0);
  function asked(r) {  // пропонують мені
    const o = r.game.offer;
    return `<header style="background:${DEEP[o.i]}">${badge(o.i)}<div><b>${name(r, o.i)}</b><span>пропонує обмін</span></div></header>${sides(r, o)}
      <div class="two"><button data-dn="no">Відмовити</button><button class="main" data-dn="yes">Згода</button></div>`;
  }
  function compose(r) {
    const g = r.game, others = r.seats.map((_, i) => i).filter(i => i !== r.me && !g.out[i]);
    return `<header style="background:${DEEP[swap.to]}">${others.map(i => `<button class="${i === swap.to ? "on" : ""}" data-dn="with" data-c="${i}" aria-label="${name(r, i)}">${badge(i)}</button>`).join("")}<div><b>Обмін</b><span>${name(r, swap.to)}</span></div></header>
      <div class="sides"></div><div class="cash"><button data-dn="less" aria-label="Менше на 10">−</button><label><span>Доплата</span><input type="range" step="10" min="${-Math.floor(Math.max(0, g.cash[swap.to]) / 10) * 10}" max="${Math.floor(g.cash[r.me] / 10) * 10}" aria-label="Доплата"></label><button data-dn="more" aria-label="Більше на 10">+</button></div>
      <div class="two"><button data-dn="close">Назад</button><button class="main" data-dn="send">Надіслати</button></div>`;
  }
  function tune(r, el) {  // те, що міняється, поки складаєш обмін: повзунок при цьому не перемальовується
    const bar = el.querySelector("input"), o = {...swap, i: r.me};
    swap.sum = o.sum = Math.max(+bar.min, Math.min(+bar.max, swap.sum));
    bar.value = swap.sum;
    el.querySelector(".sides").innerHTML = sides(r, o, true);
    el.querySelector(".cash span").textContent = swap.sum > 0 ? "Твоя доплата" : swap.sum < 0 ? "Доплата тобі" : "Без доплати";
    el.querySelector(".main").disabled = !ready(swap);
  }
  function choose(r, c) {  // клітинка додається до обміну або прибирається з нього
    const g = r.game, own = g.owner[c], side = own === r.me ? "give" : "take";
    if (own == null || !g.loose.includes(c)) return false;
    if (side === "take" && own !== swap.to) Object.assign(swap, {to: own, take: [], sum: 0});
    swap[side] = swap[side].includes(c) ? swap[side].filter(x => x !== c) : [...swap[side], c];
    return true;
  }

  function deed(r) {
    const old = brd.querySelector(".deed"), g = r.game, ask = r.phase === "play" && !busy && g.offer && g.offer.to === r.me;
    if (info == null && !swap && !ask) {
      if (old) { old.classList.add("bye"); const an = Fx.pulse(old, [{opacity: 1, transform: "none"}, {opacity: 0, transform: "translateY(12px) scale(.94)"}], 150); an ? an.onfinish = () => old.remove() : old.remove(); }
      return;
    }
    const html = info != null ? sheet(r) : swap ? compose(r) : asked(r), kind = `deed ${info != null ? "" : "trade"}`, fill = el => {
      if (el._h !== html) { el._h = html; el.innerHTML = html; el.className = kind; }
      const bar = info == null && swap && el.querySelector("input");
      if (bar) { bar.oninput = () => { swap.sum = Math.abs(bar.value) < 30 ? 0 : +bar.value; tune(room, el); }; tune(r, el); }
    };
    if (old && !old.classList.contains("bye")) return fill(old);
    const el = document.createElement("div");
    fill(el);
    brd.append(el); over(el, mid.h < 360 ? 2 : 10);
    Fx.pulse(el, [{opacity: 0, transform: "perspective(700px) rotateY(-80deg) scale(.8)"}, {opacity: 1, transform: "perspective(700px) rotateY(8deg) scale(1.03)", offset: .7}, {opacity: 1, transform: "none"}], 380, {easing: "ease-out"});
  }

  function lamps(g, first) {  // район гасне: клітинки мигають, як справжнє світло
    const off = new Set(g.area_dark), was = dark;
    dark = off;
    if (first || !was) return;
    for (const el of brd.querySelectorAll("[data-tile]")) {
      const a = g.cells[+el.dataset.tile][2];
      if (was.has(a) === off.has(a)) continue;
      Fx.pulse(el, off.has(a) ? [{filter: "brightness(2.2)"}, {filter: "brightness(.7)", offset: .2}, {filter: "brightness(1.9)", offset: .42}, {filter: "none"}] : [{filter: "brightness(.6)"}, {filter: "brightness(2)", offset: .35}, {filter: "brightness(.9)", offset: .5}, {filter: "none"}], 800);
    }
  }

  function draw(r, opt = {}) {
    const g = r.game, mine = !opt.quiet && r.phase === "play" && g.actors.includes(r.me), kinds = new Set(g.moves.map(m => m.a));
    const pick = a => new Set(mine ? g.moves.filter(m => m.a === a).map(m => m.c) : []), up = pick("up"), sell = pick("sell");
    if (!mine || !g.can_offer) swap = null;
    brd.classList.toggle("swapping", !!swap);
    const free = new Set(swap ? g.loose : []), inside = new Set(swap ? [...swap.give, ...swap.take] : []);
    r.seats.forEach((s, i) => {
      const el = app.querySelector(`.purse[data-seat="${i}"]`), cash = el.querySelector("span"), small = el.querySelector("small");
      el.classList.toggle("act", r.phase === "play" && (opt.quiet ? opt.who === i : g.actors.includes(i)));
      el.classList.toggle("out", !!g.out[i]);
      if (g.out[i]) { cash.textContent = "вибув"; cash._n = null; } else Fx.count(cash, g.cash[i]);
      small.textContent = g.out[i] ? "" : trouble(r, i);
      const has = el.querySelector(".has"), what = g.out[i] ? "" : g.dark[i] ? "Без світла" : g.gen[i] ? "Є генератор" : "";
      has.className = `has ${what && (g.dark[i] ? "moon" : "bolt")}`; has.title = what;
      if (what) { has.setAttribute("role", "img"); has.setAttribute("aria-label", what); } else has.removeAttribute("role");
    });
    for (const el of brd.querySelectorAll("[data-tile]")) {
      const i = +el.dataset.tile, [, , area, price] = g.cells[i], own = g.owner[i], off = g.area_dark.includes(area), lv = g.level[i];
      el.className = `tile ${edge(i)} ${off ? "off" : ""} ${up.has(i) ? "up" : ""} ${sell.has(i) ? "sell" : ""} ${info === i ? "open" : ""} ${own != null ? "own" : ""} ${swap && !free.has(i) ? "dim" : ""} ${inside.has(i) ? "in" : ""}`;
      if (own != null) { el.style.setProperty("--own3", PALE[own]); el.style.setProperty("--own4", FULL[own]); el.style.setProperty("--rent", tint(own)); }
      const tag = el.querySelector(".tag"), sum = own != null && !off && area === UTIL ? `×${g.rents[i][g.cells.filter((x, k) => x[2] === UTIL && g.owner[k] === own).length - 1]}` : money(own != null ? (off ? 0 : g.rent[i]) : price).replace(/(\d\D\d{3}).+/, "$1"), st = el.querySelector(".stars");
      if (tag.textContent !== sum) { const had = tag.textContent; tag.textContent = sum; if (had) Fx.pulse(tag, [{filter: "brightness(1.9)"}, {filter: "none"}], 600); }
      if (st.children.length !== lv) {
        const more = lv > st.children.length;
        st.innerHTML = "<i></i>".repeat(lv);
        if (more && prev) { const m = Fx.mid(st.lastElementChild); Fx.pulse(st.lastElementChild, [{transform: "scale(5) rotate(-140deg)", opacity: 0}, {transform: "none", opacity: 1, offset: .7}, {transform: "scale(1.4)", offset: .85}, {transform: "none"}], 520); setTimeout(() => Fx.sparks(m.x, m.y, 14, {v: 130}), 360); }
      }
    }
    if (!opt.still) g.pos.forEach((p, i) => {
      tokens[i].style.display = g.out[i] ? "none" : "";
      tokens[i].classList.toggle("act", r.phase === "play" && g.actors.includes(i));
      const to = setTok(i, stand(p, i, g.pos.map((q, k) => k).filter(k => g.pos[k] === p && !g.out[k])));
      if (opt.fast || !tokens[i]._pose) Fx.put(tokens[i], to); else Fx.fly(tokens[i], to, {ms: 620, lift: .3, arc: 5 * U, ease: "io"});
    });
    lamps(g, opt.fast);
    deed(r);
    brd.querySelector(".round").textContent = `Коло ${g.round} з ${g.rounds}`;
    const feed = g.log.filter(e => !opt.upto || e.n <= opt.upto), box = brd.querySelector(".tick"), html = feed.slice(-9).map(e => `<p>${line(r, e)}</p>`).join("") || "<p>Купуй компанії, збирай групи, бери оренду.</p>";
    if (box._h !== html) { box._h = html; box.innerHTML = html; Fx.pulse(box.lastElementChild, [{opacity: 0, transform: "translateY(10px)"}, {opacity: 1, transform: "none"}], 240); }
    if (mine) for (const d of brd.querySelector(".dice").children) { d.getAnimations().forEach(a => a.effect.getTiming().fill === "forwards" && a.cancel()); d.style.opacity = 0; }  // кубики не лежать на кнопках
    const c = g.pos[r.me], btn = [];
    let head = "", sub = "";
    if (opt.quiet) head = opt.head || "";
    else if (g.offer) {
      const o = g.offer;
      if (o.to === r.me) head = "Тобі пропонують обмін";
      else { head = o.i === r.me ? `${name(r, o.to)} думає` : `${name(r, o.i)} пропонує обмін`; sub = o.i === r.me ? "Чекаємо на відповідь" : `Відповідає ${name(r, o.to)}`; }
    } else if (mine && g.phase === "buy") {
      head = g.cells[c][1]; sub = `${g.areas[g.cells[c][2]]}, оренда ${g.cells[c][2] === UTIL ? "за кубиками" : money(g.rents[c][0])}`;
      btn.push(`<button data-dn="skip">Не купувати</button>`, `<button class="main" data-dn="buy">Купити, ${money(g.cells[c][3])}</button>`);
    } else if (mine && g.phase === "debt") { head = `Бракує ${money(-g.cash[r.me])}`; sub = "Обери на полі, що продати"; }
    else if (mine && g.dark[r.me]) {
      head = "Ти без світла"; sub = kinds.has("pay") || kinds.has("gen") ? "Заплати й ходи або пропусти хід" : "Цей хід доведеться пропустити";
      btn.push(`<button data-dn="wait">Чекати</button>`);
      if (kinds.has("gen")) btn.push(`<button class="main" data-dn="gen">Генератор</button>`);
      else if (kinds.has("pay")) btn.push(`<button class="main" data-dn="pay">${money(g.out_cost)}</button>`);
    } else if (mine) {
      head = "Твій хід"; sub = up.size ? "Група зібрана: торкнись її, щоб відкрити філію" : "";
      if (g.can_offer && g.loose.length) btn.push(`<button data-dn="swap">Обмін</button>`);
      btn.push(`<button class="main" data-dn="roll">Кинути кубики</button>`);
    } else if (r.phase === "play") head = `${name(r, g.turn)} ходить`;
    say(r, head, sub, btn.join(""), !!opt.quiet);
    if (mine && !wasMine) Sound.play("turn");
    if (!opt.quiet) wasMine = mine;
  }

  // ---------- кубики ----------
  /* Справжній об'ємний кубик на CSS: обертання рахуємо матрицями, тож рух плавний на будь-якому екрані. */
  const FACES = [[1, 0, 0, 1], [3, 0, 90, 3], [2, -90, 0, 2], [5, 90, 0, 5], [4, 0, -90, 4], [6, 0, 180, 6]];  // очки, повороти грані X і Y
  const PIPS = {1: [4], 2: [2, 6], 3: [2, 4, 6], 4: [0, 2, 6, 8], 5: [0, 2, 4, 6, 8], 6: [0, 2, 3, 5, 6, 8]};
  const mul = (a, b) => [0, 1, 2].map(i => [0, 1, 2].map(k => a[i][0] * b[0][k] + a[i][1] * b[1][k] + a[i][2] * b[2][k]));
  function turn(x, y, z, deg) {  // поворот довкола осі
    const l = Math.hypot(x, y, z), a = deg * Math.PI / 180, c = Math.cos(a), s = Math.sin(a), t = 1 - c;
    x /= l; y /= l; z /= l;
    return [[t * x * x + c, t * x * y - s * z, t * x * z + s * y], [t * x * y + s * z, t * y * y + c, t * y * z - s * x], [t * x * z - s * y, t * y * z + s * x, t * z * z + c]];
  }
  const css3 = m => `matrix3d(${[m[0][0], m[1][0], m[2][0], 0, m[0][1], m[1][1], m[2][1], 0, m[0][2], m[1][2], m[2][2], 0, 0, 0, 0, 1].map(v => v.toFixed(5)).join()})`;
  const face = f => mul(turn(0, 1, 0, f[2]), turn(1, 0, 0, f[1])), LIGHT = [-.2, -.34, .92];
  const shadeOf = (m, f) => { const q = mul(m, face(f)), d = q[0][2] * LIGHT[0] + q[1][2] * LIGHT[1] + q[2][2] * LIGHT[2]; return Math.min(.62, Math.max(0, .58 - .62 * d)); };  // грань, відвернута від лампи, темніша

  function throwDice(pair, mine) {
    const box = brd.querySelector(".dice");
    box.innerHTML = "";
    Sound.play("roll");
    pair.forEach((n, i) => {
      const el = document.createElement("div");
      el.className = "die"; el.setAttribute("role", "img"); el.setAttribute("aria-label", n);
      el.innerHTML = `<i class="sh"></i><div class="cube">${FACES.map(f => `<b class="in" style="transform:rotateY(${f[2]}deg) rotateX(${f[1]}deg) translateZ(var(--in))"></b><b style="transform:rotateY(${f[2]}deg) rotateX(${f[1]}deg) translateZ(var(--half))">${PIPS[f[0]].map(k => `<i class="${f[0] === 1 ? "red" : ""}" style="left:${24 + k % 3 * 26}%;top:${24 + Math.floor(k / 3) * 26}%"></i>`).join("")}<u></u></b>`).join("")}</div>`;
      box.append(el);
      const cube = el.lastElementChild, shades = [...cube.querySelectorAll("u")];
      const end = {x: mid.x + mid.w * (.31 + i * .38) + Fx.rnd(-5, 5), y: mid.y + mid.h * (.43 + i * .05) + Fx.rnd(-6, 6)}, from = {x: mid.x + mid.w * (mine ? .5 + i * .2 : .5 - i * .2), y: mine ? mid.y + mid.h + 12 * U : mid.y - 12 * U};
      // лягає потрібною гранню догори, трохи боком, щоб було видно об'єм
      const f = FACES.find(x => x[0] === n), up = mul(turn(1, 0, 0, -f[1]), turn(0, 1, 0, -f[2])), rest = mul(mul(turn(1, 0, 0, -13), turn(0, 1, 0, i ? -12 : 12)), mul(turn(0, 0, 1, Fx.rnd(-14, 14)), up));
      el.style.transform = `translate(${end.x}px,${end.y}px)`; cube.style.transform = css3(rest); shades.forEach((u, k) => { u.style.opacity = shadeOf(rest, FACES[k]); });
      if (Fx.calm) return;
      const ms = 820 + i * 90, N = 54, move = [], shadow = [], spin = [], dim = FACES.map(() => []), dx = end.x - from.x, dy = end.y - from.y, side = Fx.rnd(-60, 60), roll = Fx.rnd(660, 800);
      const bounce = t => t < .42 ? Math.sin(t / .42 * Math.PI) : t < .7 ? .42 * Math.sin((t - .42) / .28 * Math.PI) : t < .88 ? .14 * Math.sin((t - .7) / .18 * Math.PI) : 0;
      for (let k = 0; k <= N; k++) {
        const t = k / N, q = 1 - (1 - t) ** 2, h = bounce(t), rock = t > .88 ? 5 * Math.sin((t - .88) / .12 * Math.PI * 2) * (1 - t) / .12 : 0;
        move.push({transform: `translate(${from.x + dx * q}px,${from.y + dy * q - h * 11 * U}px) scale(${1 + h * .28})`});
        shadow.push({transform: `translateY(${h * 11 * U}px) scale(${1 - h * .3})`, opacity: 1 - h * .6});
        const m = mul(mul(turn(-dy, dx, 0, -roll * (1 - q) + rock), turn(0, 0, 1, side * (1 - q))), rest);  // котиться туди, куди летить
        spin.push({transform: css3(m)});
        FACES.forEach((x, w) => dim[w].push({opacity: shadeOf(m, x)}));
      }
      el.animate(move, {duration: ms}); el.firstElementChild.animate(shadow, {duration: ms}); cube.animate(spin, {duration: ms});
      shades.forEach((u, k) => u.animate(dim[k], {duration: ms}));
    });
    return Fx.wait(980);
  }

  // ---------- хід: кубики, фішка клітинками, потім наслідки ----------
  async function play(r, fresh) {
    const g = r.game, e = [...fresh].reverse().find(x => x.k === "roll");
    busy = true; info = swap = null;
    if (e) {
      const who = e.i, el = tokens[who];  // дорогою фішка йде сама, поруч з іншими стане вже наприкінці
      draw({...r, game: {...prev, cells: g.cells, moves: []}}, {quiet: true, who, head: who === r.me ? "Кидаєш кубики" : `${name(r, who)} кидає кубики`, upto: e.n - 1, still: true});
      await throwDice(e.dice, who === r.me);
      if (room !== r || !brd.isConnected) return release();
      let left = fresh.some(x => x.k === "fuse") ? 0 : e.dice[0] + e.dice[1], p = prev.pos[who];
      const ms = Math.max(105, Math.min(170, 1150 / Math.max(1, left)));
      while (left--) {
        p = (p + 1) % ALL;
        await Fx.fly(el, setTok(who, stand(p, who)), {ms, lift: .16, arc: 2.2 * U, ease: "io"});
        Fx.pulse(el.lastElementChild, [{transform: "scale(1.12,.86)"}, {transform: "none"}], 110);
        Sound.play(left ? "step" : "land", who === r.me ? 1 : .5);
        if (!brd.isConnected) return release();
      }
      setTimeout(() => { const box = brd.querySelector(".dice"); if (box) for (const d of box.children) Fx.pulse(d, [{opacity: 1}, {opacity: 0}], 300, {fill: "forwards"}); }, 1100);
    }
    const old = prev;
    seen = g.steps; prev = g;
    effects(r, fresh, old);
    draw(r, {quiet: true, who: g.turn, head: app.querySelector(".words b").textContent});
    await Fx.wait(e ? 260 : 60);
    release();
  }

  const purse = i => Fx.mid(app.querySelector(`.purse[data-seat="${i}"]`));
  function gain(i, d) {
    const el = app.querySelector(`.purse[data-seat="${i}"]`), f = document.createElement("em");
    if (!d || !el) return;
    f.className = d > 0 ? "plus" : ""; f.textContent = (d > 0 ? "+" : "−") + Math.abs(d);
    el.append(f);
    const an = Fx.pulse(f, [{opacity: 0, transform: "translateY(0)"}, {opacity: 1, transform: "translateY(26px)", offset: .2}, {opacity: 1, transform: "translateY(30px)", offset: .75}, {opacity: 0, transform: "translateY(38px)"}], 1500, {easing: "ease-out"});
    an ? an.onfinish = () => f.remove() : setTimeout(() => f.remove(), 1500);
  }
  function effects(r, fresh, old) {
    const g = r.game, bank = Fx.mid(brd.querySelector(".mid"));
    r.seats.forEach((_, i) => gain(i, g.cash[i] - old.cash[i]));
    for (const e of fresh) {
      const tile = e.c != null && brd.querySelector(`[data-tile="${e.c}"]`), me = purse(e.i), loud = e.i === r.me || e.to === r.me ? 1 : .35;  // чужі справи звучать тихіше
      if (e.k === "rent") { Fx.coins(me, purse(e.to), 8); Sound.play(e.to === r.me ? "coin" : "pay", loud); if (e.i === r.me) buzz("medium"); }
      else if (e.k === "buy") { Fx.coins(me, Fx.mid(tile), 6); Sound.play("buy", loud); tile.style.zIndex = 9; setTimeout(() => { tile.style.zIndex = ""; }, 460); Fx.pulse(tile, [{transform: "none"}, {transform: "scale(1.22)", offset: .4}, {transform: "none"}], 440); const m = Fx.mid(tile); setTimeout(() => Fx.sparks(m.x, m.y, 16, {v: 150}), 380); }
      else if (e.k === "sell") { Fx.coins(Fx.mid(tile), me, 6); Sound.play("coin", loud); }
      else if (e.k === "up") Sound.play("build", loud);
      else if (e.k === "deal") {
        for (const c of [...e.give, ...e.take]) Fx.pulse(brd.querySelector(`[data-tile="${c}"]`), [{transform: "scale(1)", filter: "brightness(1.8)"}, {transform: "scale(1.16)", filter: "brightness(1.3)", offset: .35}, {transform: "none", filter: "none"}], 700, {easing: "ease-out"});
        if (e.sum) Fx.coins(e.sum > 0 ? me : purse(e.to), e.sum > 0 ? purse(e.to) : me, 8);
        Sound.play("buy", loud);
        notice(`<b>Обмін відбувся</b><small>${name(r, e.i)} ${e.i === r.me ? "отримуєш" : "отримує"}</small><div>${chips(g, e.take, -e.sum)}</div><small>${name(r, e.to)} ${e.to === r.me ? "отримуєш" : "отримує"}</small><div>${chips(g, e.give, e.sum)}</div>`, "swapped", .4, 2600);
      } else if (e.k === "no_deal" && e.i === r.me) { Sound.play("tap"); notice(`<b>Відмова</b><small>${name(r, e.to)}: обмін не підходить</small>`, "", .5, 1700); }
      else if (e.k === "bill" || e.k === "out_pay") { Fx.coins(me, bank, 7); Sound.play("pay", loud); }
      else if (e.k === "lap") { Fx.coins(bank, me, 7); Sound.play("lap", loud); cheer = performance.now() + 1600; }
      else if (e.k === "dark" || e.k === "fuse") { Sound.play("dark", loud); Fx.shake(brd, 6); const m = Fx.mid(tokens[e.i]); Fx.sparks(m.x, m.y, 26, {colors: ["#cfe4ff", "#8fb8ff", "#ffffff"]}); if (e.i === r.me) buzz("heavy"); }
      else if (e.k === "news") {
        card(r, e); Sound.play("news", loud);
        if (e.code === "outage") { setTimeout(() => Sound.play("dark", loud), 260); buzz("medium"); }
        else if (e.sum) { e.sum > 0 ? Fx.coins(bank, me, 7) : Fx.coins(me, bank, 7); setTimeout(() => Sound.play(e.sum > 0 ? "coin" : "pay", loud), 260); }
      } else if (e.k === "lit") Sound.play("light", loud);
    }
  }
  function notice(html, cls = "", top = .2, ms = 2100) {  // папірець на пару секунд
    const el = document.createElement("div");
    el.className = `paper ${cls}`; el.innerHTML = html;
    brd.append(el); over(el, mid.h * top, 14);
    const an = Fx.pulse(el, [{opacity: 0, transform: "perspective(600px) translateY(40px) rotateX(-85deg) scale(.7)"}, {opacity: 1, transform: "perspective(600px) translateY(-4px) rotateX(10deg) scale(1.05)", offset: .16}, {opacity: 1, transform: "none", offset: .24},
      {opacity: 1, transform: "none", offset: .88}, {opacity: 0, transform: "translateY(-24px) scale(.95)"}], ms, {easing: "ease-out"});
    an ? an.onfinish = () => el.remove() : setTimeout(() => el.remove(), 1800);
  }
  function card(r, e) {
    const plain = {outage: `${r.game.areas[e.area]} без світла`, start: "Одразу на «Старт»", gen: "Генератор твій. Стане в пригоді"};
    notice(`${pic(e.code === "outage" ? ["dark"] : e.code === "start" ? ["start"] : ["news"])}<small>${name(r, e.i)}</small><b>${plain[e.code] || NEWS[e.code]}</b>${e.sum ? `<em class="${e.sum > 0 ? "plus" : ""}">${e.sum > 0 ? "+" : "−"}${money(Math.abs(e.sum))}</em>` : ""}`, e.code === "outage" ? "bad" : "");
  }

  return {
    title: "Дніпрополія", players: "2–4 гравці", line: "Компанії Дніпра, 20 кіл", invite: "Зіграймо в «Дніпрополію», поки темно", bots: [1, 2, 3], art: ["wide", "tall", Fx.fest ? "nook" : "nook_day", Fx.fest ? "balls" : "chip", "coin"],
    rules: ["Купуй компанії й місця, на які стаєш. Хто стане на твоє, платить оренду.", "Зібрав усю групу одного кольору — оренда подвійна, і в ній можна відкривати філії.",
      "Філія відкривається раз за хід: торкнись своєї клітинки. На клітинці їх буває до трьох.", "Транспорт і комунальні без філій, вони дорожчають, коли їх у тебе кілька.", "Бракує клітинки до групи — перед кидком запропонуй обмін: клітинки, гроші або все разом.",
      "Група без світла оренди не приносить. Потрапив у темряву — плати, вмикай генератор або пропускай хід.", "Після 20 кіл перемагає той, у кого найбільше грошей разом з усім купленим."],
    show(r, first, resized) {
      const g = r.game;
      if (first || !prev) { mount(r); prev = null; seen = g.steps; wasMine = false; Fx.load(this.art); }
      else if (resized) size();
      const fresh = g.log.filter(e => e.n > seen);
      if (prev && fresh.length) { play(r, fresh); return false; }
      draw(r, {fast: first || resized || !prev});
      seen = g.steps; prev = g;
      return true;
    },
    result(r) {
      const g = r.game, i = g.winner, rest = r.seats.map((_, k) => k).filter(k => !g.out[k]).sort((a, b) => g.worth[b] - g.worth[a]);
      const text = `<ol class="rank">${rest.map(k => `<li class="${k === r.me ? "me" : ""}">${badge(k)}<b>${name(r, k)}</b><span>${money(g.worth[k])}</span></li>`).join("")}</ol>`;
      return i === r.me ? ["Перемога", text, false] : [`${name(r, i)} перемагає`, text, true];
    },
    tap(t) {
      const c = t.closest("[data-tile]"), b = t.closest("[data-dn]");
      if (busy) return;
      if (b) {
        const d = b.dataset.dn, g = room.game;
        if (d === "close") { if (info != null) info = null; else swap = null; return draw(room); }
        if (d === "swap") {
          const others = room.seats.map((_, i) => i).filter(i => i !== room.me && !g.out[i]);
          info = null; swap = {to: others.find(i => g.loose.some(c => g.owner[c] === i)) ?? others[0], give: [], take: [], sum: 0};
          Sound.play("tap"); return draw(room);
        }
        if (d === "with") { if (+b.dataset.c !== swap.to) Object.assign(swap, {to: +b.dataset.c, take: [], sum: 0}); return draw(room); }
        if (d === "less" || d === "more") { swap.sum += d === "more" ? 10 : -10; return draw(room); }
        if (d === "send") { const m = {a: "offer", ...swap}; if (ready(m)) { b.disabled = true; move(m); } return; }
        return move(b.dataset.c ? {a: b.dataset.dn, c: +b.dataset.c} : {a: b.dataset.dn});
      }
      const chip = t.closest("[data-chip]");
      if (swap && info == null && (c || chip)) { if (choose(room, +(chip ? chip.dataset.chip : c.dataset.tile))) { Sound.play("tap"); draw(room); } return; }
      if (c) { info = info === +c.dataset.tile ? null : +c.dataset.tile; Sound.play("tap"); return draw(room); }
      if (info != null && !t.closest(".deed")) { info = null; draw(room); }
    },
  };
})();
