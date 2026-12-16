// 组织、任务依赖与审查渲染分层。仅仅拖动改变的是本浏览器坐标，不修改事件。
'use strict';
window.ASTopology=ctx=>{
 const {display,report,reason,amount,esc,icon,fmt,time,dur,status,select,getData,notify,show,empty,roleIcon,reviewResult}=ctx;
 const $=s=>document.querySelector(s),root=$('#panel-topology'),canvas=$('#as-canvas'),world=$('#as-world'),nodes=$('#as-nodes'),wires=$('#as-wires'),side=$('#as-detail');
 const W=222,H=108,colors={parent:'#7b9ff4',assign:'#93e98d',depends:'#4de5db',review_request:'#f6a47c',review:'#f6c177',handoff:'#c398ff'};
 const pathLabel={parent:'上级 → 下属',assign:'派活人 → 经手人',depends:'前置任务 → 后续任务',review_request:'送审人 → 审查人',review:'审查人 → 作者',handoff:'原经手人 → 新经手人'};
 let snapshot,project='',picked='',memberMap=new Map(),positions=new Map(),members=[],links=[],focusSet=new Set(),cacheKey='';
 let scale=1,tx=0,ty=0,drag=null,fitPending=true,layoutCount=0,roster=false,ignoreClick=false,lastKey='';
 
 function hash(s){let h=2166136261;for(const c of s){h=Math.imul(h^c.charCodeAt(0),16777619);}return (h>>>0).toString(36);}
 function loadPositions(){
   try {return JSON.parse(localStorage.getItem(cacheKey)||'{}')||{};}catch{return {};}
 }
 function savePositions(){
   const p=loadPositions();
   for(const [id,point] of positions)p[hash(id)]=point;
   try{localStorage.setItem(cacheKey,JSON.stringify(p));}catch{notify('此浏览器未允许保存布局，本次仍可拖动。');}
 }
 function initial(n){
   if(n===1)return [[0,0]];
   if(n===2)return [[0,0],[338,0]];
   if(n===3)return [[153,0],[0,175],[306,175]];
   if(n===4)return [[0,0],[338,0],[0,180],[338,180]];
   if(n===5)return [[310,0],[0,62],[620,62],[123,240],[497,240]];
   const ring=[[310,0],[0,45],[620,45],[0,230],[620,230],[310,276]];
   if(n===6)return ring;
   if(n===7)return [[310,138],...ring];
   const cols=Math.max(3,Math.ceil(Math.sqrt(n*1.15)));
   return Array.from({length:n},(_,i)=>[i%cols*302,Math.floor(i/cols)*166]);
 }
 function place(){
   positions.clear();
   const pts=initial(members.length),cached=loadPositions();
   const sorted=[...members].sort((a,b)=>Number(!!a.parent)-Number(!!b.parent));
   sorted.forEach((a,i)=>{
     const p=cached[hash(a.id)];
     const ok=Array.isArray(p)&&p.length===2&&p.every(n=>Number.isFinite(n)&&Math.abs(n)<100000);
     positions.set(a.id,ok?p:pts[i]);
   });
   layoutCount=members.length;
 }
 function transform(){
   world.style.transform='translate('+tx+'px,'+ty+'px) scale('+scale+')';
   $('#as-scale').textContent=Math.round(scale*100)+'%';
 }
 let fittedWidth=0,fittedHeight=0;
 function fit(){
   const rect=canvas.getBoundingClientRect();if(!rect.width||!rect.height||!positions.size){fitPending=true;return;}
   fittedWidth=rect.width;fittedHeight=rect.height;
   const pts=[...positions.values()],xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]);
   const x=Math.min(...xs),y=Math.min(...ys),w=Math.max(...xs)+W-x,h=Math.max(...ys)+H-y;
   const margin=rect.width<540?12:24;
   scale=Math.max(.32,Math.min(1.18,(rect.width-2*margin)/w,(rect.height-34)/h));
   tx=(rect.width-w*scale)/2-x*scale;ty=(rect.height-h*scale)/2-y*scale;
   fitPending=false;transform();
 }
 function zoom(factor,ox=canvas.clientWidth/2,oy=canvas.clientHeight/2){
   const old=scale;scale=Math.max(.25,Math.min(2.4,scale*factor));tx=ox-(ox-tx)*scale/old;ty=oy-(oy-ty)*scale/old;transform();
 }
 // Only the projected snapshot is authoritative. Keep every accepted event behind each
 // grouped line; a current owner/status is not the event that caused a dependency.
 let selectedEdge='',edgeMap=new Map();
 wires.removeAttribute('aria-hidden');
 wires.setAttribute('role','group');
 wires.setAttribute('aria-label','协作关系，按回车或空格查看证据');
 function buildLinks(){
   const all=[],key=new Map(),jobs=new Map(snapshot.tasks.map(t=>[t.id,t]));
   function add(type,a,b,hint='',relation=null) {
     if(!Object.hasOwn(pathLabel,type)||!memberMap.has(a)||!memberMap.has(b)||a===b)return;
     const tag=JSON.stringify([type,a,b]);
     if(!key.has(tag)){
       const link={key:tag,type,a,b,hints:new Set(),relations:[]};
       key.set(tag,link);all.push(link);
     }
     const link=key.get(tag);
     if(hint)link.hints.add(hint);
     if(relation)link.relations.push(relation);
   }
   for(const a of members)add('parent',a.parent,a.id);
   for(const t of snapshot.tasks)for(const dep of t.depends||[]){
     const before=jobs.get(dep);
     if(before)add('depends',before.agent,t.agent,before.title+' → '+t.title);
   }
   for(const r of snapshot.reviews){
     const hint=r.artifact+' · '+r.version+' · '+(r.valid?'独立通过':(r.reason||'审查记录'));
     add('review',r.agent,r.author,hint,{type:'review',sender:r.agent,receiver:r.author,
       id:r.id,ts:r.ts,artifact:r.artifact,version:r.version,task:r.task});
   }
   for(const e of snapshot.relations||[]){
     const hint=e.type==='review_request'?e.artifact+' · '+e.version:jobs.get(e.task)?.title||e.task;
     add(e.type,e.sender,e.receiver,hint,e);
   }
   for(const l of all){
     // Keep opposite relations of one type separately selectable on the same pair.
     l.shift=key.has(JSON.stringify([l.type,l.b,l.a]))?(l.a<l.b?-2.5:2.5):0;
   }
   return all;
 }
 // In the six-seat ring the centre is the gauge; with seven it is a real
 // member. Route across open gaps between the existing cards, never move them.
 function crossGap(x,xx,y,k){
   const blocks=[];
   const left=Math.min(x,xx)+18,right=Math.max(x,xx)-18;
   for(const [px,py] of positions.values())if(px>left&&px+W<right)blocks.push([py,py+H]);
   if(members.length===6)blocks.push([131,253]);
   blocks.sort((a,b)=>a[0]-b[0]);
   let best=Infinity,chosen=null;
   for(let i=1;i<blocks.length;i++){
     const lo=blocks[i-1][1],hi=blocks[i][0],mid=(lo+hi)/2,distance=Math.abs(mid-y);
     if(hi-lo<16||distance>=best)continue;
     best=distance;
     chosen=mid+(k-4)*Math.min(.5,(hi-lo-7)/44);
   }
   return chosen;
 }
 // 端点从卡片边缘起算，避免连线箭头埋在卡片下。中央纵线绕开进度盘。
 function path(l){
   let [x,y]=positions.get(l.a),[xx,yy]=positions.get(l.b);
   const dx=xx-x,dy=yy-y,k={parent:0,assign:15,depends:7,review_request:-15,review:-7,handoff:23}[l.type]+l.shift;
   x+=W/2;y+=H/2;xx+=W/2;yy+=H/2;
   if(Math.abs(dx)>Math.abs(dy)*1.2){
     const d=Math.sign(dx);x+=d*W/2;xx-=d*(W/2+6);y+=k;yy+=k;
     const h=Math.max(32,Math.abs(xx-x)*.51);
     if((members.length===6||members.length===7)&&Math.abs(dx)>500){
       const channel=crossGap(x,xx,y-k,k);
       if(channel!==null){
         return `M${x} ${y} C${x+d*34} ${y},${x+d*35} ${channel},${x+d*69} ${channel} H${xx-d*69} C${xx-d*35} ${channel},${xx-d*34} ${yy},${xx} ${yy}`;
       }
     }
     if(Math.abs(dy)<30&&Math.abs(dx)>500){
       const swing=(y<180?119:265)+k-y;
       return `M${x} ${y} C${x+d*82} ${y},${x+d*72} ${y+swing},${(x+xx)/2} ${y+swing} S${xx-d*85} ${yy},${xx} ${yy}`;
     }
     return `M${x} ${y} C${x+d*h} ${y},${xx-d*h} ${yy},${xx} ${yy}`;
   }
   const d=Math.sign(dy)||1;y+=d*H/2;yy-=d*(H/2+6);x+=k;xx+=k;
   if(Math.abs(dx)<60&&Math.abs(dy)>225&&x>290&&x<530){
     if(members.length===6||members.length===7){
       const lane=x-k+(l.type==='review'||l.type==='review_request'?154:-154)+k*.8;
       return `M${x} ${y} C${x} ${y+d*13},${lane} ${y+d*7},${lane} ${y+d*24} V${yy-d*24} C${lane} ${yy-d*7},${xx} ${yy-d*13},${xx} ${yy}`;
     }
     const bend=(l.type==='review'||l.type==='review_request'?154:-154)+k;
     return `M${x} ${y} C${x} ${y+d*32},${x+bend} ${y},${x+bend} ${(y+yy)/2} S${xx} ${yy-d*32},${xx} ${yy}`;
   }
   const h=Math.max(26,Math.abs(yy-y)*.46);
   return `M${x} ${y} C${x} ${y+d*h},${xx} ${yy-d*h},${xx} ${yy}`;
 }
 function edgeEvent(detail){
   document.dispatchEvent(new CustomEvent('as:edge-select',{detail}));
 }
 function markEdge(key){
   selectedEdge=key;
   for(const el of wires.querySelectorAll('.as-edge[role="button"]')){
     el.setAttribute('aria-pressed',String(el.dataset.edgeKey===key));
   }
 }
 function clearEdge(){
   if(!selectedEdge)return;
   markEdge('');edgeEvent(null);
 }
 function edgeFocus(key){
   for(const el of wires.querySelectorAll('.as-edge[role="button"]')){
     if(el.dataset.edgeKey===key){el.focus({preventScroll:true});return true;}
   }
   return false;
 }
 document.addEventListener('as:edge-clear',e=>{
   const {key=selectedEdge,restoreFocus=false}=e.detail||{};
   if(key&&selectedEdge&&key!==selectedEdge)return;
   markEdge('');
   if(restoreFocus&&!root.hidden){
     if(!key||!edgeFocus(key))$('#graph-view').focus({preventScroll:true});
     // On a narrow screen the inspector is below the graph. Restore the
     // viewport as well as DOM focus, without resetting canvas pan or zoom.
     const box=canvas.getBoundingClientRect(),bottom=innerHeight-$('#as-transport').offsetHeight;
     if(!canvas.hidden&&(box.top<0||box.bottom>bottom))canvas.scrollIntoView({block:'center'});
   }
 });
 function chooseEdge(key){
   const link=edgeMap.get(key);
   if(!link||roster||root.hidden||project!==getData().project)return;
   const {type,a:sender,b:receiver}=link,relations=link.relations.map(r=>({...r}));
   const ids=relations.map(r=>r.id).filter(Boolean);
   markEdge(key);edgeFocus(key);
   edgeEvent({key,project,type,sender,receiver,ids,relations});
 }
 function draw(){
   const layer=$('#as-layer').value;
   const focus=wires.contains(document.activeElement)?document.activeElement.dataset.edgeKey:null;
   edgeMap=new Map();
   let html='<defs>'+Object.entries(colors).map(([type,c])=>`<marker id="tip-${type}" orient="auto" markerUnits="userSpaceOnUse" markerWidth="10" markerHeight="10" refX="6" refY="4"><path d="M0 0L8 4 0 8 2 4Z" fill="${c}"/></marker>`).join('')+'</defs>';
   const many=links.length>45;
   for (const l of links){
     if(layer!=='all'&&l.type!==layer)continue;
     const active=l.a===picked||l.b===picked,visible=focusSet.has(l.a)&&focusSet.has(l.b);
     if(many&&!active)continue;
     const run=!getData().at&&!ctx.offline()&&[l.a,l.b].some(id=>display(memberMap.get(id))==='running');
     const hints=[...l.hints];
     const desc=pathLabel[l.type]+'：'+memberMap.get(l.a).name+' → '+memberMap.get(l.b).name+(hints.length?' · '+hints.slice(0,4).join('；')+(hints.length>4?'…':''):'');
     const d=path(l),enabled=visible&&!roster;
     if(enabled)edgeMap.set(l.key,l);
     const label=pathLabel[l.type]+'：'+memberMap.get(l.a).name+' 到 '+memberMap.get(l.b).name+
       (l.relations.length?'，'+l.relations.length+' 条记录':'')+'，查看证据';
     const access=enabled?`role="button" tabindex="0" aria-pressed="${selectedEdge===l.key}" aria-label="${esc(label)}"`:'aria-hidden="true"';
     html+=`<g class="as-edge" data-edge-key="${esc(l.key)}" data-type="${l.type}" data-from="${esc(l.a)}" data-to="${esc(l.b)}" ${access}>
       <title>${esc(desc)}</title>
       ${enabled?`<path class="as-edge-hit" d="${d}" fill="none" stroke="transparent" stroke-width="16" pointer-events="stroke"/>`:''}
       <path class="as-wire ${l.type}${active&&run?' moving':''}" d="${d}" data-from="${esc(l.a)}" data-to="${esc(l.b)}" fill="none" stroke="${colors[l.type]}" stroke-width="${active?2:1.5}" marker-end="url(#tip-${l.type})" opacity="${visible?(active?.97:.51):.09}"/>
     </g>`;
   }
   wires.innerHTML=html;
   if(selectedEdge&&!edgeMap.has(selectedEdge))clearEdge();
   if(focus)edgeFocus(focus);
   $('#as-key-note').textContent=many?'关系较多，只画当前成员连接':roster?'点击成员查看详情':'点线查证据 · 拖动节点';
 }
 function gauge(){
   if(members.length!==6)return '';
   const p=snapshot.progress;
   return `<div class="as-hub" aria-label="已完成 ${p.completed} / ${p.total} 项任务">
     <svg aria-hidden="true" viewBox="0 0 120 120"><circle cx="60" cy="60" r="56" fill="none" stroke="#40536f" stroke-width="4" stroke-dasharray="1 4.86"/>
     <circle cx="60" cy="60" r="49" fill="#0a1421" stroke="#20364c" stroke-width="4"/>
     <circle cx="60" cy="60" r="49" fill="none" stroke="#5fe9da" stroke-width="4" transform="rotate(-90 60 60)" stroke-linecap="round" pathLength="100" stroke-dasharray="${p.percent} 100"/></svg>
     <strong>${p.total?fmt(p.percent)+'%':'—'}</strong><small>任务完成</small>
    </div>`;
 }
 // Terminal reports do not have a current_task; keep the reported title (also for failure/cancellation).
 let terminalJobs=new Map();
 const nameOf=a=>a.display_task||a.current_task||terminalJobs.get(a.id)?.title||a.completed.at(-1)||'尚未上报任务';
 const tokenText=t=>amount(t)+(t.unknown?' · 未知 '+fmt(t.unknown)+' 请求':'');
 const reportText=x=>report(x)+' · '+time(x.report_at);
 function node(a,i){
   const text=nameOf(a),token=tokenText(a.tokens);
   const title=a.name+' · '+a.role+' · '+text+'\n'+reportText(a)+'\n'+reason(a);
   const last=display(a)==='unknown'?'曾报'+ctx.label(a.status)+' ':'上报 ';
   return `<button class="as-node" data-agent-id="${esc(a.id)}" aria-label="${esc(title)}" aria-pressed="${a.id===picked}" title="${esc(title)}">
    <span class="as-node-top"><span class="as-identity c${i%6}">${icon(roleIcon(a),19)}</span>
      <span class="as-name"><b>${esc(a.name)}</b><small>${esc(a.role||'角色未报')}</small></span>${status(display(a))}</span>
    <span class="as-task">${esc(text)}</span>
    <span class="as-node-foot"><span title="已知 Token：${esc(token)}">${icon('cpu',13)}${esc(token)}</span><span class="as-stamp">${a.report_at?last+time(a.report_at,'clock'):'无上报'}</span></span></button>`;
 }
 function memberBoard(){
   $('#as-roster').innerHTML=members.filter(a=>focusSet.has(a.id)).map(a=>`
    <button class="as-row-agent" data-agent-id="${esc(a.id)}" aria-pressed="${a.id===picked}">
      <div class="as-between"><strong>${esc(a.name)}</strong>${status(display(a))}</div>
      <small>${esc(a.role||'未报角色')} · 登记模型：${esc(a.model||'未上报')}</small>
      <p>${esc(nameOf(a))}</p>
      <small class="as-observation ${display(a)}">${esc(reportText(a))}</small>
      <div class="as-between"><span>完成 ${a.completed.length} · 复核 ${a.reviewed}/${a.artifacts.length}</span><span>Token ${esc(tokenText(a.tokens))}</span></div>
    </button>`).join('')||'<p class="as-blank">没有匹配成员。</p>';
 }
 function filter(){
   const q=$('#as-query').value.trim().toLowerCase(),f=$('#as-filter').value;
   focusSet=new Set(members.filter(a=>(!f||display(a)===f)&&[a.name,a.id,a.role,nameOf(a),...a.completed].some(t=>String(t??'').toLowerCase().includes(q))).map(a=>a.id));
   for(const n of nodes.querySelectorAll('[data-agent-id]')){
     const dim=!focusSet.has(n.dataset.agentId);n.classList.toggle('dim',dim);n.disabled=dim;
   }
   const msg=$('#as-graph-msg');
   msg.hidden=!!focusSet.size;
   if(!focusSet.size)msg.textContent=members.length?'没有匹配成员，试试清空筛选。':'此时刻尚无成员记录。';
   if(!focusSet.has(picked))picked=[...focusSet][0]||'';
   if(roster)memberBoard();
   selectMember(picked);
 }
 function positionNode(el){
   const p=positions.get(el.dataset.agentId);
   if(p)el.style.transform=`translate(${p[0]}px,${p[1]}px)`;
 }
 function selectMember(id){
   picked=id;
   for(const el of root.querySelectorAll('[data-agent-id]'))el.setAttribute('aria-pressed',String(el.dataset.agentId===id));
   draw();detail();
 }
 function detail(){
   const a=memberMap.get(picked);
   if(!a){side.innerHTML=empty('等待成员记录','请选择成员、调整筛选或沿时间轴前进。','team');lastKey='';return;}
   const key=project+':'+a.id;
   const pos=lastKey===key?side.scrollTop:0;lastKey=key;
   const tasks=snapshot.tasks.filter(t=>t.agent===a.id),completed=tasks.filter(t=>t.status==='completed');
   const files=snapshot.artifacts.filter(x=>x.agent===a.id),reviews=snapshot.reviews.filter(r=>r.author===a.id||r.agent===a.id),t=a.tokens;
   // The progress note belongs to the exact status event, not an arbitrary latest message.
   const taskId=a.display_task_id||a.current_task_id||terminalJobs.get(a.id)?.id;
   const prior=[...getData().events].reverse();
   const row=snapshot.tasks.find(t=>t.id===taskId);
   const event=row?.report_id&&prior.find(e=>e.id===row.report_id&&Date.parse(e.ts)<=Date.parse(snapshot.at));
   const activity=prior.find(e=>e.agent===a.id&&e.kind==='activity'&&e.task===taskId&&Date.parse(e.ts)<=Date.parse(snapshot.at));
   const parent=memberMap.get(a.parent);
   const taskNames=new Map(snapshot.tasks.map(t=>[t.id,t.title]));
   const depends=Array.from(new Set(tasks.filter(t=>t.status!=='completed').flatMap(t=>t.depends||[]))).map(id=>taskNames.get(id)||id);
   side.innerHTML=`<div class="as-inspector">
     <div class="as-between"><h2>成员详情</h2>${status(display(a))}</div>
     <div class="as-person"><span class="as-identity c${members.findIndex(m=>m.id===a.id)%6}">${icon(roleIcon(a),22)}</span><div><h3>${esc(a.name)}</h3><small>${esc(a.role||'角色未上报')}${a.parent?' · 上级 '+esc(parent?.name||a.parent):''}</small></div></div>
     <div class="as-now"><small class="as-observation ${display(a)}">${esc(report(a))}</small><p>${esc(nameOf(a))}</p>
     <small>${a.report_at?time(a.report_at,'full')+' · '+({sdk:'SDK',manual:'手工',sample:'模拟',import:'导入'}[a.report_source]||'来源未报'):''}</small>
     ${reason(a)?`<small class="as-note">${esc(reason(a))}</small>`:''}
     ${depends.length?`<small>任务依赖：${esc(depends.join('、'))}</small>`:''}</div>
     <dl>
       <dt>最近活动</dt><dd>${time(a.last_active)}</dd>
       <dt>状态跨度</dt><dd>${display(a)==='unknown'?'不推算':a.elapsed_ms?dur(a.elapsed_ms):'无区间'}<small> · 非实际工时</small></dd>
       <dt>登记模型</dt><dd>${esc(a.model||'未上报')}</dd><dt>已知 Token</dt><dd>${esc(tokenText(t))}</dd>
     </dl>
     ${event?.text?`<p class="as-log"><small>本次进度说明</small><br>${esc(event.text)}</p>`:''}
     ${activity?.text&&activity.text!==event?.text?`<p class="as-log"><small>最近活动 · ${time(activity.ts)}</small><br>${esc(activity.text)}</p>`:''}
     <div class="as-sec"><div class="as-between"><h3>任务记录 <span>${a.completed.length} 项完成</span></h3><button class="as-link" data-jump="timeline">时间线 ${icon('right',14)}</button></div>
     ${tasks.map(x=>`<div class="as-task-line" title="${esc(reportText(x))}">${status(display(x))}<span>${esc(x.title)}${display(x)==='unknown'?`<small class="as-note">末报 ${ctx.label(x.status)} · ${time(x.report_at)}</small>`:''}</span></div>`).join('')||'<small>无任务事件</small>'}</div>
     <div class="as-sec"><div class="as-between"><h3>产物 <span>${a.reviewed}/${files.length} 独立通过</span></h3><button class="as-link" data-jump="reviews">审查 ${icon('right',14)}</button></div>
     ${files.map(f=>`<div class="as-file"><span>${icon(f.approved?'review':'folder',15)}${esc(f.path)}</span><small>版本 ${esc(f.version)} · ${f.approved?'当前独立通过':'待核对'}</small></div>`).join('')||'<small>尚无产物上报</small>'}</div>
     <div class="as-sec"><h3>审查往来 <span>${reviews.length} 条</span></h3>
     ${reviews.slice().reverse().map(r=>`<div class="as-file">${reviewResult(r.result)} ${r.agent===a.id?'检查 '+esc(memberMap.get(r.author)?.name||r.author):'由 '+esc(memberMap.get(r.agent)?.name||r.agent)+' 检查'}<small>${esc(r.text||r.reason)}</small></div>`).join('')||'<small>暂无审查事件</small>'}</div>
    </div>`;
   side.scrollTop=pos;
 }
 function render(data,agentId){
   snapshot=data.snapshot;
   const nextProject=data.project||'',changed=project!==nextProject;
   if(changed||agentId)clearEdge();
   if(changed){wires.replaceChildren();project=nextProject;cacheKey='as-layout-v1-'+hash(project);picked='';$('#as-query').value='';$('#as-layer').value='all';lastKey='';roster=window.innerWidth<620;}
   members=snapshot.agents;memberMap=new Map(members.map(a=>[a.id,a]));
   terminalJobs=new Map();
   for(const t of snapshot.tasks){
     const a=memberMap.get(t.agent);
     if(a&&!a.current_task&&a.status===t.status&&a.report_at===t.report_at&&!terminalJobs.has(a.id))terminalJobs.set(a.id,t);
   }
   if(changed||members.length!==layoutCount||members.some(a=>!positions.has(a.id))){place();fitPending=true;}
   links=buildLinks();
   const prev=$('#as-filter').value;
   $('#as-filter').innerHTML='<option value="">全部状态</option>'+Array.from(new Set(members.map(display))).map(s=>`<option value="${esc(s)}" ${!changed&&prev===s?'selected':''}>${esc(ctx.label(s))}</option>`).join('');
   if(agentId&&memberMap.has(agentId)){picked=agentId;$('#as-query').value='';$('#as-filter').value='';}
   if(!memberMap.has(picked))picked=members.find(a=>display(a)==='running')?.id||members.find(a=>!a.parent)?.id||members[0]?.id||'';
   const focus=nodes.contains(document.activeElement)?document.activeElement.dataset.agentId:null;
   nodes.innerHTML=gauge()+members.map(node).join('');
   for(const el of nodes.querySelectorAll('[data-agent-id]')){
     positionNode(el);if(el.dataset.agentId===focus)el.focus({preventScroll:true});
   }
   mode(roster);if(fitPending)fit();
 }
 function mode(list){
   roster=list;canvas.hidden=list;$('#as-roster').hidden=!list;
   $('#list-view').setAttribute('aria-pressed',String(list));$('#graph-view').setAttribute('aria-pressed',String(!list));
   $('#as-layer').hidden=list;root.querySelector('.as-key').hidden=list;
   filter();if(!list&&fitPending)fit();
 }
 function move(node,dx,dy){
   const p=positions.get(node.dataset.agentId);if(!p)return;
   p[0]+=dx;p[1]+=dy;positionNode(node);draw();
 }
 // A wide, continuous hit stroke makes dotted/dashed lines equally selectable.
 // Where strokes overlap, use the nearest curve rather than SVG paint order.
 const samples=new WeakMap();
 function lineAt(e){
   const target=e.target.closest('.as-edge[role="button"]');
   if(!target)return null;
   const hits=document.elementsFromPoint(e.clientX,e.clientY).filter(p=>p.classList.contains('as-edge-hit'));
   if(hits.length<2)return target;
   const point=new DOMPoint(e.clientX,e.clientY).matrixTransform(wires.getScreenCTM().inverse());
   let best=Infinity,chosen=target;
   for(const p of hits){
     if(!samples.has(p)){
       const length=p.getTotalLength(),count=Math.min(500,Math.max(1,Math.ceil(length/6)));
       samples.set(p,Array.from({length:count+1},(_,i)=>p.getPointAtLength(i*length/count)));
     }
     const pts=samples.get(p);
     for(let i=1;i<pts.length;i++){
       const a=pts[i-1],b=pts[i],dx=b.x-a.x,dy=b.y-a.y,x=point.x-a.x,y=point.y-a.y;
       const t=Math.max(0,Math.min(1,(dx*x+dy*y)/(dx*dx+dy*dy||1)));
       const dist=(x-t*dx)**2+(y-t*dy)**2;
       if(dist<best){best=dist;chosen=p.parentNode;}
     }
   }
   return chosen;
 }
 let hovered=null;
 function hover(el){
   if(el===hovered)return;
   hovered?.classList.remove('as-edge-hover');hovered=el;el?.classList.add('as-edge-hover');
 }
 wires.onpointermove=e=>{if(!drag)hover(lineAt(e));};
 wires.onpointerleave=()=>hover(null);
 wires.onkeydown=e=>{
   const edge=e.target.closest('.as-edge[role="button"]');if(!edge)return;
   if(e.key==='Escape'&&selectedEdge){e.preventDefault();clearEdge();return;}
   if(e.key!=='Enter'&&e.key!==' ')return;
   e.preventDefault();
   if(!e.repeat)chooseEdge(edge.dataset.edgeKey);
 };
 wires.onclick=e=>{
   const edge=e.target.closest('.as-edge[role="button"]');
   // Assistive technology can dispatch a click without a pointer gesture.
   if(edge&&e.detail===0)chooseEdge(edge.dataset.edgeKey);
 };
 canvas.onpointerdown=e=>{
   if(e.button!==0||!e.isPrimary||e.target.closest('#as-viewport'))return;
   const node=e.target.closest('[data-agent-id]');if(node?.disabled)return;
   const edge=lineAt(e);
   drag={node,edge,x:e.clientX,y:e.clientY,id:e.pointerId,moved:false,started:e.timeStamp,data:getData()};
   ignoreClick=false;
   if(node){clearEdge();node.focus({preventScroll:true});selectMember(node.dataset.agentId);}
   canvas.setPointerCapture(e.pointerId);
 };
 canvas.onpointermove=e=>{
   if(drag?.id!==e.pointerId)return;
   const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
   if(!drag.moved&&Math.hypot(dx,dy)<3)return;
   drag.x=e.clientX;drag.y=e.clientY;drag.moved=true;canvas.classList.add('moving');
   if(drag.node)move(drag.node,dx/scale,dy/scale);
   else{tx+=dx;ty+=dy;transform();}
 };
 function end(e){
   if(drag?.id!==e.pointerId)return;
   if(drag.moved&&drag.node)savePositions();
   if(!drag.moved&&drag.node&&innerWidth<850)side.scrollIntoView({block:'start'});
   // Some browsers retarget a captured click to the SVG root or a neighbouring
   // line. Resolve a short tap at both ends, never a drag/cancel/long press.
   const {edge,x,y,moved,started,data}=drag;
   ignoreClick=moved;drag=null;canvas.classList.remove('moving');
   if(!edge||moved||e.type!=='pointerup'||getData()!==data||e.timeStamp-started>600||
      Math.hypot(e.clientX-x,e.clientY-y)>=3)return;
   const target=document.elementFromPoint(e.clientX,e.clientY);
   if(target&&lineAt({target,clientX:e.clientX,clientY:e.clientY})===edge)chooseEdge(edge.dataset.edgeKey);
 }
 canvas.onpointerup=end;canvas.onpointercancel=end;canvas.onlostpointercapture=end;
 canvas.addEventListener('wheel',e=>{
   if(!e.ctrlKey&&!e.metaKey)return;e.preventDefault();const rect=canvas.getBoundingClientRect();zoom(e.deltaY<0?1.12:1/1.12,e.clientX-rect.left,e.clientY-rect.top);
 },{passive:false});
 nodes.onkeydown=e=>{
   const n=e.target.closest('[data-agent-id]');if(!n)return;
   const d={ArrowUp:[0,-1],ArrowDown:[0,1],ArrowLeft:[-1,0],ArrowRight:[1,0]}[e.key];
   if(!d)return;e.preventDefault();move(n,...d.map(x=>x*(e.shiftKey?20:6)));savePositions();
 };
 root.onclick=e=>{
   const el=e.target.closest('[data-agent-id]'),jump=e.target.closest('[data-jump]');
   if(el&&(!ignoreClick||e.detail===0||roster)){clearEdge();selectMember(el.dataset.agentId);if(innerWidth<850)side.scrollIntoView({block:'start'});}
   ignoreClick=false;
   if(jump)show(jump.dataset.jump,picked);
 };
 $('#as-filter').onchange=filter;$('#as-query').oninput=filter;$('#as-layer').onchange=draw;
 $('#list-view').onclick=()=>mode(true);$('#graph-view').onclick=()=>mode(false);
 $('#fit').onclick=fit;$('#zoom-in').onclick=()=>zoom(1.2);$('#zoom-out').onclick=()=>zoom(1/1.2);
 $('#reset-layout').onclick=()=>{try{localStorage.removeItem(cacheKey);}catch{}place();for(const n of nodes.querySelectorAll('[data-agent-id]'))positionNode(n);draw();fit();notify('已还原此项目的节点布局。');};
 // Returning from the timeline is not a resize. Preserve a deliberate pan/zoom.
 new ResizeObserver(()=>{
   if(root.hidden||canvas.hidden||drag)return;
   const {width,height}=canvas.getBoundingClientRect();
   if(fitPending||width!==fittedWidth||height!==fittedHeight)fit();
 }).observe(canvas);
 return {render,dragging:()=>!!drag};
};
