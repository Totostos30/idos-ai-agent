import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {moveCapsule,serializeSaves,clipboardText,timerSnapshot,invalidateBar,barItem} from '../../src/island-actions.js';
import {importDesign,exportDesign} from '../../src/island-design.js';
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
async function moduleWithCore(path,core){
  globalThis.regressionCore=core;
  const source=(await readFile(new URL(path,import.meta.url),'utf8')).replace(/import \{ core \} from "\.\/rpc.js";/,'const core=globalThis.regressionCore;');
  return import('data:text/javascript;base64,'+Buffer.from(source).toString('base64')+'#'+Math.random());
}
test('capsule arrows cross adjacent blocks of different widths and survive packing',async()=>{
  globalThis.window={};globalThis.location={search:''};
  const {placements}=await import('../../src/island-layout.js');
  const original=placements({},'capsule',['battery','clock','weather']);
  const moved=moveCapsule(original,'battery',1);
  const packed=placements({visual_layout:{capsule:moved}},'capsule',Object.keys(original));
  assert.ok(packed.clock.x<packed.battery.x);
  assert.ok(packed.battery.x<packed.weather.x);
  assert.deepEqual(moveCapsule(moved,'battery',-1),original);
});
test('serializeSaves persists every queued save in order',async()=>{
  const gate=deferred(),saved=[];
  const save=serializeSaves(async values=>{saved.push(values.v);if(saved.length===1)await gate.promise;});
  const first=save({v:'spectrum'});await Promise.resolve();
  const second=save({v:'waveform'});assert.deepEqual(saved,['spectrum']);
  gate.resolve();await Promise.all([first,second]);assert.deepEqual(saved,['spectrum','waveform']);
});
test('design rejects corrupt nested panel sizes before save',()=>{
  for(const size of [null,[],false,'bad',{w:-1},{h:'460'},{w:0},{h:null}])assert.throws(()=>importDesign(exportDesign({panel_size:{now:size}})));
  assert.equal(importDesign(exportDesign({panel_size:{now:{h:400,w:500}}}))['island.panel_size'].now.h,400);
});
test('legacy corrupt panel settings cannot crash rendering',async()=>{
  globalThis.window={};globalThis.location={search:''};
  const {panelSize}=await import('../../src/island-panel.js');
  assert.deepEqual(panelSize(null,{width:1000,height:800}),{w:560,h:460});
});
test('clipboard errors never substitute the truncated preview',async()=>{
  for(const result of [null,{error:'deleted'},{preview:'short'}])await assert.rejects(clipboardText({try:async()=>result},1));
  const full='x'.repeat(1000);assert.equal(await clipboardText({try:async()=>({text:full})},1),full);
});
test('timer snapshot replaces stale IDs, including an empty snapshot',()=>{
  let timers=new Map([['old',{id:'old'}]]);timers=timerSnapshot([{id:'new',ends_at:123}]);
  assert.equal(timers.has('old'),false);assert.equal(timers.get('new').state,'running');
  assert.equal(timerSnapshot([]).size,0);
});
test('edited search cannot run a previous result even before debounce',()=>{
  const bar={text:'old',resultsText:'old',items:[{action:'old'}],sel:0};
  assert.ok(barItem(bar,0));bar.text='new';assert.equal(barItem(bar,0),undefined);
  invalidateBar(bar);assert.deepEqual(bar.items,[]);
});
test('cancel during transcription suppresses action and late UI state',async()=>{
  const gate=deferred(),calls=[],states=[];
  const {Mic}=await moduleWithCore('../../src/voice.js',{call:async(method)=>{calls.push(method);return gate.promise;}});
  const mic=new Mic(s=>states.push(s));mic.active=true;mic.chunks=[new Float32Array(20000)];
  const stop=mic.stop();mic.cancel();gate.resolve({text:'do not send'});await stop;
  assert.deepEqual(calls,['voice.transcribe']);assert.equal(states.at(-1).state,'idle');
});
test('new voice session cannot change old transcription mode or receive its result',async()=>{
  const gate=deferred(),calls=[];
  const {Mic}=await moduleWithCore('../../src/voice.js',{call:async(method)=>{calls.push(method);return gate.promise;}});
  const mic=new Mic();mic.active=true;mic.mode='ask';mic.chunks=[new Float32Array(20000)];
  const stop=mic.stop();mic.cancel();mic.mode='dictation';gate.resolve({text:'old'});await stop;
  assert.deepEqual(calls,['voice.transcribe']);
});
test('offline RPC rejects instead of replaying actions on reconnect',async()=>{
  let source=await readFile(new URL('../../src/rpc.js',import.meta.url),'utf8');
  source=source.replace('import { invoke, sleep, view } from "./shell.js";',"const invoke=()=>new Promise(()=>{}),sleep=()=>new Promise(()=>{}),view='island';");
  const {core}=await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'));
  await assert.rejects(core.call('recorder.toggle'),/Нет связи/);
  const sent=[];core.connected=true;core.ws={readyState:1,send:raw=>sent.push(JSON.parse(raw))};
  assert.equal(sent.length,0);
  const request=core.call('status.state');core.receive(JSON.stringify({id:sent[0].id,result:{ok:true}}));
  assert.deepEqual(await request,{ok:true});
  core.ws.send=()=>{throw Error('closed during send');};
  await assert.rejects(core.call('status.state'),/closed during send/);
  assert.equal(core.pending.size,0);
});
test('custom prefix resolves theme slug and preserves custom accent',async()=>{
  const props=new Map();globalThis.document={documentElement:{dataset:{},style:{setProperty:(k,v)=>props.set(k,v),removeProperty:k=>props.delete(k)}}};
  globalThis.localStorage={setItem(){}};globalThis.matchMedia=()=>({matches:false});
  const theme=await moduleWithCore('../../src/theme.js',{call:async()=>[{slug:'mine',base:'dark',vars:{'--accent':'#123456'}}]});
  await theme.loadCustomThemes();theme.applyTheme({preset:'custom:mine'});
  assert.equal(document.documentElement.dataset.scheme,'custom:mine');assert.equal(props.get('--accent'),'#123456');
  theme.applyTheme({preset:'light'});assert.equal(props.has('--accent'),false);
});
