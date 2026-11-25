/** Canvas 2D player for the converted original menu artwork (replaces Ruffle).
 * Data comes from scripts/swf_canvas/convert.py: shapes, bitmaps and the
 * original display-list timelines. No code from the artwork is executed; the
 * three audited frame scripts are reproduced from a fixed data descriptor.
 */
const INDEX_URL='/html5/assets_canvas/index.json';
const INDEX_SHA256='8af001d2f816517057cf4461eb29c4fb9669a62b0109bdb59579203067d14904';
const FORMAT='bb-canvas-movie/1';
const TWIPS=20;
const BLEND_OPS=Object.freeze({normal:'source-over',layer:'source-over',multiply:'multiply',screen:'screen',
  lighten:'lighten',darken:'darken',difference:'difference',add:'lighter',overlay:'overlay',hardlight:'hard-light'});

let indexPromise;
const bitmapCache=new Map();

async function sha256Hex(data) {
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',data)),b=>b.toString(16).padStart(2,'0')).join('');
}
async function verifiedFetch(url,sha,bytes,signal) {
  const response=await fetch(url,{signal,cache:'force-cache',credentials:'same-origin'});
  if(!response.ok)throw new Error(`Could not load menu artwork (${response.status}).`);
  const data=await response.arrayBuffer();
  if(bytes!==undefined&&data.byteLength!==bytes)throw new Error('Menu artwork length mismatch.');
  if(await sha256Hex(data)!==sha)throw new Error('Menu artwork hash mismatch.');
  return data;
}
function localUrl(path,prefix) {
  const url=new URL(path,location.href);
  if(url.origin!==location.origin||!url.pathname.startsWith(prefix))throw new Error('Non-local menu artwork.');
  return url;
}
function canvasIndex() {
  return indexPromise||=(async()=>{
    const url=localUrl(INDEX_URL,'/html5/assets_canvas/');url.searchParams.set('v',INDEX_SHA256);
    const doc=JSON.parse(new TextDecoder().decode(await verifiedFetch(url,INDEX_SHA256)));
    if(doc.format!=='bb-canvas-index/1')throw new Error('Unexpected menu artwork index.');
    return doc.movies;
  })().catch(error=>{indexPromise=null;throw error;});
}
function loadBitmap(entry,signal) {
  let pending=bitmapCache.get(entry.sha256);
  if(!pending) {
    pending=(async()=>{
      const url=localUrl(entry.url,'/html5/assets_canvas/bitmaps/');
      const data=await verifiedFetch(url,entry.sha256,entry.bytes,signal);
      const type=url.pathname.endsWith('.jpg')?'image/jpeg':'image/webp';
      return createImageBitmap(new Blob([data],{type}),{premultiplyAlpha:'premultiply',colorSpaceConversion:'none'});
    })();
    bitmapCache.set(entry.sha256,pending);
    pending.catch(()=>bitmapCache.delete(entry.sha256));
  }
  return pending;
}

/** Fetch + verify a converted movie by the sha256 of its original SWF. */
export async function loadCanvasMovie(swfSha256,signal) {
  const movies=await canvasIndex();
  const entry=movies[swfSha256];
  if(!entry)throw new Error('Menu artwork was not converted.');
  const url=localUrl(entry.url,'/html5/assets_canvas/movies/');
  const doc=JSON.parse(new TextDecoder().decode(await verifiedFetch(url,entry.sha256,entry.bytes,signal)));
  if(doc.format!==FORMAT||doc.source?.sha256!==swfSha256)throw new Error('Unexpected menu artwork data.');
  const ids=Object.keys(doc.bitmaps);
  const images=await Promise.all(ids.map(id=>loadBitmap(doc.bitmaps[id],signal)));
  const bitmaps=new Map(ids.map((id,i)=>[Number(id),images[i]]));
  return new MovieDefinition(doc,bitmaps);
}

// ---------------------------------------------------------------- definition

function buildPath(cmds) {
  const path=new Path2D();
  for(let i=0;i<cmds.length;) {
    const op=cmds[i];
    if(op===0){path.moveTo(cmds[i+1],cmds[i+2]);i+=3;}
    else if(op===1){path.lineTo(cmds[i+1],cmds[i+2]);i+=3;}
    else {path.quadraticCurveTo(cmds[i+1],cmds[i+2],cmds[i+3],cmds[i+4]);i+=5;}
  }
  return path;
}

/** Per-frame display lists, built once. An entry keeps its birth frame so a
 * placement that survives (same depth, same character, never replaced) keeps
 * its child timeline, exactly as the Flash timeline does when it loops. */
function buildStates(timeline) {
  const states=[];let list=new Map();
  for(let f=0;f<timeline.n;f++) {
    list=new Map(list);
    for(const op of timeline.f[f]||[]) {
      if(op.o==='r'){list.delete(op.d);continue;}
      const prev=list.get(op.d);
      let entry;
      if('c' in op) {
        // New placement, or a character replacement that keeps the old properties.
        entry=op.mv&&prev?{...prev,c:op.c,b:f,h:op.h}
          :{d:op.d,c:op.c,b:f,m:null,x:null,k:0,n:null,F:null,B:null,v:1,h:op.h};
      } else if(prev)entry={...prev};
      else continue;
      if(op.m)entry.m=op.m;
      if(op.x)entry.x=op.x;
      if('k' in op)entry.k=op.k;
      if(op.n)entry.n=op.n;
      if(op.F)entry.F=op.F;
      if(op.B)entry.B=op.B;
      if('v' in op)entry.v=op.v;
      list.set(op.d,entry);
    }
    states.push([...list.values()].sort((a,b)=>a.d-b.d));
  }
  return states;
}

class MovieDefinition {
  constructor(doc,bitmaps) {
    this.doc=doc;this.bitmaps=bitmaps;this.stage=doc.stage;this.fps=doc.fps||24;this.script=doc.script||null;
    this.shapes=new Map();
    for(const [id,shape] of Object.entries(doc.shapes)) {
      this.shapes.set(Number(id),{bounds:shape.b,groups:shape.g.map(group=>({
        fills:group.f.map(([style,cmds])=>({style,path:buildPath(cmds)})),
        lines:group.l.map(([style,cmds])=>({style,path:buildPath(cmds)})),
      }))});
    }
    this.sprites=new Map();
    for(const [id,sprite] of Object.entries(doc.sprites))this.sprites.set(Number(id),this.timeline(sprite,String(id)));
    this.root=this.timeline(doc.root,'root');
  }
  timeline(t,key) {
    const scripts=this.script?.frames?.[key]||null;
    return {n:Math.max(1,t.n),states:buildStates({n:Math.max(1,t.n),f:t.f}),labels:t.labels||{},scripts};
  }
}

// ---------------------------------------------------------------- instances

class Clip {
  constructor(def,timeline) {
    this.def=def;this.t=timeline;this.frame=-1;this.playing=true;this.children=new Map();this.list=[];
  }
  goto(frame,player) {
    const state=this.t.states[frame];
    const next=new Map();
    for(const entry of state) {
      const prev=this.children.get(entry.d);
      let child;
      if(prev&&prev.entry.c===entry.c&&prev.entry.b===entry.b)child={entry,symbol:prev.symbol,clip:prev.clip};
      else {
        const symbol=entry.h!==undefined&&player.holders?player.holders[entry.h]:entry.c;
        const sprite=this.def.sprites.get(symbol);
        child={entry,symbol,clip:sprite?new Clip(this.def,sprite):null};
        if(child.clip)child.clip.goto(0,player);
      }
      next.set(entry.d,child);
    }
    this.children=next;this.list=[...next.values()];this.frame=frame;
    const actions=this.t.scripts?.[String(frame)];
    if(actions)for(const action of actions) {
      if(action==='stop')this.playing=false;
      else if(action==='complete')player.complete();
    }
  }
  advance(player) {
    for(const child of this.list)child.clip?.advance(player);
    if(!this.playing||this.t.n<=1)return;
    this.goto(this.frame+1>=this.t.n?0:this.frame+1,player);
  }
}

// ---------------------------------------------------------------- rendering

const IDENTITY_CX=null;
function mul(p,m) {
  if(!m)return p;
  return [p[0]*m[0]+p[2]*m[1],p[1]*m[0]+p[3]*m[1],p[0]*m[2]+p[2]*m[3],p[1]*m[2]+p[3]*m[3],
    p[0]*m[4]+p[2]*m[5]+p[4],p[1]*m[4]+p[3]*m[5]+p[5]];
}
function concatCx(parent,child) {
  if(!child)return parent;if(!parent)return child;
  return [parent[0]*child[0],parent[1]*child[1],parent[2]*child[2],parent[3]*child[3],
    parent[0]*child[4]+parent[4],parent[1]*child[5]+parent[5],parent[2]*child[6]+parent[6],parent[3]*child[7]+parent[7]];
}
const clamp=v=>v<0?0:v>255?255:v;
function color(c,cx) {
  let r=c[0],g=c[1],b=c[2],a=c[3];
  if(cx){r=clamp(r*cx[0]+cx[4]);g=clamp(g*cx[1]+cx[5]);b=clamp(b*cx[2]+cx[6]);a=clamp(a*cx[3]+cx[7]);}
  return `rgba(${Math.round(r)},${Math.round(g)},${Math.round(b)},${a/255})`;
}
function transformBounds(b,m) {
  const xs=[],ys=[];
  for(const [x,y] of [[b[0],b[1]],[b[2],b[1]],[b[0],b[3]],[b[2],b[3]]]){xs.push(m[0]*x+m[2]*y+m[4]);ys.push(m[1]*x+m[3]*y+m[5]);}
  return [Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
}
function union(a,b){return !a?b:!b?a:[Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[2],b[2]),Math.max(a[3],b[3])];}

class LayerPool {
  constructor(){this.free=[];}
  acquire(w,h) {
    let canvas=this.free.pop();
    if(!canvas)canvas=new OffscreenCanvas(1,1);
    if(canvas.width<w||canvas.height<h){canvas.width=Math.max(canvas.width,w);canvas.height=Math.max(canvas.height,h);}
    const ctx=canvas.getContext('2d');
    ctx.setTransform(1,0,0,1,0,0);ctx.globalAlpha=1;ctx.globalCompositeOperation='source-over';ctx.filter='none';
    ctx.clearRect(0,0,w,h);
    return ctx;
  }
  release(ctx){this.free.push(ctx.canvas);}
}

class Renderer {
  constructor(def,player) {
    this.def=def;this.player=player;this.pool=new LayerPool();this.recolored=new Map();
  }
  /** Device-space bounds of a placed child (for sizing filter layers). */
  bounds(child,m) {
    const shape=this.def.shapes.get(child.symbol);
    if(shape)return transformBounds(shape.bounds,m);
    let out=null;
    for(const c of child.clip?.list||[])out=union(out,this.bounds(c,mul(m,c.entry.m)));
    return out;
  }
  drawList(ctx,list,m,cx,maskMode) {
    for(let i=0;i<list.length;i++) {
      const child=list[i];
      if(child.entry.k) {
        const masked=[];
        while(i+1<list.length&&list[i+1].entry.d<=child.entry.k)masked.push(list[++i]);
        if(maskMode){this.drawList(ctx,masked,m,cx,true);continue;}
        this.drawMasked(ctx,masked,[child],m,cx);
        continue;
      }
      this.drawChild(ctx,child,m,cx,maskMode);
    }
  }
  drawMasked(ctx,content,masks,m,cx,alphaMask=false,backdrop=false) {
    const w=ctx.canvas.width,h=ctx.canvas.height;
    const layer=this.pool.acquire(w,h),mask=this.pool.acquire(w,h);
    layer.setTransform(ctx.getTransform());mask.setTransform(ctx.getTransform());
    if(backdrop)for(const mk of masks)this.drawChild(layer,mk,m,cx,false);
    this.drawList(layer,content,m,cx,false);
    for(const mk of masks)this.drawChild(mask,mk,m,null,!alphaMask);
    layer.setTransform(1,0,0,1,0,0);layer.globalCompositeOperation='destination-in';
    layer.drawImage(mask.canvas,0,0,w,h,0,0,w,h);
    ctx.save();ctx.setTransform(1,0,0,1,0,0);ctx.drawImage(layer.canvas,0,0,w,h,0,0,w,h);ctx.restore();
    this.pool.release(mask);this.pool.release(layer);
  }
  drawChild(ctx,child,parentM,parentCx,maskMode) {
    const e=child.entry;
    if(!e.v&&!maskMode)return;
    const m=mul(parentM,e.m),cx=maskMode?null:concatCx(parentCx,e.x);
    if(!maskMode&&(e.F?.length||(e.B&&e.B!=='normal')))return this.drawIsolated(ctx,child,m,cx);
    const shape=this.def.shapes.get(child.symbol);
    if(shape)return this.drawShape(ctx,shape,m,cx,maskMode);
    if(child.clip)this.drawList(ctx,child.clip.list,m,cx,maskMode);
  }
  /** Children with filters or a blend mode render into their own layer. */
  drawIsolated(ctx,child,m,cx) {
    const e=child.entry,scale=this.player.deviceScale;
    let pad=0;
    for(const f of e.F||[])if(f.t==='glow'||f.t==='blur'||f.t==='shadow')pad+=Math.ceil(Math.max(f.bx,f.by)*scale*(f.q||1))+2;
    let b=this.bounds(child,m);
    if(!b)return;
    const W=ctx.canvas.width,H=ctx.canvas.height;
    const x0=Math.max(-pad,Math.floor(b[0])-pad),y0=Math.max(-pad,Math.floor(b[1])-pad);
    const x1=Math.min(W+pad,Math.ceil(b[2])+pad),y1=Math.min(H+pad,Math.ceil(b[3])+pad);
    const w=x1-x0,h=y1-y0;
    if(w<=0||h<=0)return;
    const layer=this.pool.acquire(w,h);
    // Like Flash's bitmap cache: a filtered object is rendered at a whole-pixel
    // offset, without colour transform, filtered, then takes the transform.
    const filtered=Boolean(e.F?.length);
    const shifted=filtered?[m[0],m[1],m[2],m[3],Math.round(m[4])-x0,Math.round(m[5])-y0]:[m[0],m[1],m[2],m[3],m[4]-x0,m[5]-y0];
    const plain={...child,entry:{...e,F:null,B:null,m:null,x:null}};
    this.drawChild(layer,plain,shifted,filtered?null:cx,false);
    let result=layer,alpha=1;
    if(filtered) {
      for(const f of e.F)result=this.applyFilter(result,f,w,h,scale);
      if(cx&&(cx[0]!==1||cx[1]!==1||cx[2]!==1||cx[4]||cx[5]||cx[6]||cx[7]))this.colorTransformLayer(result,cx,w,h);
      else if(cx)alpha=cx[3];
    }
    ctx.save();ctx.setTransform(1,0,0,1,0,0);ctx.globalAlpha=Math.max(0,Math.min(1,alpha));
    ctx.globalCompositeOperation=BLEND_OPS[e.B||'normal']||'source-over';
    ctx.drawImage(result.canvas,0,0,w,h,x0,y0,w,h);
    ctx.restore();
    this.pool.release(result);
  }
  blurSigma(amount,passes,scale) {
    // Flash box blur: width `amount` px, repeated `passes` times.
    return amount<=1?0:amount*scale*Math.sqrt(Math.max(1,passes)/12);
  }
  /** Returns a layer (possibly a new one) holding the filtered pixels; releases `src` if replaced. */
  applyFilter(src,f,w,h,scale) {
    if(f.t==='blur') {
      const sigma=this.blurSigma(Math.max(f.bx,f.by),f.q,scale);
      if(!sigma)return src;
      const out=this.pool.acquire(w,h);out.filter=`blur(${sigma}px)`;out.drawImage(src.canvas,0,0,w,h,0,0,w,h);out.filter='none';
      this.pool.release(src);return out;
    }
    if(f.t==='cm')return this.colorMatrix(src,f.m,w,h);
    if(f.t!=='glow')return src;
    const strength=f.s;
    const out=this.pool.acquire(w,h);
    if(strength>0) {
      // glow = clamp(blur(alpha) * strength) tinted, alpha * colour alpha
      const g=this.pool.acquire(w,h),sigma=this.blurSigma(Math.max(f.bx,f.by),f.q,scale);
      const base=this.pool.acquire(w,h);
      if(f.inner) {
        base.fillStyle='#000';base.fillRect(0,0,w,h);base.globalCompositeOperation='destination-out';
        base.drawImage(src.canvas,0,0,w,h,0,0,w,h);base.globalCompositeOperation='source-over';
      } else base.drawImage(src.canvas,0,0,w,h,0,0,w,h);
      g.filter=sigma?`blur(${sigma}px)`:'none';g.drawImage(base.canvas,0,0,w,h,0,0,w,h);g.filter='none';
      g.globalCompositeOperation='source-in';g.fillStyle='#fff';g.fillRect(0,0,w,h);
      const tinted=this.pool.acquire(w,h);
      let s=strength;
      tinted.globalCompositeOperation='lighter';
      while(s>=1){tinted.drawImage(g.canvas,0,0,w,h,0,0,w,h);s-=1;}
      if(s>0){tinted.globalAlpha=s;tinted.drawImage(g.canvas,0,0,w,h,0,0,w,h);tinted.globalAlpha=1;}
      tinted.globalCompositeOperation='source-in';tinted.fillStyle=color(f.c,null);tinted.fillRect(0,0,w,h);
      if(f.inner) {
        tinted.globalCompositeOperation='destination-in';tinted.drawImage(src.canvas,0,0,w,h,0,0,w,h);
        if(!f.knock)out.drawImage(src.canvas,0,0,w,h,0,0,w,h);
        out.drawImage(tinted.canvas,0,0,w,h,0,0,w,h);
      } else {
        out.drawImage(tinted.canvas,0,0,w,h,0,0,w,h);
        if(f.knock){out.globalCompositeOperation='destination-out';out.drawImage(src.canvas,0,0,w,h,0,0,w,h);}
        else out.drawImage(src.canvas,0,0,w,h,0,0,w,h);
        out.globalCompositeOperation='source-over';
      }
      this.pool.release(tinted);this.pool.release(base);this.pool.release(g);
    } else if(!f.knock)out.drawImage(src.canvas,0,0,w,h,0,0,w,h);
    this.pool.release(src);
    return out;
  }
  colorMatrix(src,mx,w,h) {
    const image=src.getImageData(0,0,w,h),d=image.data;
    for(let i=0;i<d.length;i+=4) {
      const a=d[i+3];if(!a)continue;
      // canvas pixels are unpremultiplied in ImageData
      const r=d[i],g=d[i+1],b=d[i+2];
      d[i]=clamp(mx[0]*r+mx[1]*g+mx[2]*b+mx[3]*a+mx[4]);
      d[i+1]=clamp(mx[5]*r+mx[6]*g+mx[7]*b+mx[8]*a+mx[9]);
      d[i+2]=clamp(mx[10]*r+mx[11]*g+mx[12]*b+mx[13]*a+mx[14]);
      d[i+3]=clamp(mx[15]*r+mx[16]*g+mx[17]*b+mx[18]*a+mx[19]);
    }
    src.putImageData(image,0,0);
    return src;
  }
  colorTransformLayer(layer,cx,w,h) {
    const image=layer.getImageData(0,0,w,h),d=image.data;
    for(let i=0;i<d.length;i+=4) {
      if(!d[i+3]&&!cx[7])continue;
      d[i]=clamp(d[i]*cx[0]+cx[4]);d[i+1]=clamp(d[i+1]*cx[1]+cx[5]);d[i+2]=clamp(d[i+2]*cx[2]+cx[6]);d[i+3]=clamp(d[i+3]*cx[3]+cx[7]);
    }
    layer.putImageData(image,0,0);
  }
  recolor(id,bitmap,cx) {
    const key=id+':'+cx.join(',');
    let hit=this.recolored.get(key);
    if(hit){this.recolored.delete(key);this.recolored.set(key,hit);return hit;}
    const canvas=new OffscreenCanvas(bitmap.width,bitmap.height),c=canvas.getContext('2d');
    c.drawImage(bitmap,0,0);
    const image=c.getImageData(0,0,bitmap.width,bitmap.height),d=image.data;
    for(let i=0;i<d.length;i+=4) {
      d[i]=clamp(d[i]*cx[0]+cx[4]);d[i+1]=clamp(d[i+1]*cx[1]+cx[5]);d[i+2]=clamp(d[i+2]*cx[2]+cx[6]);d[i+3]=clamp(d[i+3]*cx[3]+cx[7]);
    }
    c.putImageData(image,0,0);
    this.recolored.set(key,canvas);
    if(this.recolored.size>48)this.recolored.delete(this.recolored.keys().next().value);
    return canvas;
  }
  fillStyle(ctx,style,cx,maskMode) {
    if(maskMode)return '#000';
    const kind=style[0];
    if(kind==='s')return color(style.slice(1),cx);
    if(kind==='b') {
      const [,id,bm,repeat,smooth]=style;
      let image=this.def.bitmaps.get(id);
      if(!image)return null;
      if(cx&&(cx[0]!==1||cx[1]!==1||cx[2]!==1||cx[4]||cx[5]||cx[6]||cx[7]))image=this.recolor(id,image,cx);
      const pattern=ctx.createPattern(image,repeat?'repeat':'no-repeat');
      pattern.setTransform(new DOMMatrix(bm));
      return {pattern,smooth,alpha:cx&&!(cx[0]!==1||cx[1]!==1||cx[2]!==1||cx[4]||cx[5]||cx[6]||cx[7])?clamp(255*cx[3])/255:1};
    }
    const [,gm,,,stops,focal]=style;
    let grad;
    if(kind==='l')grad=ctx.createLinearGradient(-16384,0,16384,0);
    else grad=ctx.createRadialGradient(kind==='f'?focal*16384:0,0,0,0,0,16384);
    for(const [ratio,...rgba] of stops)grad.addColorStop(ratio/255,color(rgba,cx));
    return {gradient:grad,matrix:gm};
  }
  paint(ctx,path,style,m,maskMode,cx,stroke) {
    const fs=this.fillStyle(ctx,stroke?stroke.fill:style,cx,maskMode);
    if(!fs)return;
    ctx.setTransform(m[0],m[1],m[2],m[3],m[4],m[5]);
    if(stroke) {
      const scale=Math.sqrt(Math.abs(m[0]*m[3]-m[1]*m[2]));
      ctx.lineWidth=Math.max(stroke.w,scale?1/scale:stroke.w);
      ctx.lineCap=['round','butt','square'][stroke.cap0]||'round';
      ctx.lineJoin=['round','bevel','miter'][stroke.join]||'round';ctx.miterLimit=stroke.miter||3;
    }
    if(typeof fs==='string') {
      if(stroke){ctx.strokeStyle=fs;ctx.stroke(path);}else{ctx.fillStyle=fs;ctx.fill(path,'evenodd');}
      return;
    }
    if(fs.pattern) {
      const smoothing=ctx.imageSmoothingEnabled;ctx.imageSmoothingEnabled=fs.smooth;ctx.globalAlpha=fs.alpha;
      if(stroke){ctx.strokeStyle=fs.pattern;ctx.stroke(path);}else{ctx.fillStyle=fs.pattern;ctx.fill(path,'evenodd');}
      ctx.globalAlpha=1;ctx.imageSmoothingEnabled=smoothing;
      return;
    }
    const g=fs.matrix,det=g[0]*g[3]-g[1]*g[2];
    if(!det)return;
    ctx.save();
    if(stroke){ctx.strokeStyle='#000';}
    ctx.clip(path,'evenodd');
    ctx.transform(g[0],g[1],g[2],g[3],g[4],g[5]);
    ctx.fillStyle=fs.gradient;ctx.fillRect(-1e6,-1e6,2e6,2e6);
    ctx.restore();
  }
  drawShape(ctx,shape,m,cx,maskMode) {
    for(const group of shape.groups) {
      for(const fill of group.fills)this.paint(ctx,fill.path,fill.style,m,maskMode,cx,null);
      for(const line of group.lines)this.paint(ctx,line.path,null,m,maskMode,cx,line.style);
    }
  }
  render(ctx,root,rootMatrix) {
    const rootMask=this.def.script?.rootMask;
    if(rootMask) {
      const mask=root.list.find(c=>c.entry.n===rootMask.name);
      if(mask){this.drawMasked(ctx,root.list.filter(c=>c!==mask),[mask],rootMatrix,null,rootMask.alpha,rootMask.backdrop);return;}
    }
    this.drawList(ctx,root.list,rootMatrix,IDENTITY_CX,false);
  }
}

// ---------------------------------------------------------------- player

/** One playing movie in a <canvas>, laid out like Ruffle's showAll/LT/forceScale. */
export class CanvasMoviePlayer {
  constructor(definition,{holders=null,onComplete=null}={}) {
    this.def=definition;this.holders=holders;this.onComplete=onComplete;this.completed=false;
    this.canvas=document.createElement('canvas');
    this.ctx=this.canvas.getContext('2d');
    this.renderer=new Renderer(definition,this);
    this.root=new Clip(definition,definition.root);
    this.root.goto(0,this);
    const start=definition.script?.start;
    if(start!==undefined) {
      const frame=definition.root.labels[start];
      if(!Number.isInteger(frame))throw new Error('Missing artwork label.');
      this.root.goto(frame,this);
    }
    this.raf=0;this.last=0;this.carry=0;this.deviceScale=1;this.cssSize=[0,0];
    this.resizeObserver=new ResizeObserver(()=>this.resize());
  }
  complete(){if(!this.completed){this.completed=true;queueMicrotask(()=>this.onComplete?.());}}
  mount(host) {
    Object.assign(this.canvas.style,{position:'absolute',inset:'0',width:'100%',height:'100%',display:'block',pointerEvents:'none'});
    this.canvas.setAttribute('aria-hidden','true');
    host.append(this.canvas);this.resizeObserver.observe(this.canvas);this.resize();
  }
  resize() {
    const rect=this.canvas.getBoundingClientRect();
    const dpr=globalThis.devicePixelRatio||1;
    const w=Math.max(1,Math.round(rect.width*dpr)),h=Math.max(1,Math.round(rect.height*dpr));
    if(this.canvas.width!==w||this.canvas.height!==h){this.canvas.width=w;this.canvas.height=h;}
    this.cssSize=[rect.width,rect.height];this.draw();
  }
  matrix() {
    const [x0,y0,x1,y1]=this.def.stage,sw=(x1-x0)/TWIPS,sh=(y1-y0)/TWIPS;
    const w=this.canvas.width,h=this.canvas.height;
    const s=Math.min(w/sw,h/sh);
    this.deviceScale=s;
    return [s/TWIPS,0,0,s/TWIPS,-x0*s/TWIPS,-y0*s/TWIPS];
  }
  draw() {
    const ctx=this.ctx;
    ctx.setTransform(1,0,0,1,0,0);ctx.globalAlpha=1;ctx.globalCompositeOperation='source-over';
    ctx.clearRect(0,0,this.canvas.width,this.canvas.height);
    this.renderer.render(ctx,this.root,this.matrix());
  }
  step(){this.root.advance(this);}
  play() {
    if(this.raf)return;
    const interval=1000/this.def.fps;
    const tick=now=>{
      this.raf=requestAnimationFrame(tick);
      if(!this.last){this.last=now;return;}
      this.carry+=now-this.last;this.last=now;
      let steps=0;
      while(this.carry>=interval&&steps<4){this.step();this.carry-=interval;steps++;}
      if(this.carry>=interval)this.carry%=interval;
      if(steps)this.draw();
    };
    this.raf=requestAnimationFrame(tick);
  }
  pause(){if(this.raf)cancelAnimationFrame(this.raf);this.raf=0;this.last=0;this.carry=0;}
  destroy() {
    this.pause();this.resizeObserver.disconnect();this.canvas.remove();
    this.canvas.width=this.canvas.height=0;this.renderer.recolored.clear();
  }
}
