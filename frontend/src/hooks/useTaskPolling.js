import {useEffect,useRef} from 'react';
import {getTask} from '../api/content.js';
import {startPolling} from './polling.js';
export function useTaskPolling(taskId,{enabled,onData,onError,load}){
 const callbacks=useRef({onData,onError});callbacks.current={onData,onError};
 useEffect(()=>{
  if(!taskId||!enabled)return;
  return startPolling({load:load??(signal=>getTask(taskId,signal)),onData:data=>callbacks.current.onData(data),onError:error=>callbacks.current.onError(error),subscribe:fn=>{document.addEventListener('visibilitychange',fn);return ()=>document.removeEventListener('visibilitychange',fn);}});
 },[taskId,enabled]);
}
