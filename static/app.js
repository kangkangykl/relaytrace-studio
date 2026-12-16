// 主控台仅展示已接入事件。历史快照与实时轮询互斥，切换项目使旧请求失效。
'use strict';
(()=>{
 const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
 const esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const fmt=n=>Number.isFinite(n)?n.toLocaleString('en-US',{maximumFractionDigits:3}):'—';
 const icon=window.asIcon, links=window.ASLinks,timeline=window.ASTimeline;
 const label=x=>({idle:'无活动',running:'执行中',waiting:'等待',pending:'待启动',blocked:'阻塞',failed:'失败',completed:'完成',cancelled:'已取消'})[x]||'未知';
 const status=x=>`<span class="as-status ${esc(x)}">${label(x)}</span>`;
 const reviewResult=x=>`<span class="${x==='pass'?'as-valid':x==='fail'?'as-fail':'as-orange'}">${x==='pass'?'通过':x==='fail'?'失败':'待核对'}</span>`;
 const time=(ts,mode='short')=>{
   const ms=Date.parse(ts);if(!Number.isFinite(ms))return '无记录';
   const t=new Date(ms+8*3600000).toISOString();
   return t.slice(mode==='clock'?11:mode==='full'?0:5,19).replace('T',' ');
 };
 const dur=n=>!Number.isFinite(n)?'未报':n<1000?n+' ms':n<60000?+(n/1000).toFixed(1)+' s':n<3600000?Math.floor(n/60000)+'m '+Math.floor(n/1000%60)+'s':Math.floor(n/3600000)+'h '+Math.floor(n/60000%60)+'m';
 const roleIcon=a=>{
   const r=(a.role+' '+a.name).toLowerCase();
   if(/审查|复核|质控|测试|qa|验收/.test(r))return 'review';
   if(/负责人|总监|主控|统筹|组长|lead|主 ?agent/.test(r))return 'compass';
   if(/界面|前端|ui|交互/.test(r))return 'screen';
   if(/赛道|地形|地图|场景/.test(r))return 'layers';
   if(/车辆|赛车|建模/.test(r))return 'cube';
   if(/算法|对手|智能|ai/.test(r))return 'cpu';
   if(/物理|动力|引擎/.test(r))return 'pulse';
   return 'code';
 };
 const empty=(title,info,ico='info',extra='')=>`<div class="as-empty">${icon(ico,30)}<h2>${esc(title)}</h2><p>${esc(info)}</p>${extra}</div>`;
 let data=null,page='topology',timer,toast,serial=0,pending=false,switching=false,working=false,age='',fingerprint='';
 const sourceDialog=$('#source-dialog');
 // Resolve the launch hint once; polling always follows this tab's selected project.
 const hints=new URLSearchParams(location.search).getAll('project');
 const initialProject=hints.length===1&&/^[A-Za-z0-9._-]{1,96}$/.test(hints[0])&&
   !['.','..','__proto__','constructor','prototype'].includes(hints[0])?hints[0]:'';
 function rememberProject(id){
   // Do not expose ordinary local project names in the address bar without a deep link.
   if(!hints.length)return;
   const url=new URL(location.href);
   if(id)url.searchParams.set('project',id);else url.searchParams.delete('project');
   if(url.href!==location.href)history.replaceState(history.state,'',url);
 }
 function notify(text,type=''){
   clearTimeout(toast);const t=$('#as-toast');t.textContent=text;t.hidden=false;t.className=type;toast=setTimeout(()=>{t.hidden=true;},type==='error'?6500:3400);
 }
 async function api(url,body){
   if(!url.startsWith('/api/'))throw Error('仅支持本机 AgentScope 接口。');
   const raw=body instanceof Blob||body instanceof ArrayBuffer||ArrayBuffer.isView(body);
   const opt=body===undefined?{}:{method:'POST',headers:{'X-Lab':'AgentScope','Content-Type':raw?'application/octet-stream':'application/json'},body:raw?body:JSON.stringify(body)};
   const ctrl=new AbortController(),timeout=setTimeout(()=>ctrl.abort(),raw?120000:url.startsWith('/api/state')?8500:45000);
   try{
     const r=await fetch(url,{...opt,cache:'no-store',signal:ctrl.signal});
     const result=await r.json().catch(()=>({error:'本机服务响应异常，请检查启动窗口。'}));
     if(!r.ok||result.error)throw Object.assign(Error(result.error||'操作未完成，请重试。'),{status:r.status});
     return result;
   }catch(e){
     if(e instanceof TypeError||e.name==='AbortError')throw Error('连接本机服务失败，请检查启动窗口。');
     throw e;
   }finally{clearTimeout(timeout);}
 }
 const getData=()=>data;
 // A present, measured zero is distinct from an absent report.
 const amount=t=>t.requests+t.snapshots>t.unknown+t.unknown_snapshots+t.rollbacks?fmt(t.known):t.requests||t.snapshots?'未知':'未上报';
 let disconnected=false;
 const offline=()=>disconnected;
 const archive=()=>{
   const sources=data?.projects.find(p=>p.project===data.project)?.sources;
   return !data?.at&&!!sources?.length&&sources.every(s=>s==='sample'||s==='import');
 };
 // Do not project a stale or unverified running event onto the current clock.
 function display(x){
   if(x.status==='running'&&((offline()&&!data.at)||!x.display_status))return 'unknown';
   return x.display_status||x.status;
 }
 function report(x){
   if(!x.report_at&&x.status==='idle')return '尚无任务上报';
   const prefix=x.freshness==='history'?'历史记录：':'最后上报：';
   const scope=data.at?'当时':'当前';
   return prefix+label(x.status)+(display(x)==='unknown'?'｜'+scope+'状态未知':'');
 }
 function reason(x){
   if(data.at&&display(x)==='unknown')return '截至回放时刻，已超过上报时限。';
   if(x.freshness==='history')return '导入或模拟的历史记录，不代表实时状态。';
   if(offline())return '仅显示断开前的快照。';
   if(display(x)!=='unknown')return '';
   if(x.freshness!=='stale')return '没有可核验的实时上报。';
   return '超过 '+fmt(data.snapshot.freshness.window_ms/60000)+' 分钟未上报，不代表已停止。';
 }
 function clocks(){
   const {at,now,snapshot:s}=data;
   if(!s)return;
   const f=s.freshness;
   const when=$('#as-time'),refresh=$('#as-refresh');
   when.textContent=(at?'回放位置 '+time(at):'最后上报 '+time(f?.last_report_at))+' · 北京时间';
   when.title='最近一次任务状态上报：'+time(f?.last_report_at,'full')+'。上报时间不是工作时长。';
   refresh.textContent=offline()?'本机连接中断 · 仅显示上次快照':at?'历史快照 · 按回放时刻判断，不追踪当前进度':
     (archive()?'历史记录 · 不代表在线':'本机实收 '+(f?.last_sync_at?time(f.last_sync_at):'无记录'))+
     ' · 看板刷新 '+time(now,'clock');
   refresh.title=at?'历史回放不接收实时进度。':'本机最近实收：'+time(f?.last_sync_at,'full')+'；看板最近成功刷新：'+time(now,'full')+'。刷新不代表成员有新进度。';
 }
 // A hidden canvas must not acquire an internal scroll offset when the
 // evidence drawer returns keyboard focus. Scroll the document, not the SVG.
 function revealGraphFocus(){
   const target=document.activeElement;
   if(!target?.closest('#panel-topology')||!target.getClientRects().length)return;
   const box=target.getBoundingClientRect();
   const bottom=Math.min(innerHeight,$('#as-transport').getBoundingClientRect().top);
   if(box.top<0||box.bottom>bottom)window.scrollBy(0,(box.top+box.bottom-bottom)/2);
 }
 const ctx={revealGraphFocus,amount,display,report,reason,offline,archive,esc,icon,fmt,time,dur,status,label,roleIcon,empty,show,notify,api,refresh,seek,getData,reviewResult};
 const graph=window.ASTopology(ctx),metrics=window.ASMetrics(ctx);
 function renderHeader(){
   const {project,projects,at,sdk,snapshot:s}=data;
   const current=projects.find(p=>p.project===project);
   const select=$('#project');
   const markup=projects.map(p=>`<option value="${esc(p.project)}">${esc(p.project==='racing-lab'?'暮湾环线 · 赛车模拟':p.project)}</option>`).join('')||'<option value="">尚未接入项目</option>';
   if(markup!==age){select.innerHTML=markup;age=markup;}
   select.value=project||'';select.disabled=!projects.length;
   const live=$('#as-live');
   live.className=offline()?'offline':at||archive()?'history':'';
   live.textContent=offline()?'连接中断':at?'历史快照':archive()?'导入或模拟记录':
     sdk?.running&&sdk.project===project?'本地示例运行中':project?'跟随最新':'本机连接';
   live.title='刷新只表示本机服务可访问。超过 5 分钟未续报的执行中任务，状态标记为未知。';
   document.body.classList.toggle('as-still',!!at||archive()||offline());
   if(sdk?.error&&sdk.project===project&&!at)notify('本机示例未完成：'+sdk.error,'error');
   $('#import').disabled=$('#sources').disabled=$('#add-agent').disabled=!!at;
   $('#export').disabled=!project;
   $('#demo').disabled=!!sdk?.running;
   $('#as-loading').hidden=!!s;$('#as-telemetry').hidden=$('#as-nav').hidden=!s;
   $('#as-transport').hidden=!s;
   if(!s){
     $('#as-loading').innerHTML=empty('等待第一条协作记录','先回放六人赛车开发团队，或运行本机示例。只显示主动接入的事件，不读取 ChatGPT 内部状态。','graph',
       `<div class="as-group"><button class="btn primary" id="empty-sample">${icon('play',16)}体验赛车模拟</button><button class="btn" id="empty-demo">${icon('code',16)}运行本地示例</button></div>`);
     $('#empty-sample').onclick=()=>sourceAction('sample');$('#empty-demo').onclick=()=>sourceAction('demo');
     return;
   }
   const p=s.progress,t=s.tokens;
   const running=s.agents.filter(a=>display(a)==='running').length;
   const unknown=s.agents.filter(a=>display(a)==='unknown').length;
   const counts=offline()?'仅保留上次快照':archive()?'仅历史记录':
     (at?'快照 ':'')+([running?running+' 执行中':'',unknown?unknown+' 未知':''].filter(Boolean).join(' · ')||'无执行中上报');
   const tel=(ico,title,value,text,id)=>`<div class="as-tel" id="tel-${id}"><div class="as-tel-glyph">${icon(ico,20)}</div><div><small>${title}</small><b>${value}</b><span>${text}</span></div></div>`;
   $('#as-telemetry').innerHTML=tel('team','协作成员',fmt(s.agents.length),counts,'agents')+
     tel('check','任务完成',p.completed+' / '+p.total,p.total?fmt(p.percent)+'%':'无任务','done')+
     tel('review','已完成且独立通过',p.verified+' / '+p.total,p.total?fmt(p.verified_percent)+'%':'无任务','verified')+
     tel('cpu','本项目已知 Token',amount(t),t.unknown?'未知 '+fmt(t.unknown)+' 请求':t.requests||t.snapshots?'':'不估算额度','tokens')+
     tel('layers','产物',fmt(s.artifacts.length),fmt(s.reviews.length)+' 条审查','files');
   const origins=(current?.sources||[]).map(x=>({sample:'模拟日志',import:'外部导入',manual:'手工记录',sdk:'本机 SDK'})[x]||'来源未知');
   $('#as-source').textContent=(project?.startsWith('kz-')?'显式登记 · ':'')+(origins.join(' / ')||'来源待核');
   $('#as-source').title=project?.startsWith('kz-')?'只显示主动登记的里程碑；不是后台全量任务流，团队状态以最后上报为准。':'';
   $('#as-source').className=current?.sources?.includes('sample')?'sample':'';
   clocks();
 }
 // A timestamp is an inclusive snapshot, not a unique row. Keep the event ID
 // separate so that several handoffs in one millisecond remain distinguishable.
 async function seekEvidence(at,id){
   if(!data?.snapshot||switching)return;
   const stamp=Date.parse(at);
   const entry=data.events.find(e=>e.project===data.project&&e.id===id&&Date.parse(e.ts)===stamp);
   if(!entry||stamp>Date.parse(data.at||data.now)){
     notify('当前快照没有这条记录。','error');return;
   }
   timeline.pauseForEvidence();
   const project=data.project,n=serial+1;
   try{
     await seek(entry.ts);
     if(n!==serial||project!==data?.project||Date.parse(data?.at)!==stamp)return;
     show('timeline');
     if(!timeline.locate(id))notify('已定位快照，未找到对应事件。','error');
   }catch(e){if(n===serial)notify(e.message,'error');}
 }
 function selectAgent(id){
   if(!data?.snapshot?.agents.some(a=>a.id===id))return;
   document.dispatchEvent(new CustomEvent('as:edge-clear'));
   render(id);
   const detail=$('#as-detail');
   detail.focus({preventScroll:true});
   if(innerWidth<=930)detail.scrollIntoView({block:'start'});
 }
 function renderRail(){
   window.ASEdgeInspector?.render(data);
   window.RelayWaiting?.render({snapshot:data,root:$('#waiting-panel'),seek:seekEvidence,select:selectAgent,
     display,offline,archive,label,report,time,reason});
 }
 function render(agentId){
   renderHeader();
   for(const el of $$('main>section'))el.hidden=!data.snapshot||el.id!=='panel-'+page;
   for(const b of $$('[data-nav]')){
     if(b.dataset.nav===page)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');
   }
   if(data.snapshot){
     if(page==='topology'&&!graph.dragging())graph.render(data,agentId);
     if(page==='usage')metrics.usage(data);
     if(page==='reviews')metrics.reviews(data,agentId);
   }
   renderRail();
   timeline.render(data);
 }
 function show(name,id){
   if(!data||!['topology','timeline','usage','reviews'].includes(name))return;
   if(page==='timeline'&&page!==name)timeline.leave?.();
   page=name;render(id);window.scrollTo(0,0);
 }
 function error(e){
   const first=!disconnected;
   disconnected=true;
   $('#as-live').className='offline';$('#as-live').textContent='连接中断';
   if(first&&data){fingerprint='';render();}
   const el=$('#as-error');
   if(!el.hidden&&!first)return;
   const f=data?.snapshot?.freshness;
   const note=!data?'':data.at?'已保留历史快照 · 回放位置 '+time(data.at,'full'):
     '保留上次快照，当前状态未知。看板最后成功刷新：'+time(data.now,'full')+
     (f?.last_sync_at?' · 最后成功同步至本机：'+time(f.last_sync_at,'full'):' · 本机无同步回执');
   el.hidden=false;el.innerHTML=esc(e.message)+' '+esc(note)+'<button class="as-link">重新连接</button>';
   el.querySelector('button').onclick=()=>request(data?data.project:initialProject,data?.at,'retry').catch(error);
   if(!data)$('#as-loading').hidden=true;
 }
 function queue(){
   clearTimeout(timer);
   if(data?.at)return;
   timer=setTimeout(async()=>{
     if(!pending&&!switching&&!document.hidden&&!data?.at&&!working&&!graph.dragging()&&!document.querySelector('dialog[open]')){
       try{await request(data?data.project:initialProject,null,'poll');}catch(e){error(e);}
     }else queue();
   },data?.sdk?.running?800:(!data?.project||data.project.startsWith('kz-')&&data.events.length<=600)?1200:4000);
 }
 async function request(project,at,mode){
   const n=++serial;pending=true;clearTimeout(timer);
   const params=new URLSearchParams();if(project)params.set('project',project);if(at)params.set('at',at);
   try{
     let state;
     try{state=await api('/api/state'+(params.size?'?'+params:''));}
     catch(e){
       if(n!==serial)return data;
       if(e.status!==404||!project)throw e;
       state=await api('/api/state');at=null;mode='refresh';
       if(n===serial)notify('未找到指定项目，已切回本机可用数据。');
     }
     if(n!==serial)return data;
     const prior=data?.project;
     const added=mode==='poll'&&prior&&state.projects.some(p=>p.project.startsWith('kz-')&&!data.projects.some(q=>q.project===p.project));
     if(mode==='seek'&&prior&&state.project!==prior)throw Error('项目已变化，请重新打开该项目。');
     // The server can retire a running badge even when no row has changed.
     const changed=JSON.stringify([state.project,state.projects,state.sdk,at,state.snapshot?.end,state.snapshot?.event_count,
       state.snapshot?.tasks.map(t=>[t.display_status,t.freshness])]);
     state.at=at||null;data=state;
     const recovery=disconnected;
     disconnected=false;$('#as-error').hidden=true;$('#as-error').replaceChildren();
     if(mode!=='poll'||changed!==fingerprint||recovery||graph.dragging()){
       if(state.project!==prior||!state.snapshot){
         page='topology';
         rememberProject(state.project);
         if(prior)document.dispatchEvent(new CustomEvent('as:edge-clear'));
       }
       render();
       fingerprint=graph.dragging()?'':changed;
     }else clocks();
     const hint=added?'有新协作项目。在顶部项目列表中选择 kz- 开头的项目即可跟随。':'';
     if(recovery||added)notify((recovery?'已恢复本机连接。':'')+hint);
     return data;
   }finally{if(n===serial){pending=false;queue();}}
 }
 async function refresh(project){
   switching=true;
   try{return await request(typeof project==='string'?project:data?.project,null,'refresh');}
   finally{switching=false;}
 }
 async function seek(at){
   if(switching||!data?.project)return data;
   try{return await request(data.project,at,'seek');}
   catch(e){if(!e.status||e.status>=500)error(e);throw e;}
 }
 async function sourceAction(action){
   if(working||data?.at)return;
   if(action==='reset-sample'&&!confirm('仅清除内置赛车模拟项目及其日志，保留其他项目。需要时可重新载入。继续吗？'))return;
   working=true;$('#as-source-msg').hidden=true;
   try{
     const result=await api('/api/'+action,{});
     const requested=action==='reset-sample'?'':result.project;
     await refresh(requested);sourceDialog.close();
     notify(action==='demo'?'已启动本机示例，请观察事件增量。':action==='sample'?'当前为虚构赛车团队，可从头回放。':'已移除内置模拟日志。');
   }catch(e){
     if(sourceDialog.open){$('#as-source-msg').textContent=e.message;$('#as-source-msg').hidden=false;}else notify(e.message,'error');
   }finally{working=false;}
 }
 function launch(which){
   if(!data||!links?.[which]){notify('日志接入模块未就绪，请检查本地目录。','error');return;}
   sourceDialog.close();links[which]();
 }
 function attach(){
   for(const [id,key] of Object.entries({guide:'help',folder:'folder','find-icon':'search','zoom-in':'zoomIn','zoom-out':'zoomOut',fit:'fit','reset-layout':'reset'}))$('#'+id).innerHTML=icon(key,id==='guide'?19:16);
   for(const [id,key] of Object.entries({import:'upload',export:'download',sources:'plus','add-agent':'plus','list-view':'list','graph-view':'graph'}))$('#'+id).insertAdjacentHTML('afterbegin',icon(key,15));
   for(const b of $$('[data-nav]')){
     b.insertAdjacentHTML('afterbegin',icon(({topology:'graph',timeline:'timeline',usage:'stats',reviews:'review'})[b.dataset.nav],17));
     b.onclick=()=>show(b.dataset.nav);
   }
   $('#project').onchange=async e=>{
     const val=e.target.value;e.target.disabled=true;
     try{await refresh(val);}catch(err){error(err);e.target.value=data?.project||'';}
     finally{e.target.disabled=false;}
   };
   $('#guide').onclick=()=>timeline.guide();
   $('#sources').onclick=()=>{$('#as-source-msg').hidden=true;sourceDialog.showModal();};
   $('#source-dialog [data-close]').innerHTML=icon('close');
   $('#source-dialog [data-close]').onclick=()=>sourceDialog.close();
   for(const name of ['sample','demo','reset-sample'])$('#'+name).onclick=()=>sourceAction(name);
   $('#start-import').onclick=$('#import').onclick=()=>launch('importFile');
   $('#start-manual').onclick=$('#add-agent').onclick=()=>launch('addAgent');
   $('#export').onclick=()=>launch('exportFile');
   timeline.mount(ctx);links?.mount(ctx);
   document.addEventListener('as:edge-clear',e=>{if(e.detail?.restoreFocus)revealGraphFocus();});
   window.ASEdgeInspector?.init({root:$('#edgeInspector'),seek:seekEvidence});
   if(!window.ASEdgeInspector||!window.RelayWaiting)notify('侧栏模块未完整加载，请刷新或检查本地目录。','error');
 }
 // A suspended tab may have crossed the reporting window while hidden.
 document.addEventListener('visibilitychange',()=>{
   if(!document.hidden&&data&&!data.at&&!pending&&!switching&&!working&&!graph.dragging()&&!document.querySelector('dialog[open]')){
     request(data.project,null,'poll').catch(error);
   }
 });
 attach();
 if(hints.length&&!initialProject)notify('项目标识无效，已改用本机项目。');
 refresh(initialProject).catch(error);
})();
