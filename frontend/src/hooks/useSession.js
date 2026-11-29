import {useEffect,useState} from 'react';
import {fetchMe,logout,getToken,setToken,getWorkspace,setWorkspace} from '../api/auth.js';
export function useSession(){
 const [session,setSession]=useState(null),[loading,setLoading]=useState(true),[workspace,setSpace]=useState(getWorkspace());
 function clear(){setToken(null);setWorkspace(null);setSpace(null);setSession(null);}
 async function refresh(){if(!getToken()){setLoading(false);return;}try{const me=await fetchMe();const id=me.memberships.some(m=>m.workspace_id===getWorkspace())?getWorkspace():me.memberships[0]?.workspace_id;setWorkspace(id);setSpace(id);setSession(me);}catch(error){if(error.name!=='AbortError')clear();}finally{setLoading(false);}}
 useEffect(()=>{refresh();window.addEventListener('session-expired',clear);return ()=>window.removeEventListener('session-expired',clear);},[]);
 return {session,loading,workspace,selectWorkspace:id=>{setWorkspace(id);setSpace(id);},login:token=>{setToken(token);refresh();},logout:()=>{logout().catch(()=>{});clear();}};
}
