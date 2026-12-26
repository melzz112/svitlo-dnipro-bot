"use strict";
/* Звуки: один файл sound.mp3, у ньому всі звуки підряд. Файл і таблицю SPOTS робить scripts/art/sounds.py. Браузер дозволяє звук лише після першого дотику. */
const Sound = (() => {
  const FILE = "sound.mp3?v=94c5df653c", SPOTS = {"roll":[[0.1,1.004],[1.194,1.006],[2.29,1.016]],"step":[[3.397,0.138],[3.624,0.138],[3.852,0.132],[4.074,0.129]],"land":[[4.293,0.813]],"tap":[[5.196,0.12],[5.405,0.094]],"hop":[[5.589,0.143],[5.822,0.162],[6.075,0.162]],"knock":[[6.327,0.202],[6.619,0.183]],"coin":[[6.892,1.311],[8.293,1.341]],"pay":[[9.724,1.362],[11.176,1.477]],"buy":[[12.743,1.459]],"build":[[14.292,1.584]],"dark":[[15.967,1.752]],"light":[[17.809,1.936]],"news":[[19.836,1.159]],"turn":[[21.084,1.359]],"lap":[[22.533,1.398]],"crown":[[24.02,1.38]],"win":[[25.49,2.807]],"lose":[[28.387,2.779]],"play":[[31.256,0.233],[31.579,0.238],[31.907,0.216]],"beat":[[32.213,0.234],[32.538,0.252]],"deal":[[32.88,0.743]],"done":[[33.713,0.59]],"take":[[34.393,0.616]],"slip":[[35.099,0.16]]};
  let ctx, out, tape = null, on = true;
  const lastPick = {}, lastAt = {};
  // мелодійні звуки не лягають купою: наступний чекає, поки попередній прозвучить, а зайві з черги відпадають
  const NOTES = new Set(["coin", "pay", "buy", "build", "dark", "light", "news", "turn", "lap", "crown"]), GAP = .26;
  let free = 0;
  try { on = localStorage.getItem("sound") !== "off"; } catch (e) {}
  let raw = on ? get() : null;

  function get() { return fetch(FILE).then(r => r.ok ? r.arrayBuffer() : Promise.reject(r.status)).catch(e => { console.warn("звуки не завантажились", e); raw = null; }); }

  function wake() {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!on || !AC) return;
    if (!ctx) {
      ctx = new AC();
      out = ctx.createDynamicsCompressor();  // кілька звуків разом не хриплять
      out.threshold.value = -10; out.ratio.value = 6; out.connect(ctx.destination);
    }
    if (ctx.state !== "running") ctx.resume().catch(() => {});
    if (!tape) {
      tape = "loading";
      raw = raw || get();
      raw.then(b => b ? new Promise((ok, no) => ctx.decodeAudioData(b, ok, no)) : null).then(b => { tape = b; raw = null; }).catch(e => { console.warn("звук", e); tape = raw = null; });
    }
  }

  function play(name, vol = 1) {
    const list = SPOTS[name];
    if (!list || !on || !ctx || ctx.state !== "running" || !tape || tape === "loading" || document.hidden) return;
    if (ctx.currentTime - (lastAt[name] || -1) < .035) return;  // той самий звук двічі в одну мить
    lastAt[name] = ctx.currentTime;
    let when = ctx.currentTime;
    if (NOTES.has(name)) {
      when = Math.max(when, free);
      if (when - ctx.currentTime > GAP * 2) return;
      free = when + GAP;
    }
    let k = Math.floor(Math.random() * list.length);
    if (list.length > 1 && k === lastPick[name]) k = (k + 1) % list.length;
    lastPick[name] = k;
    const s = ctx.createBufferSource(), g = ctx.createGain();
    s.buffer = tape; g.gain.value = vol;
    if (list.length > 1) s.playbackRate.value = .97 + Math.random() * .06;  // живе не звучить двічі однаково
    s.connect(g); g.connect(out);
    s.start(when, list[k][0], list[k][1] + .05);
  }

  addEventListener("pointerdown", wake, {passive: true});
  return {
    get on() { return on; },
    toggle() {
      on = !on;
      try { localStorage.setItem("sound", on ? "on" : "off"); } catch (e) {}
      if (on) { wake(); setTimeout(() => play("turn"), 250); }
    },
    play,
  };
})();
