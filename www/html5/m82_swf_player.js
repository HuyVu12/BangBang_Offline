/** Original menu artwork playback.
 * The SWFs were converted ahead of time (scripts/swf_canvas) into verified
 * shape/timeline data that m90_canvas_movie.js draws on a <canvas>. UI,
 * networking, game state and combat remain in the HTML5 client.
 */
import {CanvasMoviePlayer,loadCanvasMovie} from './m90_canvas_movie.js';

const SHA256=/^[a-f0-9]{64}$/;

export class M82OriginalMenuMovie {
  constructor(host,asset,onState=()=>{}) {
    this.host=host;this.asset=asset;this.onState=onState;this.serial=0;
    this.active=false;this.failed=false;this.player=null;this.loading=null;
  }
  async start() {
    if(this.active||this.failed)return;
    this.active=true;const serial=++this.serial;this.controller=new AbortController();
    this.onState('loading');
    let player;
    const operation=(async()=>{
      try {
        const sha=this.asset.nativeMovie?.sha256;
        if(!SHA256.test(sha||''))throw new Error('Unknown menu artwork.');
        const definition=await loadCanvasMovie(sha,this.controller.signal);
        if(serial!==this.serial||!this.active||!this.host.isConnected)return;
        player=new CanvasMoviePlayer(definition);this.player=player;
        player.canvas.style.visibility='hidden';
        player.mount(this.host);
        player.canvas.style.visibility='visible';player.play();this.onState('playing');
      } catch(error) {
        player?.destroy();
        if(serial!==this.serial||!this.active)return;
        this.failed=true;this.active=false;this.player=null;
        this.host.dataset.nativeMovieError=String(error?.message||error);
        this.onState('fallback');
      } finally {
        if(serial!==this.serial&&player)player.destroy();
        if(this.loading===operation)this.loading=null;
      }
    })();
    this.loading=operation;return operation;
  }
  stop() {
    if(!this.active&&!this.player)return;
    this.active=false;++this.serial;this.controller?.abort();
    const player=this.player;this.player=null;player?.destroy();
    this.onState('still');
  }
  dispose(){this.stop();this.onState=()=>{};}
}
