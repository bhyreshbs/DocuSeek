/* The animated controls from the DocuSeek design prototype. The drawing code is unchanged; the prototype's
   pretend uploads, searches and downloads are replaced by follow() and save(), which use real data. */
const $=s=>document.querySelector(s), root=document.documentElement, calm=matchMedia('(prefers-reduced-motion: reduce)');
const speed=1;
const frame=()=>new Promise(requestAnimationFrame);
const el=(tag,cls,html)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(html!=null)e.innerHTML=html;return e};
const clamp=(v,a=0,b=1)=>Math.min(b,Math.max(a,v)), wait=ms=>new Promise(r=>setTimeout(r,ms/speed));
const tween=(ms,cb)=>new Promise(done=>{let t=0,last=performance.now();const f=now=>{t+=(now-last)*speed;last=now;cb(clamp(t/ms));t<ms?requestAnimationFrame(f):done(true)};requestAnimationFrame(f)});
const css=(n,at=root)=>getComputedStyle(at).getPropertyValue(n).trim(); // the sidebar has its own colours, so ask the element


/* ---------- Liquid: a calm fill inside a button ----------
   level(0..1) sets how full it is, tint('--bad') changes its colour. It stops drawing once it settles. */
class Liquid{
  constructor(host,{level=0,color='--doc',white=.62}={}){
    this.host=host;this.cv=el('canvas','liquid');this.cv.setAttribute('aria-hidden','true');host.prepend(this.cv);
    this.L=this.to=level;this.vL=0;this.name=color;this.white=white;this.t=Math.random()*9;this.wake();
    const sized=new ResizeObserver(()=>this.wake());sized.observe(host);addEventListener('themechange',()=>this.wake())
  }
  wake(){if(!this.live){this.live=true;this.last=performance.now();requestAnimationFrame(this.tick)}}
  level(v){this.to=v;this.wake();return this} tint(n){this.name=n;this.wake();return this}
  tick=now=>{
    const c=this.cv,w=c.clientWidth,h=c.clientHeight;if(!c.isConnected||!w)return this.live=false;
    const dt=Math.min(.034,(now-this.last)/1000)*speed;this.last=now;this.t+=dt;
    if(calm.matches){this.L=this.to;this.vL=0}else{this.vL+=(90*(this.to-this.L)-19*this.vL)*dt;this.L+=this.vL*dt}
    this.host.classList.toggle('full',this.L>this.white);
    const d=Math.min(2,devicePixelRatio||1),g=c.getContext('2d'),still=Math.abs(this.to-this.L)<.004&&Math.abs(this.vL)<.02,edge=this.to<=0||this.to>=1;
    if(c.width!==Math.round(w*d)||c.height!==Math.round(h*d)){c.width=Math.round(w*d);c.height=Math.round(h*d)}
    g.setTransform(d,0,0,d,0,0);g.clearRect(0,0,w,h);g.fillStyle=css(this.name,this.host);
    if(still&&edge){this.L=this.to;if(this.to>=1)g.fillRect(0,0,w,h);return this.live=false}
    if(this.L>.004){const a=calm.matches?0:Math.min(3.2,h*.045)*Math.min(1,this.L*8),y=h*(1-this.L)-(this.L>.95?a:0);g.beginPath();g.moveTo(0,h);for(let x=0;x<=w+6;x+=6)g.lineTo(x,y+Math.sin(x*.026+this.t*2.2)*a+Math.sin(x*.05-this.t*1.5)*a*.35);g.lineTo(w+6,h);g.closePath();g.fill()}
    if(calm.matches)return this.live=false;requestAnimationFrame(this.tick)}
}

/* ---------- Scene: small shapes that flow between layouts ---------- */
class Scene{
  constructor(cv,n,{top=0,foot=0}={}){Object.assign(this,{cv,n,top,foot,prog:0,s:0,t:0,on:'--doc'});this.p=Array.from({length:n},()=>({x:0,y:0,w:0,h:0,r:0,on:0,a:0}))}
  show(fn,o={}){this.fn=fn;this.under=o.under;this.over=o.over;this.prog=this.s=o.prog??0;this.on=o.on||'--doc';this.p.forEach(q=>{q.fall=0;q.hit=0;if(o.reset)q.a=q.w=0});if(!this.live){this.live=true;this.last=performance.now();requestAnimationFrame(this.tick)}}
  stop(){this.live=false}
  tick=now=>{
    if(!this.live||!this.cv.isConnected)return this.live=false;
    const dt=Math.min(.05,(now-this.last)/1000)*speed;this.last=now;this.t+=calm.matches?0:dt;
    const c=this.cv,w=c.clientWidth,H=c.clientHeight,h=H-this.top-this.foot,d=Math.min(2,devicePixelRatio||1),g=c.getContext('2d');
    if(w&&h>4){if(c.width!==Math.round(w*d)||c.height!==Math.round(H*d)){c.width=Math.round(w*d);c.height=Math.round(H*d)}
      g.setTransform(d,0,0,d,0,0);g.clearRect(0,0,w,H);g.translate(0,this.top);
      this.s+=(this.prog-this.s)*(calm.matches?1:1-Math.exp(-14*dt));
      const box=(x,y,bw,bh,r,col,a=1,line)=>{if(bw<=0||bh<=0||a<=0)return;g.globalAlpha=Math.min(1,a);g.beginPath();g.roundRect(x,y,bw,bh,Math.max(0,Math.min(r,bw/2,bh/2)));if(line){g.strokeStyle=col;g.lineWidth=1.2;g.stroke()}else{g.fillStyle=col;g.fill()}g.globalAlpha=1};
      this.under?.(box,w,h,this.s,this.t,g);
      const grey=css('--dim'),hot=this.on[0]==='#'?this.on:css(this.on,this.cv);
      this.p.forEach((q,i)=>{const k=calm.matches?1:1-Math.exp(-(9+i%4)*dt),to=this.fn(i,w,h,this.s,this.t);
        if(to.drop){q.fall+=1100*dt;q.y+=q.fall*dt;if(calm.matches)q.a=0;const lv=this.surface?.()??h;if(q.y>lv+6)q.a=0;if(q.y>H+40)q.a=0}
        else for(const m of ['x','y','w','h','r','on','a'])q[m]+=((to[m]??(m==='a'?1:0))-q[m])*k;
        box(q.x-q.w/2,q.y-q.h/2,q.w,q.h,q.r,grey,q.a*(1-q.on*.99));box(q.x-q.w/2,q.y-q.h/2,q.w,q.h,q.r,hot,q.a*q.on);
      });
      this.over?.(box,w,h,this.s,this.t,g)}
    requestAnimationFrame(this.tick)}
}
const PAT=[[.3,.2,.28,.22],[.18,.32,.2,.3],[.25,.25,.3,.2]];
const word=(i,w,h)=>{const L=i>>2,c=i&3,p=PAT[L%3],pw=104,inner=(pw-20)*(L%4===3?.62:1),x0=w/2-pw/2+10;let a=0;for(let j=0;j<c;j++)a+=p[j]*inner;const ww=p[c]*inner-3;return{x:x0+a+ww/2,y:13+L*(h-24)/11.4,w:ww,h:3.4,r:2}};
const cell=(i,w,h)=>{const R=i/6|0,c=i%6;return{x:w/2+(c-2.5)*30,y:12+R*(h-24)/7,w:22,h:R?4.4:7,r:3}};
/* four shapes gather into each drop */
const drop=(L,k,w,h)=>{const c=L%4,R=L/4|0;return{x:w/2+(c-1.5)*Math.min(46,w/5),y:h*(.2+R*.3),w:13,h:13,r:7,on:1}};
const own=(i,table)=>table?(i%6)+6*((i/6|0)>>2):i>>2;
const tick=(k=1)=>(i,w,h)=>{const u=i/(k<1?14:47),A=[-22,1],B=[-7,16],C=[23,-17],m=.37,q=u<m?[A,B,u/m]:[B,C,(u-m)/(1-m)],z=k<1?4.4:9;return{x:w/2+(q[0][0]+(q[1][0]-q[0][0])*q[2])*k,y:h/2+(q[0][1]+(q[1][1]-q[0][1])*q[2])*k,w:z,h:z,r:z/2,on:1}};
/* shapes turn blue as they are read, gather into passages, then drop into the index */
const stages=table=>{const base=table?cell:word,N=table?8:12;return{
  reading:[(i,w,h,s)=>({...base(i,w,h),on:(table?i/6|0:i>>2)+(table?i%6/6:(i&3)/4)<s*N?1:0})],
  splitting:[(i,w,h,s)=>{const L=own(i,table);return L<s*12?drop(L,i,w,h):{...base(i,w,h),on:1}}],
  indexing:[(i,w,h,s)=>{const L=own(i,table);return L<s*12.2-.2?{drop:1}:drop(L,i,w,h)}]}};
const STAGES={pdf:stages(false),table:stages(true)};
const SAY={pdf:{reading:(c,t)=>`Reading page ${c} of ${t}`,splitting:(c,t)=>`Splitting into ${c} ${c===1?'passage':'passages'}`,indexing:(c,t)=>`Indexing ${c} of ${t}`,ready:'Ready to search'},
  table:{reading:(c,t)=>`Reading row ${c} of ${t}`,splitting:(c,t)=>`Finding column ${c} of ${t}`,indexing:(c,t)=>`Loading ${c} of ${t} rows`,ready:'Ready to query'}};

/* ---------- Upload. follow() plays the real progress that Python reports ---------- */
class Uploader{
  constructor(box,{pick}){
    this.box=box;
    box.innerHTML=`<canvas class="up-scene" aria-hidden="true"></canvas><button class="up-btn" type="button"><svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 3h8l4 4v13a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path class="plus" d="M12 10v6M9 13h6"/></svg><span>Add documents</span></button><div class="up-work"><p class="up-say" role="status"></p><p class="up-name"></p><button class="up-retry" type="button">Try another file</button></div>`;
    this.name=box.querySelector('.up-name');this.say=box.querySelector('.up-say');this.txt=box.querySelector('.up-btn span');
    this.liq=new Liquid(box,{level:1,white:.9});this.scene=new Scene(box.querySelector('.up-scene'),48,{top:66,foot:18});
    this.scene.surface=()=>box.clientHeight*(1-this.liq.L)-66;this.state('idle');
    box.querySelector('.up-btn').onclick=pick;box.querySelector('.up-retry').onclick=()=>this.reset();
  }
  /* Files are being dragged over the window */
  drag(on){if(on&&this.is('idle')){this.state('drag');this.txt.textContent='Let go to add'}else if(!on&&this.is('drag'))this.reset()}
  is(s){return this.box.dataset.state===s} state(s){this.box.dataset.state=s} busy(){return this.is('work')||this.is('ready')}
  reset(){delete this.box.dataset.kind;this.state('idle');this.liq.tint('--doc').level(1);this.txt.textContent='Add documents';this.stage=null;this.scene.stop();const c=this.scene.cv;c.width=c.width}
  open(file){this.box.dataset.kind=file.kind;this.file=file;this.kind=file.kind==='PDF'?'pdf':'table';this.stage=null;this.name.textContent=file.name;this.say.textContent='Opening the file';this.state('work');this.liq.level(0)}
  update({stage,current=0,total=1,message}){
    if(stage==='error'){this.state('error');this.say.textContent=message;this.scene.stop();const c=this.scene.cv;c.width=c.width;this.liq.level(0);return}
    if(stage==='ready'){this.state('ready');this.say.textContent=SAY[this.kind].ready;this.scene.stop();this.liq.level(1);setTimeout(()=>{if(this.is('ready')){this.scene.cv.style.zIndex=1;this.scene.show(tick(1),{prog:1,on:'#ffffff',reset:true})}},260/speed);return}
    if(stage!==this.stage){this.scene.cv.style.zIndex='';const [fn,under]=STAGES[this.kind][stage];this.scene.show(fn,{under,reset:!this.stage});this.stage=stage}
    const p=current/total;this.scene.prog=p;if(stage==='indexing')this.liq.level(p*.66);
    const text=SAY[this.kind][stage](current,total);if(this.say.textContent!==text)this.say.textContent=text
  }
  fail(message){this.update({stage:'error',message})}
  /* job() returns the latest progress from Python. Small files finish in a moment, so each stage plays
     for at least 0.7 seconds. The bar can lag behind the real progress, but it never runs ahead of it. */
  async follow(file,job){
    this.open(file);await wait(350);
    const order=['reading','splitting','indexing'];
    for(const [i,stage] of order.entries()){
      let shown=0,last=performance.now();
      while(shown<1){
        await frame();const now=performance.now(),j=job();
        if(j?.state==='error'){this.fail(j.message);return false}
        const [current,total]=j?.stages[stage]??[0,0],over=j&&(j.state==='done'||order.slice(i+1).some(s=>j.stages[s]));
        shown=Math.min(over?1:total?current/total:0,shown+(now-last)/700);last=now;
        if(total)this.update({stage,current:Math.max(1,Math.round(shown*total)),total})
      }
      await wait(stage==='indexing'?480:240)
    }
    this.update({stage:'ready'});await wait(1300);this.reset();return true
  }
}

/* ---------- Ask. follow() plays the real phases: searching, querying, checking, web, done ---------- */
/* under the question: six dots turn while they gather and open again */
const spark=(i,w,h,s,t)=>{const open=(1+Math.cos(t*2.6))/2,a=t*1.8+i*Math.PI/3,R=4.5+open*6.5,z=5.6-open*1.2;return{x:w/2+Math.cos(a)*R,y:h/2+Math.sin(a)*R,w:z,h:z,r:z/2,on:1}};
/* a small table, read row by row */
const scan=(i,w,h,s,t)=>{const c=i%5,r=i/5|0;return{x:w/2+(c-2)*15,y:h/2+(r-1)*10,w:11,h:5,r:2,on:r===(t*3.2|0)%3?1:.1}};
const seek=(i,w,h,s,t)=>{const d=i/5|0,l=i%5,cx=w/2+(d-1)*30,lx=w/2+Math.sin(t*2.6)*32,ww=20*(l===4?.55:1);return{x:cx-10+ww/2,y:h/2+(l-2)*5.2,w:ww,h:2.8,r:1.4,on:Math.abs(cx-lx)<13?1:.1}};
const lens=(box,w,h,s,t,g)=>{const x=w/2+Math.sin(t*2.6)*32,y=h/2-1;g.strokeStyle=css('--ink');g.lineWidth=1.6;g.beginPath();g.arc(x,y,12.5,0,7);g.moveTo(x+9,y+9);g.lineTo(x+14.5,y+14.5);g.stroke()};
const scores=found=>(i,w,h,s)=>{const c=i/3|0,k=i%3,H=(found?[31,23,14,9,6]:[9,6,8,5,6])[c]*s;return{x:w/2+(c-2)*16,y:h-2-H*(k+.5)/3,w:11,h:H/3+(k?1:2),r:3,on:found&&c<2?1:0}};
const globe=(i,w,h,s,t)=>{const R=i%3-1,a=t*2+i*Math.PI*2/5+R*.5,z=(Math.sin(a)+1)/2;return{x:w/2+Math.cos(a)*(R?11:16),y:h/2+R*9.5,w:3+z*3.4,h:3+z*3.4,r:4,on:1,a:.4+z*.6}};
class Asker{
  constructor(form,{ask,stop}){
    this.input=form.querySelector('input');const b=this.btn=form.querySelector('.send');b.dataset.state='idle';
    b.innerHTML=`<svg class="go" width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M6 11l6-6 6 6"/></svg><span class="busy"><canvas aria-hidden="true"></canvas><span class="say" role="status"></span><span class="stop"></span></span>`;
    this.say=b.querySelector('.say');this.scene=new Scene(b.querySelector('.busy canvas'),15);this.liq=new Liquid(b);
    this.live=()=>{const on=!!this.input.value.trim();b.classList.toggle('live',on);if(!this.busy)this.liq.tint('--doc').level(on?1:0)};this.input.oninput=this.live;this.live();this.label();
    form.onsubmit=e=>{e.preventDefault();if(this.busy)return stop();if(this.input.value.trim())ask(this.input.value.trim())}
  }
  get busy(){return this.btn.dataset.state==='busy'}
  label(){this.btn.setAttribute('aria-label',this.busy?'Stop searching':'Ask')}
  phase(name,o={}){
    this.btn.dataset.state=name==='idle'?'idle':'busy';this.input.disabled=name!=='idle';this.input.style.opacity=name==='idle'?'':0;this.label();
    if(name==='searching'){this.say.textContent='Searching your documents';this.scene.show(seek,{over:lens,reset:true});this.liq.level(0)}
    if(name==='querying'){this.say.textContent='Querying your tables';this.scene.show(scan)}
    if(name==='checking'){this.say.textContent='Checking the evidence';this.scene.show(scores(o.found));this.scene.prog=1}
    if(name==='web'){this.say.textContent='Searching the web';this.scene.show(globe,{on:'--ink'})}
    if(name==='done'){this.say.textContent=o.web?'Found on the web':'Found it';this.scene.show(tick(.6),{on:'#ffffff'});this.liq.level(1)}
    if(name==='idle'){this.live();setTimeout(()=>{if(!this.busy)this.scene.stop()},500)}
  }
  /* job() returns the latest state from Python. Each phase shows for at least 0.8 seconds. */
  async follow(job){
    const id=this.run=Symbol(),ok=()=>this.run===id,order=['searching','querying','checking','web'];
    for(const [i,name] of order.entries()){
      const over=()=>job()?.state==='done'||order.slice(i+1).some(s=>job()?.stages[s]);
      if(i&&!job()?.stages[name])continue;
      this.phase(name,{found:true});const start=performance.now(),text=this.say.textContent;
      while(ok()&&(performance.now()-start<800||!over())){const n=job()?.notice||text;if(this.say.textContent!==n)this.say.textContent=n;await wait(60)}
      if(!ok())return false
    }
    if(job().found){this.phase('done',{web:job().web});await wait(900)}
    if(!ok())return false;
    this.phase('idle');return true
  }
  halt(){this.run=null;this.phase('idle')}
}

/* ---------- Download. Fills, saves the file, then empties ---------- */
class Downloader{
  constructor(box,save,label='Download'){
    this.box=box;this.save=save;this.label=label;box.dataset.state='idle';
    box.innerHTML=`<button type="button" class="fill"><svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true"><g class="tray"><path d="M12 4v10M8 10l4 4 4-4"/><path d="M5 19h14"/></g><path class="tick" d="M5 13l5 5 9-11"/></svg><span role="status">${label}</span></button>`;
    this.btn=box.querySelector('button');this.txt=box.querySelector('span');this.liq=new Liquid(this.btn);this.btn.onclick=()=>this.play()
  }
  async finish(){this.box.dataset.state='done';this.liq.level(1);this.txt.textContent='Saved';await wait(1500);this.box.dataset.state='idle';this.liq.level(0);this.txt.textContent=this.label}
  async play(){if(this.box.dataset.state!=='idle')return;this.box.dataset.state='busy';this.liq.level(1);this.save();await wait(500);this.finish()}
}

/* ---------- Delete: click the bin, then hold the row for under a second while it fills with red ----------
   Letting go, Escape, the cross or a click elsewhere keeps the row. done() deletes it, closed() runs either way. */
const HOLD_MS=650;
function askToDelete(row,bin,name,{done,closed}){
  const box=el('div','confirm',`<button type="button" class="hold">${BIN}<span class="t"><b>Hold to delete</b><small></small></span></button><button type="button" class="keep" aria-label="Keep it"><svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7L7 17"/></svg></button>`);
  const hold=box.querySelector('.hold'),say=box.querySelector('b'),liq=new Liquid(box,{color:'--bad',white:.5});
  box.querySelector('small').textContent=name;hold.setAttribute('aria-label','Hold to delete '+name);
  let p=0,dir=0,last=0,over=false;
  const close=()=>{if(over)return;over=true;removeEventListener('pointerdown',outside,true);const back=box.contains(document.activeElement);box.classList.add('out');if(back)bin.focus({preventScroll:true});setTimeout(()=>{box.remove();closed?.()},calm.matches?0:180)};
  const outside=e=>{if(!box.contains(e.target))close()};
  const finish=async()=>{over=true;removeEventListener('pointerdown',outside,true);say.textContent='Deleted';liq.level(1);await wait(calm.matches?0:150);done();closed?.()};
  const loop=now=>{if(over||!dir)return;p=clamp(p+dir*(now-last)/(dir>0?HOLD_MS:300));last=now;liq.level(p);box.style.setProperty('--p',p);
    if(p>=1)return finish();if(p<=0&&dir<0){dir=0;return}requestAnimationFrame(loop)};
  const turn=to=>{const idle=!dir;dir=to;if(idle){last=performance.now();requestAnimationFrame(loop)}};
  const press=()=>{if(over||dir>0)return;say.textContent='Keep holding';turn(1)};
  const release=()=>{if(over||dir<=0)return;say.textContent='Hold to delete';turn(-1);if(p<.3){hold.classList.remove('nudge');void hold.offsetWidth;hold.classList.add('nudge')}};
  hold.onpointerdown=e=>{if(e.button)return;try{hold.setPointerCapture(e.pointerId)}catch{}press()};
  hold.onpointerup=hold.onpointercancel=hold.onblur=release;hold.oncontextmenu=e=>e.preventDefault();
  const isKey=e=>e.key===' '||e.key==='Enter';
  hold.onkeydown=e=>{if(isKey(e)){e.preventDefault();if(!e.repeat)press()}};hold.onkeyup=e=>{if(isKey(e))release()};
  box.onkeydown=e=>{if(e.key==='Escape'){e.stopPropagation();close()}};
  box.onfocusout=e=>{if(e.relatedTarget&&!box.contains(e.relatedTarget))close()};
  box.querySelector('.keep').onclick=close;
  addEventListener('pointerdown',outside,true);row.append(box);hold.focus({preventScroll:true});
}
const BIN=`<svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true"><path class="lid" d="M5 7h14M10 7V4.5h4V7"/><path d="M7 10l.8 9.2a1 1 0 0 0 1 .8h6.4a1 1 0 0 0 1-.8L17 10"/></svg>`;

/* ---------- Liquid switch: the thumb stretches, then catches up ---------- */
function segment(box,attr){const bs=[...box.querySelectorAll('button')];let was=-1;const place=()=>{const i=bs.findIndex(b=>b.getAttribute(attr)==='true'),b=bs[i];if(!b||!b.offsetWidth)return;if(was>=0&&i!==was){box.classList.toggle('fwd',i>was);box.classList.toggle('back',i<was)}was=i;box.style.setProperty('--l',b.offsetLeft+'px');box.style.setProperty('--r',box.clientWidth-b.offsetLeft-b.offsetWidth+'px')};
  const seen=new ResizeObserver(place);seen.observe(box);const turned=new MutationObserver(place);bs.forEach(b=>turned.observe(b,{attributes:true,attributeFilter:[attr]}));place()}
