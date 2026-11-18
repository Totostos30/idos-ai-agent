import test from 'node:test';
import assert from 'node:assert/strict';
import {moveCapsule,serializeSaves,clipboardText,timerSnapshot,invalidateBar,barItem} from '../../src/island-actions.js';
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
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
