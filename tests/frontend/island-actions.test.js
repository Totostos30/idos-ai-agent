import test from 'node:test';
import assert from 'node:assert/strict';
import {moveCapsule,serializeSaves,clipboardText,timerSnapshot,invalidateBar,barItem} from '../../src/island-actions.js';

// Capsule ordering: blocks are laid out left to right, each new x is the running width sum.
test('moveCapsule swaps neighbours and repacks x without gaps',()=>{
  const start={a:{x:0,y:0,w:2,h:1},b:{x:2,y:0,w:3,h:1},c:{x:5,y:0,w:1,h:1}};
  const moved=moveCapsule(start,'a',1);
  assert.deepEqual(Object.keys(moved).sort(),['a','b','c']);
  assert.equal(moved.b.x,0);
  assert.equal(moved.a.x,3);
  assert.equal(moved.c.x,5);
  assert.deepEqual(moveCapsule(moved,'a',-1),start);
});

test('moveCapsule clamps at both ends and ignores unknown keys',()=>{
  const pos={a:{x:0,y:0,w:2,h:1},b:{x:2,y:0,w:2,h:1}};
  assert.deepEqual(moveCapsule(pos,'a',-1),pos,'first block cannot move left');
  assert.deepEqual(moveCapsule(pos,'b',1),pos,'last block cannot move right');
  assert.equal(moveCapsule(pos,'nope',1),pos,'unknown key returns input unchanged');
});

test('moveCapsule forces a single row with height 1',()=>{
  const moved=moveCapsule({a:{x:0,y:7,w:2,h:5},b:{x:2,y:3,w:2,h:9}},'b',-1);
  for(const p of Object.values(moved)) assert.equal(p.y,0), assert.equal(p.h,1);
});

// Saves are serialized, and each call captures its own snapshot so a later mutation cannot bleed in.
test('serializeSaves keeps order and snapshots the payload',async()=>{
  const seen=[];
  const save=serializeSaves(async values=>{seen.push(values.v);});
  const payload={v:'first'};
  const first=save(payload);
  payload.v='mutated';
  await first;
  await save({v:'second'});
  assert.deepEqual(seen,['first','second']);
});

test('serializeSaves continues after a rejected save',async()=>{
  const seen=[];
  const save=serializeSaves(async values=>{seen.push(values.v);if(values.v==='boom')throw Error('nope');});
  await assert.rejects(save({v:'boom'}),/nope/);
  await save({v:'after'});
  assert.deepEqual(seen,['boom','after']);
});

// Clipboard: only a full-text answer is acceptable, never the truncated preview.
test('clipboardText returns the full text',async()=>{
  const text=await clipboardText({try:async()=>({text:'полный текст'})},7);
  assert.equal(text,'полный текст');
});

test('clipboardText rejects preview-only, null and error answers',async()=>{
  for(const answer of [null,undefined,{preview:'short'},{error:'запись удалена'},{}])
    await assert.rejects(clipboardText({try:async()=>answer},1),Error);
});

test('clipboardText surfaces the core error message',async()=>{
  await assert.rejects(clipboardText({try:async()=>({error:'нет записи'})},1),/нет записи/);
});

// Timers: a snapshot replaces the previous map wholesale, including when it is empty.
test('timerSnapshot replaces stale entries and marks them running',()=>{
  const timers=timerSnapshot([{id:'t1',ends_at:10},{id:'t2',ends_at:20}]);
  assert.deepEqual([...timers.keys()],['t1','t2']);
  assert.equal(timers.get('t1').state,'running');
  assert.equal(timers.get('t1').ends_at,10);
});

test('timerSnapshot of an empty list clears everything',()=>{
  assert.equal(timerSnapshot([]).size,0);
});

test('timerSnapshot does not let the core override the state',()=>{
  const timers=timerSnapshot([{id:'t1',state:'running'},{id:'t2',state:'done'}]);
  assert.equal(timers.get('t2').state,'done','explicit state wins over the default');
});

// Command bar: a stale result must never run against edited text.
test('barItem is undefined once the text changed',()=>{
  const bar={text:'погода',resultsText:'погода',items:[{action:'weather'}],sel:0};
  assert.equal(barItem(bar,0).action,'weather');
  bar.text='погода казань';
  assert.equal(barItem(bar,0),undefined);
});

test('invalidateBar drops items, selection and the result marker',()=>{
  const bar={text:'x',resultsText:'x',items:[{action:'a'}],sel:3};
  invalidateBar(bar);
  assert.deepEqual(bar.items,[]);
  assert.equal(bar.sel,0);
  assert.equal(bar.resultsText,null);
  assert.equal(barItem(bar,0),undefined);
});

test('barItem returns undefined for a missing index',()=>{
  const bar={text:'x',resultsText:'x',items:[],sel:0};
  assert.equal(barItem(bar,5),undefined);
});
