"use strict";
/* Каркас: зв'язок, лобі, запрошення, рамка столу. Самі ігри — durak.js, checkers.js, dnipro.js. */
const tg = window.Telegram && window.Telegram.WebApp;
const app = document.getElementById("app"), toastEl = document.getElementById("toast");
const GAMES = {durak: Durak, checkers: Checkers, dnipro: Dnipro};
const params = new URLSearchParams(location.search);
const LONG = 20000;  // стільки шукаємо, перш ніж порадити бота

let ws, retry = 0, stopped = false, joinCode = params.get("room") || "";
let me = {bot: "", grp: ""}, power = {dark: true, eta: ""}, online = 1, queue = {}, waiting = "", waitFrom = 0, panel = "";
let room = null, next = null, busy = false, endsAt = 0, chosen = "durak";
try { chosen = localStorage.getItem("game") in GAMES ? localStorage.getItem("game") : chosen; } catch (e) {}

const esc = s => String(s).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const send = m => ws && ws.readyState === 1 && ws.send(JSON.stringify(m));
const buzz = k => { try { k === "win" ? tg.HapticFeedback.notificationOccurred("success") : tg.HapticFeedback.impactOccurred(k); } catch (e) {} };
const plural = (n, a, b, c) => n % 10 === 1 && n % 100 !== 11 ? a : n % 10 > 1 && n % 10 < 5 && (n % 100 < 12 || n % 100 > 14) ? b : c;
const name = (r, i) => i === r.me ? "Ти" : esc(r.seats[i].name);
const others = r => r.seats.map((_, k) => (r.me + k) % r.seats.length).slice(1);
const trouble = (r, i) => { const s = r.seats[i]; return s.left ? "вийшов, грає бот" : s.auto ? "грає бот" : s.away ? "зник зв'язок" : ""; };
const move = m => { buzz("light"); send({t: "move", m}); };

// ---------- зв'язок ----------
function connect() {
  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => ws.send(JSON.stringify({init: tg.initData, room: joinCode}));
  ws.onmessage = e => { retry = 0; got(JSON.parse(e.data)); };
  ws.onclose = () => {
    if (stopped) return;
    if (retry === 1) toast("Зв'язок зник. Партія чекає, під'єднуюся…", 4000);
    setTimeout(connect, Math.min(8000, 400 * 2 ** retry++));
  };
}

function got(m) {
  if (m.t === "hello") { me = m; setPower(m.power, true); joinCode = ""; }
  else if (m.t === "power") setPower(m);
  else if (m.t === "toast") toast(m.text);
  else if (m.t === "denied") stop("Не вдалося впізнати тебе", "Закрий це вікно й відкрий гру знову кнопкою в боті.");
  else if (m.t === "moved") stop("Гру відкрито в іншому вікні", "Продовжуй там або відкрий її тут ще раз кнопкою в боті.");
  else if (m.t === "lobby") {
    online = m.online; queue = m.queue;
    if (m.waiting && !waiting) waitFrom = Date.now();
    waiting = m.waiting; room = next = null; busy = false;
    lobby();
  } else if (m.t === "room") {
    waiting = ""; panel = "";
    endsAt = m.left == null ? 0 : Date.now() + m.left * 1000;
    if (busy) next = m; else show(m);
  }
}

function stop(title, text) {
  stopped = true;
  app.innerHTML = `<div class="blank"><h1>${title}</h1><p>${text}</p></div>`;
}

function setPower(p, first) {
  const lit = power.dark && !p.dark;
  power = p;
  document.body.classList.toggle("dark", p.dark);
  Fx.light(p.dark);
  scene(document.body.dataset.scene || "");
  if (first) return;
  if (lit) { toast(room ? "Світло дали. Партія триває." : "Світло дали", 5000); buzz("win"); Sound.play("light");
    Fx.pulse(document.querySelector("#desk .night"), [{opacity: 1}, {opacity: .35, offset: .2}, {opacity: .8, offset: .45}, {opacity: 0}], 1100); }
  if (!room) lobby();
}

function scene(kind) {  // «Дніпрополія» грається на своєму полі, решта — на тлі міста
  document.body.dataset.scene = kind;
  const c = kind === "dnipro" ? "#0f1a2c" : power.dark ? "#0c1526" : "#1a2b4d";
  try { tg.setHeaderColor(c); tg.setBackgroundColor(c); } catch (e) {}
}

let toastTimer;
function toast(text, ms = 3000) {
  toastEl.textContent = text; toastEl.classList.add("on");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => toastEl.classList.remove("on"), ms);
}

const soundBtn = () => `<button class="sound" data-do="sound" aria-label="${Sound.on ? "Вимкнути звук" : "Увімкнути звук"}">
  <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9v6h4l6 5V4L7 9z" fill="currentColor"/><path d="${Sound.on ? "M16 8q3 4 0 8M19 5q5 7 0 14" : "M16 9l6 6M22 9l-6 6"}"
  fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></button>`;

// ---------- лобі ----------
function status() {
  if (power.dark && power.eta) return `<p>Світла немає, дадуть близько</p><h1 class="clock">${esc(power.eta)}</h1>`;
  if (power.dark) return `<h1>Світла немає</h1><p>Коли дадуть, невідомо</p>`;
  return `<h1>Світло є</h1><p>${!Fx.fest ? "Пограти можна й так" : Fx.month === 12 ? "Скоро Новий рік" : "З Новим роком, Дніпре"}</p>`;
}
/* Гірлянда над вікнами: чотири провиси, лампочки мерехтять самі (style.css), режим — body[data-lights]. */
const bulbs = !Fx.fest ? "" : (() => {
  const ends = [-4, 25, 50, 75, 104], colors = ["#ffd98a", "#ff7a62", "#ffd98a", "#8fd0a8", "#ffd98a", "#7fb6f2"], dots = [];
  let d = "";
  for (let k = 0; k < 4; k++) {
    const a = ends[k], b = ends[k + 1];
    d += `M${a} 2Q${(a + b) / 2} 42 ${b} 2`;
    for (let i = 0; i < 7; i++) { const t = (i + .5) / 7; dots.push([a + (b - a) * t, 2 + 80 * t * (1 - t)]); }
  }
  return `<div class="bulbs" aria-hidden="true"><svg viewBox="0 0 100 44" preserveAspectRatio="none"><path d="${d}" vector-effect="non-scaling-stroke"/></svg>${dots.map(([x, y], i) =>
    `<i style="left:${x.toFixed(1)}%;top:${y.toFixed(1)}px;--c:${colors[i % 6]};--i:${i}"></i>`).join("")}</div>`;
})();

function shell(body, foot, cls = "") {
  scene("");
  const again = app.querySelector(".lobby");
  app.innerHTML = `<div class="lobby ${again ? "" : "enter"} ${cls}"><header><div>${status()}</div>${soundBtn()}</header>${bulbs}${body}<div class="foot">${foot}</div></div>`;
}

function lobby() {
  back(!!panel);
  Fx.garland(waiting ? "chase" : "");
  Fx.light(power.dark);
  const list = Object.entries(GAMES).map(([k, g]) => {
    const n = (queue[k] || 0) - (waiting === k ? 1 : 0);  // себе не рахуємо
    return `<button class="game ${k === chosen ? "on" : ""}" data-game="${k}" aria-pressed="${k === chosen}"><span class="pic" style="background-image:url(art/win_${k}.webp)" aria-hidden="true"></span>
      <span class="about"><b>${g.title}</b><span class="line">${g.line}</span><span>${n ? `<em>${n} ${plural(n, "шукає", "шукають", "шукають")}<span class="line"> суперника</span></em>` : g.players}</span></span></button>`;
  }).join("");
  const g = GAMES[waiting || chosen], rest = online - 1;
  if (waiting) {
    const long = Date.now() - waitFrom > LONG;
    return shell(`<div class="list hunt">${list}</div>`, `<h2>${long ? "Поки нікого немає" : "Шукаємо суперника"}</h2>
      <p>${long ? "Пошук триває. Можна не чекати й зіграти з ботом." : "Спершу з твоєї черги, потім з усього Дніпра."}</p>
      ${long ? `<div class="row"><button data-do="invite">Покликати друга</button><button class="main" data-do="bots">Грати з ботом</button></div>` : ""}
      <button data-do="cancel">Зупинити пошук</button>`);
  }
  if (panel === "rules") return shell(`<div class="rules"><h2>${g.title}: правила</h2><ul>${g.rules.map(x => `<li>${x}</li>`).join("")}</ul></div>`, `<button data-do="home">Назад</button>`);
  if (panel === "bots") return shell(`<div class="list">${list}</div>`, `<h2>Скільки ботів за столом?</h2>
    <div class="row">${g.bots.map(n => `<button data-do="bot" data-n="${n}">${n} ${plural(n, "бот", "боти", "ботів")}</button>`).join("")}</div><button data-do="home">Назад</button>`);
  shell(`<div class="list">${list}</div>`, `<p>${rest > 0 ? `Зараз тут ще ${rest} ${plural(rest, "людина", "людини", "людей")}` : "Зараз тут лише ти"}<button class="link" data-do="rules">Правила</button></p>
    <div class="row"><button class="${rest > 0 ? "" : "main"}" data-do="bots">Грати з ботом</button><button class="${rest > 0 ? "main" : ""}" data-do="find">Знайти суперника</button></div>
    <button data-do="invite">Покликати друга</button>`);  // золота та кнопка, що зараз спрацює; місцями вони не міняються
}

function waitRoom(r) {
  Fx.garland("chase");
  const host = r.me === 0, n = r.seats.length, g = GAMES[r.name];
  shell(`<div class="rules"><h2>${g.title}</h2><ul class="people">${r.seats.map((s, i) => `<li>${name(r, i)}</li>`).join("")}${"<li class='empty'>Вільне місце</li>".repeat(r.max - n)}</ul></div>`,
    `${host ? (n > 1 ? "" : `<p>Надішли запрошення. Почнеш, коли хтось прийде.</p>`) : `<p>Партію почне ${esc(r.seats[0].name)}.</p>`}
    ${host && n > 1 ? `<button class="main" data-do="start">Почати, ${n} ${plural(n, "гравець", "гравці", "гравців")}</button>` : ""}
    ${n < r.max ? `<button class="${n < 2 ? "main" : ""}" data-do="share">Надіслати запрошення</button>` : ""}
    <button data-do="leave">Вийти</button>`);
}

function share() {
  if (!me.bot) return toast("Посилання ще готується, спробуй за хвилину");
  const url = `https://t.me/${me.bot}?start=g_${room.code}`;
  tg.openTelegramLink(`https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(GAMES[room.name].invite)}`);
}

// ---------- партія ----------
function show(r) {
  const first = !room || room.code !== r.code || room.phase !== "play" || !app.querySelector(".game");
  room = r;
  back(true);
  if (r.phase === "wait") return waitRoom(r);
  if (first) Fx.garland("");
  if (GAMES[r.name].show(r, first) && r.phase === "over") finish(r);
}

/* Гра показала анімацію — беремо найсвіжіший стан, що прийшов за цей час. */
function release() {
  busy = false;
  const n = next || room;
  next = null;
  if (n) show(n);
}

/* Рамка столу будується один раз на партію, далі міняються лише слова й кнопки. */
function frame(kind, top, stage, bottom = "") {
  scene(kind);
  app.innerHTML = `<div class="game ${kind}"><div class="top">${top}</div><div class="stage">${stage}</div>
    <div class="say"><div class="words"><b></b><small></small></div><div class="acts"></div>${soundBtn()}</div>
    <div class="time"><div></div></div><div class="bottom">${bottom}</div></div>`;
}
function say(r, head, sub = "", btn = "", quiet = false) {
  const box = app.querySelector(".say"), w = box.firstElementChild, acts = w.nextElementSibling, mine = !quiet && r.phase === "play" && r.game.actors.includes(r.me);
  if (w._t !== head + sub) {
    w._t = head + sub;
    w.innerHTML = `<b>${head}</b>${sub ? `<small>${sub}</small>` : ""}`;
    Fx.pulse(w, [{opacity: 0, transform: "translateY(6px)"}, {opacity: 1, transform: "none"}], 220, {easing: "ease-out"});
  }
  if (acts._t !== btn) {
    acts._t = btn; acts.innerHTML = btn;
    for (const [i, b] of [...acts.children].entries()) Fx.pulse(b, [{opacity: 0, transform: "scale(.8)"}, {opacity: 1, transform: "scale(1.04)", offset: .7}, {opacity: 1, transform: "none"}], 260, {delay: i * 50, fill: "backwards"});
  }
  box.classList.toggle("mine", mine);
  app.querySelector(".time").style.visibility = endsAt && !quiet && r.phase === "play" ? "" : "hidden";
  clock();
}

function finish(r) {
  const [title, text, lost] = GAMES[r.name].result(r), mine = r.seats[r.me].again, asked = r.seats.some((s, i) => i !== r.me && s.again), old = app.querySelector(".end");
  if (old) old.remove();
  app.insertAdjacentHTML("beforeend", `<div class="end ${old ? "" : "enter"} ${lost ? "lost" : ""}"><h2>${title}</h2>${asked && !mine ? "<p>Суперник хоче ще одну партію.</p>" : text ? text[0] === "<" ? text : `<p>${text}</p>` : ""}
    <button class="main" data-do="again" ${mine ? "disabled" : ""}>${mine ? "Чекаємо на решту" : "Ще партію"}</button>
    <button data-do="leave">До списку ігор</button></div>`);
  if (old) return;
  Sound.play(lost ? "lose" : "win");
  if (lost) Fx.blow();
  else { buzz("win"); Fx.garland("party"); Fx.party(); }
}

function clock() {
  const bar = app.querySelector(".time");
  if (!bar || !room || !endsAt) return;
  const k = Math.max(0, Math.min(1, (endsAt - Date.now()) / 1000 / room.turn_sec));
  bar.firstElementChild.style.transform = `scaleX(${k})`;
  bar.classList.toggle("low", k < .25);
  bar.dataset.s = Math.max(0, Math.ceil((endsAt - Date.now()) / 1000));
}
setInterval(() => { clock(); if (waiting && Date.now() - waitFrom > LONG && !app.querySelector('[data-do="bots"]')) lobby(); }, 500);

// ---------- натискання ----------
app.addEventListener("click", e => {
  const b = e.target.closest("[data-do]"), g = e.target.closest("[data-game]");
  if (g && !waiting) {
    chosen = g.dataset.game; panel = "";
    Sound.play("tap");
    try { localStorage.setItem("game", chosen); } catch (e) {}
    lobby();  // у вибраному вікні вмикається світло
    return Fx.pulse(app.querySelector("[data-game].on"), [{filter: "brightness(.45)"}, {filter: "brightness(1.15)", offset: .25}, {filter: "brightness(.7)", offset: .45}, {filter: "none"}], 380);
  }
  if (!b) { if (room && room.phase === "play") GAMES[room.name].tap(e.target); return; }
  Fx.pulse(b, [{transform: "scale(.96)"}, {transform: "none"}], 160);
  const d = b.dataset.do, game = waiting || chosen;
  if (d !== "sound") Sound.play("tap");
  if (d === "sound") { Sound.toggle(); b.outerHTML = soundBtn(); }
  else if (d === "bots" && GAMES[game].bots.length === 1) send({t: "bot", game, bots: 1});
  else if (d === "bots" && waiting) { panel = "bots"; chosen = game; send({t: "cancel"}); }
  else if (d === "bots" || d === "rules") { panel = d; lobby(); }
  else if (d === "home") { panel = ""; lobby(); }
  else if (d === "bot") send({t: "bot", game, bots: +b.dataset.n});
  else if (d === "share") share();
  else if (d === "leave") leave();
  else if (d === "find" || d === "invite") send({t: d, game});
  else send({t: d});
});

function leave() {
  if (!room) { panel = ""; return lobby(); }
  if (room.phase !== "play") return send({t: "leave"});
  const ok = yes => yes && send({t: "leave"});
  try { tg.showConfirm("Вийти з партії? За тебе дограє бот.", ok); } catch (e) { ok(confirm("Вийти з партії? За тебе дограє бот.")); }
}

function back(on) {
  try { on ? tg.BackButton.show() : tg.BackButton.hide(); } catch (e) {}
}

addEventListener("resize", () => { if (room && room.phase === "play" && !busy) GAMES[room.name].show(room, false, true); });

if (!tg || !tg.initData) stop("Гра відкривається з бота", "Натисни «Ігри» в меню бота «Світло Дніпро».");
else {
  tg.ready(); tg.expand();
  try { tg.disableVerticalSwipes(); } catch (e) {}
  try { tg.BackButton.onClick(leave); } catch (e) {}
  app.innerHTML = `<div class="blank"><p>Накриваємо стіл…</p></div>`;
  connect();
}
