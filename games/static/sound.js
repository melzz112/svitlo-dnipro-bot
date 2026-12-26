"use strict";
/* Звуки: один файл sound.mp3, у ньому всі звуки підряд. Файл і таблицю SPOTS робить scripts/art/sounds.py. Браузер дозволяє звук лише після першого дотику. */
const Sound = (() => {
  const FILE = "sound.mp3?v=637cce316c", SPOTS = {"roll":[[0.1,1.046],[1.236,1.07],[2.396,1.029]],"step":[[3.515,0.152],[3.757,0.188],[4.035,0.158],[4.282,0.165]],"hop":[[4.537,0.24],[4.867,0.239]],"knock":[[5.197,0.221],[5.507,0.224]],"coin":[[5.821,0.514],[6.425,0.579]],"pay":[[7.094,0.454],[7.638,0.494]],"buy":[[8.222,0.599]],"build":[[8.911,1.377]],"dark":[[10.378,1.014]],"light":[[11.482,1.536]],"news":[[13.107,0.473]],"turn":[[13.671,0.839]],"lap":[[14.599,0.944]],"crown":[[15.633,1.354]],"win":[[17.077,1.771]],"lose":[[18.939,1.889]],"play":[[20.917,0.267],[21.274,0.257],[21.621,0.268]],"beat":[[21.979,0.271]],"deal":[[22.341,0.675]],"done":[[23.105,1.082]],"take":[[24.277,0.97]],"slip":[[25.337,0.19]]};
  let ctx, out, tape = null, on = true;
  const lastPick = {}, lastAt = {};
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
    let k = Math.floor(Math.random() * list.length);
    if (list.length > 1 && k === lastPick[name]) k = (k + 1) % list.length;
    lastPick[name] = k;
    const s = ctx.createBufferSource(), g = ctx.createGain();
    s.buffer = tape; g.gain.value = vol;
    if (list.length > 1) s.playbackRate.value = .97 + Math.random() * .06;  // живе не звучить двічі однаково
    s.connect(g); g.connect(out);
    s.start(0, list[k][0], list[k][1] + .05);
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
