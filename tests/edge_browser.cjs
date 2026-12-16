// Optional browser smoke test. Requires Node 22+, Python 3.11+, and a Chromium executable.
// node tests/edge_browser.cjs <browser> <scratch-directory> [python] [checkout]
// Uses a new local service, disposable DB, and separate browser profile. No npm packages.
'use strict';
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const [, , browser, scratch, python = 'python', repo = path.join(__dirname, '..')] = process.argv;
assert(browser && scratch && typeof WebSocket === 'function', 'Specify browser, existing scratch directory and Node 22+');
const root = fs.realpathSync(scratch);
const dir = fs.mkdtempSync(path.join(root, 'relay-smoke-'));
const env = {...process.env, TMP: dir, TEMP: dir, TMPDIR: dir};
const options = {cwd: dir, env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe']};
const project = 'kz-proof';
const db = path.join(dir, 'fixture.sqlite3');
const args = ['-I','-B','-S','-X','utf8',path.resolve(repo,'app.py'),'--db',db,'--port','0','--no-browser'];
let service, chrome, socket, base, session, seq = 0;
const errors = [], responses = new Map();

async function until(check, description) {
  const start = Date.now();
  while (Date.now()-start < 8000) {
    const result = await check();
    if (result) return result;
    await delay(60);
  }
  throw Error('Timeout: '+description);
}
function start(command, flags) {
  const child = spawn(command, flags, options);
  child.on('error', e => errors.push(e.message));
  child.output = '';
  for (const stream of [child.stdout, child.stderr]) {
    stream.on('data', data => { child.output = (child.output + data).slice(-16384); });
  }
  return child;
}
async function post(rows) {
  const res = await fetch(base+'api/events', {redirect:'error', method:'POST',
    headers:{'X-Lab':'AgentScope','Content-Type':'application/json'},body:JSON.stringify(rows)});
  assert.equal(res.status,200);
  assert.equal((await res.json()).inserted,rows.length);
}
async function fixture() {
  const from = Date.now()-30000;
  const row = (id,t,agent,kind,details) => ({
    project, id, agent, kind, ts:new Date(from+t).toISOString(), ...details
  });
  const request = {to:'b', artifact:'diagram', version:'1', task:'draw'};
  await post([
    row('a',0,'a','agent',{name:'Maker',role:'Writer'}),
    row('b',0,'b','agent',{name:'Reader',role:'Reviewer'}),
    row('draw',1,'a','task',{task:'draw',status:'running'}),
    row('check',2,'b','task',{task:'check',status:'waiting',depends:['draw']}),
    row('file',3,'a','artifact',{artifact:'diagram',version:'1',path:'demo.svg',task:'draw'}),
    row('first',4,'a','review_request',{...request,text:'<i>literal</i>'}),
    row('second',4,'a','review_request',request),
    ...Array.from({length:12},(_,i)=>row('note'+i,4,'a','note',{text:'simultaneous'})),
    row('later',5,'b','review',{artifact:'diagram',version:'1',result:'pass'})
  ]);
  // A different latest project must not override an explicit deep link.
  await post([{...row('a',6,'a','agent',{name:'Other',role:'Other'}),project:'kz-unrelated'}]);
}
function send(method, params={}) {
  const id = ++seq;
  return new Promise((resolve,reject)=>{
    const timer = setTimeout(()=>reject(Error('No CDP response: '+method)),6000);
    responses.set(id, data=>{
      clearTimeout(timer);
      responses.delete(id);
      if (data.error) reject(Error(data.error.message)); else resolve(data.result);
    });
    socket.send(JSON.stringify({id,method,params,sessionId:session}));
  });
}
async function evaluate(expression) {
  const value = await send('Runtime.evaluate',{expression,returnByValue:true});
  assert(!value.exceptionDetails, value.exceptionDetails?.text);
  return value.result.value;
}
async function smoke() {
  service = start(python,args);
  base = await until(()=>service.output.match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0],'service');
  assert.notEqual(new URL(base).port,'18744','Refuse the default service port');
  await fixture();
  chrome = start(browser, [
    '--headless=new','--no-first-run','--disable-extensions','--disable-background-networking',
    '--disable-sync','--disable-component-update','--remote-debugging-port=0',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1',
    '--proxy-server=http://127.0.0.1:9','--proxy-bypass-list=localhost;127.0.0.1',
    '--user-data-dir='+path.join(dir,'browser'),'about:blank'
  ]);
  const url = await until(()=>chrome.output.match(/ws:\/\/127\.0\.0\.1:\d+\/devtools\/browser\/[\w-]+/)?.[0],'browser');
  assert.notEqual(new URL(url).port,'18744','Unexpected debugger port');
  socket = new WebSocket(url);
  socket.onmessage = event => {
    const msg = JSON.parse(event.data);
    if (msg.id) responses.get(msg.id)?.(msg);
    if (msg.method === 'Runtime.exceptionThrown') errors.push('JavaScript exception');
    if (msg.method === 'Network.requestWillBeSent') {
      const dest = msg.params.request.url;
      if (/^https?:/.test(dest) && !dest.startsWith(base)) errors.push('Non-local request');
    }
  };
  await once(socket,'open');
  const page = (await send('Target.getTargets')).targetInfos.find(x=>x.type==='page');
  session = (await send('Target.attachToTarget',{targetId:page.targetId,flatten:true})).sessionId;
  for (const api of ['Runtime','Network','Page']) await send(api+'.enable');
  await send('Emulation.setDeviceMetricsOverride',{width:1366,height:768,mobile:false,deviceScaleFactor:1});
  await send('Page.navigate',{url:base+'?project='+project});
  const edge = 'document.querySelector(".as-edge[data-type=review_request][role=button]")';
  await until(()=>evaluate('!!'+edge),'review request');
  assert.equal(await evaluate('document.querySelector("#project").value'),project);
  assert(await evaluate('!!document.querySelector("#waiting-panel [data-wait-task=check]")'));
  await evaluate(edge+'.focus()');
  for (const type of ['rawKeyDown','keyUp']) {
    await send('Input.dispatchKeyEvent',{type,key:'Enter',code:'Enter',windowsVirtualKeyCode:13});
  }
  const ids = '[...document.querySelectorAll("#edgeInspector article[data-event-id]")].map(x=>x.dataset.eventId).sort()';
  await until(()=>evaluate(ids+'.length===2'),'two simultaneous requests');
  assert.deepEqual(await evaluate(ids),['first','second']);
  const drawer = 'document.querySelector("#edgeInspector")';
  assert((await evaluate(drawer+'.textContent')).includes('<i>literal</i>'));
  assert(!await evaluate(drawer+'.querySelector("i")!==null'));
  assert(await evaluate('!!document.querySelector("#edgeInspector button[data-event-id=later]")'));
  await evaluate('document.querySelector("#edgeInspector button[data-event-id=first]").click()');
  await until(()=>evaluate('document.activeElement.dataset.astEvent==="first"'),'exact timeline item');
  assert(await evaluate('document.querySelector("#ast-feed [aria-current=true]").dataset.astEvent==="first"'));
  await evaluate('document.querySelector("#ast-to-map").click()');
  await until(()=>evaluate('!'+drawer+'.hidden'),'back to historical evidence');
  assert.deepEqual(await evaluate(ids),['first','second']);
  assert(!await evaluate('!!document.querySelector("#edgeInspector button[data-event-id=later]")'));
  await evaluate('document.querySelector("#ast-live").click()');
  await until(()=>evaluate('!!document.querySelector("#edgeInspector button[data-event-id=later]")'),'live review');
  assert.deepEqual(errors,[]);
  console.log('PASS: deep link, wait queue, keyboard, escaping, grouped requests, exact seek, historical and live evidence');
}
async function close(child) {
  if (!child || child.exitCode!==null || !child.pid) return;
  const ended = once(child,'exit');
  const timer = setTimeout(()=>child.kill(),3500);
  try { await ended; } finally { clearTimeout(timer); }
}
smoke().catch(e=>{ console.error(e.message);process.exitCode=1; }).finally(async()=>{
  if (socket?.readyState===1) await send('Browser.close').catch(()=>{});
  socket?.close();
  if (base) await close(start(python,[...args,'--stop']));
  await Promise.all([close(service),close(chrome)]);
  // Leave the isolated profile to the caller; never recursively remove a supplied path.
  console.log('Temporary fixture and browser profile:',dir);
});