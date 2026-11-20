// Small state transitions shared by the island and regression tests.
export function moveCapsule(pos, key, direction) {
  const keys=Object.keys(pos).sort((a,b)=>pos[a].x-pos[b].x);
  const index=keys.indexOf(key), next=Math.max(0,Math.min(keys.length-1,index+direction));
  if(index<0)return pos;
  keys.splice(index,1);keys.splice(next,0,key);
  let x=0;
  return Object.fromEntries(keys.map(k=>{const p={...pos[k],x,y:0,h:1};x+=p.w;return [k,p];}));
}

export function serializeSaves(save) {
  let pending=Promise.resolve();
  return values=>{
    const snapshot=structuredClone(values);
    const result=pending.then(()=>save(snapshot));
    pending=result.catch(()=>{});
    return result;
  };
}

export async function clipboardText(client, itemId) {
  const result=await client.try('clipboard.get',{item_id:itemId});
  if(!result||result.error||typeof result.text!=='string')throw Error(result?.error||'Не удалось загрузить полный текст записи');
  return result.text;
}

export function timerSnapshot(timers) {
  return new Map(timers.map(timer=>[timer.id,{state:'running',...timer}]));
}

export function invalidateBar(bar) {
  bar.items=[];bar.sel=0;bar.resultsText=null;
}
export function barItem(bar,index) {
  return bar.resultsText===bar.text?bar.items[index]:undefined;
}
