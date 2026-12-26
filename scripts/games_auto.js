window.T={moves:0,bad:[],over:null,states:0};
addEventListener('error',e=>T.bad.push('ERR '+e.message+' '+e.lineno));addEventListener('unhandledrejection',e=>T.bad.push('REJ '+(e.reason&&e.reason.stack||e.reason)));
let lastKey='';
T.iv=setInterval(()=>{try{
 if(!room||room.phase==='wait')return;
 if(room.phase==='over'){ if(!T.over&&!busy&&app.querySelector('.end')){T.over=app.querySelector('.end h2').textContent+' | '+app.querySelector('.end').innerText.slice(0,120);clearInterval(T.iv);}return;}
 const g=room.game; if(busy||!g.actors.includes(room.me)||!g.moves.length)return;
 const key=JSON.stringify([g.board,g.hand,g.table,g.steps,g.moves.length,app.querySelectorAll('.up,.pick').length]);
 if(key===lastKey&&Date.now()-T.at<1500)return; lastKey=key;T.at=Date.now();T.states++;
 const q=s=>app.querySelector(s), hit=el=>{el?el.click():T.bad.push('нема елемента '+JSON.stringify(g.moves[0]))};
 if(room.name==='durak'){
  const cards=[...app.querySelectorAll('.c[data-card]')].map(e=>e.dataset.card);
  for(const c of [...g.hand,...g.table.flat().filter(Boolean)]) if(cards.filter(x=>x===c).length!==1)T.bad.push('карта '+c+' x'+cards.filter(x=>x===c).length);
  const m=g.moves[Math.floor(Math.random()*g.moves.length)];
  if(m.c){hit(q(`.c[data-card="${m.c}"]`)); const a=q('.c.aim'); if(a)a.click();} else hit(q(`[data-durak="${m.a}"]`));
 } else if(room.name==='checkers'){
  const n=app.querySelectorAll('.pc:not(.gone)').length,w=[...g.board].filter(x=>x!=='.').length; if(n!==w)T.bad.push('шашок '+n+' замість '+w);
  const m=g.moves[Math.floor(Math.random()*g.moves.length)]; m.p.forEach((n,i)=>setTimeout(()=>hit(q(`[data-sq="${n}"]`)),i*330));
 } else {
  const some=a=>a[Math.floor(Math.random()*a.length)], mine=g.loose.filter(c=>g.owner[c]===room.me), his=g.loose.filter(c=>g.owner[c]!==room.me);
  if(g.can_offer&&his.length&&Math.random()<.35){  // складаємо обмін через екран
   hit(q('[data-dn=swap]')); hit(q(`[data-tile="${some(his)}"]`)); if(mine.length)hit(q(`[data-tile="${some(mine)}"]`)); for(let i=0;i<9;i++)hit(q('[data-dn=more]'));
   T.offers=(T.offers||0)+1; const b=q('[data-dn=send]'); if(b.disabled)hit(q('[data-dn=close]')); else {b.click(); T.moves++; return;}
  }
  const m=g.moves[Math.floor(Math.random()*g.moves.length)];
  if(m.a==='up'||m.a==='sell'){hit(q(`[data-tile="${m.c}"]`)); hit(q(`[data-dn="${m.a}"]`));} else hit(q(`[data-dn="${m.a}"]`));
 }
 T.moves++;
}catch(e){T.bad.push(e.stack)}},220);
