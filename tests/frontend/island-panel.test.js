import test from 'node:test';
import assert from 'node:assert/strict';

// panelSize is pure; the module's DOM imports only run when resizePanel is called.
globalThis.window={};
globalThis.location={search:''};
const {panelSize,resizePanel}=await import('../../src/island-panel.js');

const VIEW={width:1000,height:800};

test('panelSize keeps a valid saved size inside the viewport',()=>{
  assert.deepEqual(panelSize({w:600,h:500},VIEW),{w:600,h:500});
});

test('panelSize falls back per axis when a value is unusable',()=>{
  assert.deepEqual(panelSize({w:-1,h:'bad'},VIEW),{w:560,h:460});
  assert.deepEqual(panelSize({w:600,h:-5},VIEW),{w:600,h:460});
  assert.deepEqual(panelSize({w:Infinity,h:400},VIEW),{w:560,h:400});
});

test('panelSize clamps to the viewport with a 32px margin',()=>{
  assert.deepEqual(panelSize({w:9999,h:9999},VIEW),{w:968,h:768});
});

test('panelSize enforces a minimum even in a tiny viewport',()=>{
  assert.deepEqual(panelSize({w:100,h:100},{width:320,height:240}),{w:288,h:208});
  assert.deepEqual(panelSize({w:10,h:10},{width:100,height:100}),{w:240,h:180});
});

test('panelSize never returns a negative or zero size',()=>{
  for(const view of [{width:0,height:0},{width:-10,height:-10}]){
    const size=panelSize({w:50,h:50},view);
    assert.ok(size.w>0&&size.h>0,`viewport ${JSON.stringify(view)}`);
  }
});

test('panelSize accepts numeric strings',()=>{
  assert.deepEqual(panelSize({w:'600',h:'500'},VIEW),{w:600,h:500});
});

// Minimal DOM: el() in shell.js needs createElement/createTextNode/Node, and resizePanel
// needs a document-level listener registry plus pointer capture on the handle.
class FakeNode {}
globalThis.Node=FakeNode;

function makeElement(tag){
  const node=new FakeNode();
  node.tagName=tag;
  node.style={};
  node.attrs={};
  node.children=[];
  node.handlers=new Map();
  node.className='';
  node._classes=new Set();
  node.classList={
    add(c){node._classes.add(c);},
    remove(c){node._classes.delete(c);},
    contains(c){return node._classes.has(c);},
    toggle(c,on){on===undefined?(node._classes.has(c)?node._classes.delete(c):node._classes.add(c)):on?node._classes.add(c):node._classes.delete(c);},
  };
  node.setAttribute=(k,v)=>{node.attrs[k]=v;};
  node.getAttribute=(k)=>node.attrs[k];
  node.addEventListener=(t,f)=>{
    if(!node.handlers.has(t))node.handlers.set(t,[]);
    node.handlers.get(t).push(f);
  };
  node.append=(...kids)=>{node.children.push(...kids);};
  node.contains=()=>false;
  node.dispatchEvent=(event)=>{
    if(event.type&&node.handlers.has(event.type))node.handlers.get(event.type).slice().forEach(f=>f(event));
    return true;
  };
  node.setPointerCapture=()=>{};
  node.offsetWidth=560;node.offsetHeight=460;
  node.getBoundingClientRect=()=>({width:560,height:460});
  return node;
}

function stubDom({centered=true}={}){
  const doc=new FakeNode();
  doc.listeners=new Map();
  doc.createElement=(tag)=>makeElement(tag);
  doc.createTextNode=(text)=>{const n=new FakeNode();n.text=text;return n;};
  doc.addEventListener=(t,f)=>{
    if(!doc.listeners.has(t))doc.listeners.set(t,[]);
    doc.listeners.get(t).push(f);
  };
  doc.removeEventListener=(t,f)=>{
    const list=doc.listeners.get(t)||[];
    const i=list.indexOf(f);
    if(i>=0)list.splice(i,1);
  };
  doc.dispatch=(t,event)=>{
    (doc.listeners.get(t)||[]).slice().forEach(f=>f({...(event||{}),type:t}));
  };
  globalThis.document=doc;
  globalThis.getComputedStyle=()=>({marginLeft:centered?'10px':'0px'});
  globalThis.innerWidth=1000;
  globalThis.innerHeight=800;
  return doc;
}

function fakeNode(options={}){
  const node=makeElement('div');
  if(options.width!==undefined)node.offsetWidth=options.width;
  if(options.height!==undefined)node.offsetHeight=options.height;
  return {node};
}

// resizePanel binds its gesture to the handle it appends last.
function handle(node){
  return node.children[node.children.length-1];
}

// Fire one DOM event on a node produced by makeElement; the type is required so the
// node's own listener registry can dispatch it.
function fire(node,type,event={}){
  return node.dispatchEvent({...(event||{}),type});
}

// Simulate the full pointerdown that starts a resize gesture.
function startDrag(node,event={}){
  return fire(handle(node),'pointerdown',{
    button:0,pointerId:1,clientX:100,clientY:100,preventDefault(){},stopPropagation(){},...event});
}

test('resizePanel applies the saved size on creation',()=>{
  stubDom();
  const {node}=fakeNode();
  resizePanel(node,{w:600,h:500});
  assert.equal(node.style.width,'600px');
  assert.equal(node.style.height,'500px');
  assert.ok(handle(node),'a resize handle is appended');
});

test('resizePanel commits only on pointerup',()=>{
  const doc=stubDom();
  const {node}=fakeNode();
  const events=[];
  resizePanel(node,{w:560,h:460},{start:()=>events.push('start'),finish:s=>events.push(['finish',s]),cancel:()=>events.push('cancel'),change:s=>events.push(['change',s])});
  startDrag(node);
  assert.deepEqual(events,['start']);
  doc.dispatch('pointermove',{clientX:200,clientY:150});
  assert.ok(events.some(e=>Array.isArray(e)&&e[0]==='change'));
  doc.dispatch('pointerup',{});
  const finished=events.find(e=>Array.isArray(e)&&e[0]==='finish');
  assert.ok(finished,'finish fired on pointerup');
  assert.ok(finished[1].w>0&&finished[1].h>0);
  assert.equal(events.includes('cancel'),false);
});

test('resizePanel restores the origin size on pointercancel',()=>{
  const doc=stubDom();
  const {node}=fakeNode();
  const events=[];
  resizePanel(node,{w:560,h:460},{cancel:()=>events.push('cancel'),finish:()=>events.push('finish')});
  startDrag(node);
  doc.dispatch('pointermove',{clientX:300,clientY:300});
  doc.dispatch('pointercancel',{});
  assert.equal(node.style.width,'560px','origin width restored');
  assert.equal(node.style.height,'460px','origin height restored');
  assert.deepEqual(events,['cancel']);
});

test('resizePanel treats Escape as a cancel',()=>{
  const doc=stubDom();
  const {node}=fakeNode();
  const events=[];
  resizePanel(node,{w:560,h:460},{cancel:()=>events.push('cancel'),finish:()=>events.push('finish')});
  startDrag(node);
  doc.dispatch('keydown',{key:'Escape'});
  assert.deepEqual(events,['cancel']);
  assert.equal(node.style.width,'560px');
});

test('resizePanel ignores non-primary buttons',()=>{
  const doc=stubDom();
  const {node}=fakeNode();
  const events=[];
  resizePanel(node,{w:560,h:460},{start:()=>events.push('start')});
  startDrag(node,{button:2,clientX:0,clientY:0});
  assert.deepEqual(events,[]);
  assert.deepEqual(doc.listeners.get('pointermove')||[],[]);
});

test('resizePanel removes its listeners after the gesture',()=>{
  const doc=stubDom();
  const {node}=fakeNode();
  resizePanel(node,{w:560,h:460},{});
  startDrag(node);
  assert.ok((doc.listeners.get('pointermove')||[]).length>0);
  doc.dispatch('pointerup',{});
  assert.equal((doc.listeners.get('pointermove')||[]).length,0,'pointermove cleaned up');
  assert.equal(node.classList.contains('resizing'),false,'resizing class removed');
});
