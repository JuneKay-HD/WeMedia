export const activeStatuses=new Set(['PENDING','PLANNING','RETRIEVING','WRITING','AUDIO_QUEUED','GENERATING_AUDIO','GENERATING_VIDEO','GENERATING_FIRST_FRAMES','GENERATING_FINAL']);
export function startPolling({load,onData,onError,isHidden=()=>document.hidden,subscribe,setTimer=setTimeout,clearTimer=clearTimeout}){
 let stopped=false,timer,controller,failures=0,generation=0;
 async function tick(){
  if(stopped||isHidden())return;
  const current=++generation; controller=new AbortController();
  try{const data=await load(controller.signal);if(stopped||current!==generation)return;
   failures=0;onData(data);if(!activeStatuses.has(data.status))return;
  }catch(error){if(stopped||current!==generation||error.name==='AbortError')return;failures++;onError(error);}
  timer=setTimer(tick,failures?Math.min(30000,1000*2**failures):1500);
 }
 const unsubscribe=subscribe?.(()=>{clearTimer(timer);generation++;controller?.abort();if(!isHidden())tick();});
 tick();return ()=>{stopped=true;generation++;clearTimer(timer);controller?.abort();unsubscribe?.();};
}
