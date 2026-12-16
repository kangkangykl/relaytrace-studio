/* AgentScope Studio · global transport and read-only historical inspector. */
(() => {
  'use strict';
  const DAY=86400000, CN=8*3600000;
  const speeds=[.5,1,2,4,8,16,32,60,120,300,600,1800,3600,86400];
  const $=key=>document.getElementById('ast-'+key);
  const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
  const stamp=t=>new Date(t+CN).toISOString().slice(0,23);
  const fmt=(t,day=false)=>stamp(t).slice(day?0:11,19).replace('T',' ');
  const milli=(t,day=false)=>stamp(t).slice(day?0:11).replace('T',' ');
  const sec=t=>Number.isFinite(t)?t<1000?t+' ms':t<60000?(t/1000).toFixed(1)+' s':t<3600000?Math.floor(t/60000)+' 分 '+Math.floor(t%60000/1000)+' 秒':(t/3600000).toFixed(1)+' 小时':'未知';
  const ms=x=>typeof x==='string'?Date.parse(x):NaN;
  let app, host, transport, guideDialog;
  let project=null, events=[], times=[], live=true, start=0, end=0, cursor=0, speed=1;
  let playing=false, base=0, since=0, timer=0, sliderTimer=0, preview=null;
  let fetching=false, pending=null, page=0, filter='', inspector=null;
  let visibleData=null, anchor=null;
  const icon=(name,size=17)=>app.icon(name,size);
  const button=(id,label,svg,extra='')=>'<button type="button" id="ast-'+id+'" title="'+esc(label)+'" aria-label="'+esc(label)+'" class="ast-btn '+extra+'">'+(svg?icon(svg):'')+(extra.includes('ast-icon')?'':esc(label))+'</button>';
  const symbol=(name)=>name?'<span class="ast-led '+esc(name)+'"></span>':'';
  const on=(id,cb)=>{if($(id))$(id).onclick=cb;};
  const between=ms=>Math.max(start,Math.min(end,Math.round(ms)));
  const pct=t=>Math.min(100,Math.max(0,100*(t-start)/Math.max(1,end-start)));
  const pid=data=>data.project?.id??data.project;
  function nearest(t,after=false) {
    let l=0,r=times.length;
    while(l<r) {
      const m=(l+r)>>1;
      if(times[m]<t || (after&&times[m]===t))l=m+1;
      else r=m;
    }
    return l;
  }
  function paintTransport() {
    if(!$('play'))return;
    const filled=times.length>0, movable=filled&&end>start;
    const pos=preview??cursor;
    const first=Math.max(0,nearest(pos)-1),next=nearest(pos,true);
    const isLive=live && !playing && preview===null;
    const hint=playing?'暂停':isLive||pos>=end?'从头播放':'继续播放';
    $('play').disabled=!movable;
    $('play').setAttribute('aria-label',hint);
    $('play').title=hint;
    if($('play').dataset.hint!==hint){
      $('play').innerHTML=icon(playing?'pause':'play',20);
      $('play').dataset.hint=hint;
    }
    $('play').setAttribute('aria-pressed',String(playing));
    $('prev').disabled=!movable||pos<=start;
    $('next').disabled=!movable||next>=times.length;
    $('prev').title=movable&&pos>start?'上一时刻 · '+milli(times[first],true):'已到起点';
    $('next').title=next<times.length?'下一时刻 · '+milli(times[next],true):'已到末尾';
    $('range').max=String(Math.max(1,end-start));
    $('range').disabled=!movable;
    $('range').value=String(movable?pos-start:0);
    $('range').style.setProperty('--ast-fill',(movable?pct(pos):filled?100:0)+'%');
    $('range').setAttribute('aria-valuetext',filled?milli(pos,true)+' 北京时间':'无记录');
    $('now').textContent=filled?milli(pos,true):'暂无记录';
    const following=app.offline()?'离线快照':app.archive()?'历史记录':'实时';
    $('mode').textContent=preview!==null?'定位中':isLive?following:playing?'回放中':'历史 · 只读';
    $('mode').classList.toggle('ast-live',isLive&&following==='实时');
    $('from').textContent=filled?fmt(start,end-start>=DAY):'--:--:--';
    $('to').textContent=filled?fmt(end,end-start>=DAY):'--:--:--';
    $('amount').textContent=filled?nearest(pos,true)+' / '+times.length+' 事件':'0 事件';
    $('speed').disabled=!movable;
    $('speed').value=String(speed);
    $('live').disabled=isLive&&!fetching&&!pending;
    transport.dataset.mode=isLive?'live':'history';
    if($('when')&&document.activeElement!==$('when')&&!$('when').dataset.dirty) $('when').value=filled?stamp(pos):'';
    if($('when'))$('when').disabled=$('jump').disabled=!filled;
  }
  function controls() {
    transport.innerHTML='<div class="ast-deck"><div class="ast-flow">'+
      button('prev','上一时刻','back','ast-icon')+button('play','从头播放','play','ast-icon')+
      button('next','下一时刻','next','ast-icon')+
      '<select aria-label="回放倍速" id="ast-speed">'+speeds.map(v=>'<option value="'+v+'">'+v+'×</option>').join('')+'</select></div>'+
      '<div class="ast-track"><input type="range" id="ast-range" min="0" max="1" step="1" aria-label="回放时间轴">'+
      '<div class="ast-labels"><span id="ast-from"></span><span id="ast-amount"></span><span id="ast-to"></span></div></div>'+
      '<div class="ast-clock"><div><span id="ast-mode"></span><span>北京时间</span></div><time id="ast-now"></time></div>'+
      button('live','回到实时','live')+'</div>';
    on('play',toggle);
    on('prev',()=>go(times[Math.max(0,nearest(preview??cursor)-1)]));
    on('next',()=>go(times[Math.min(times.length-1,nearest(preview??cursor,true))]));
    on('live',()=>go(null));
    $('speed').onchange=e=>{
      const old=speed;
      speed=Number(e.target.value);
      if(playing){const t=performance.now();base=between(base+(t-since)*old);since=t;}
    };
    $('range').oninput=e=>{
      stop();
      preview=between(start+Number(e.target.value));
      paintTransport();
      clearTimeout(sliderTimer);
      sliderTimer=setTimeout(()=>{if(preview!==null)go(preview);},110);
    };
    $('range').onchange=e=>go(start+Number(e.target.value));
    paintTransport();
  }
  // Single in-flight call, latest target wins. No API mutations are available in this component.
  function request(t) {
    if(t!==null&&!Number.isFinite(t))return;
    pending={project,time:t===null?null:new Date(between(t)).toISOString()};
    drain();
  }
  async function drain() {
    if(fetching||!pending)return;
    fetching=true;
    try {
      while(pending) {
        const next=pending;pending=null;
        if(next.project!==project)continue;
        await app.seek(next.time);
      }
    } catch(error) {
      stop();preview=null;pending=null;
      app.notify(error.message||'无法定位，请重新尝试。','error');
    } finally {fetching=false;paintTransport();}
  }
  function stop() {
    clearTimeout(timer);clearTimeout(sliderTimer);playing=false;
  }
  function newFrame() {
    if(!playing)return;
    const t=between(base+(performance.now()-since)*speed);
    if(t>=end)stop();
    request(t);
    if(playing)timer=setTimeout(newFrame,160);
  }
  function toggle() {
    if(playing) {stop();pending=null;if(fetching&&!live)request(cursor);paintTransport();return;}
    if(end<=start)return;
    base=preview??(live||cursor>=end?start:cursor);
    preview=null;
    since=performance.now();
    playing=true;page=0;inspector=null;anchor=null;
    if($('when'))delete $('when').dataset.dirty;
    paintTransport();newFrame();
  }
  function go(t,id=null) {
    stop();page=0;anchor=id;
    preview=null;
    if($('when'))delete $('when').dataset.dirty;
    paintTransport();
    request(t);
  }
  function jump() {
    const raw=$('when').value, t=ms(raw+'+08:00');
    if(!raw || !Number.isFinite(t))return app.notify('请输入有效的北京时间。','error');
    if(t<start||t>end)return app.notify('请输入日志起止范围内的北京时间。','error');
    inspector=null;go(t);
  }

  const statusName={
    unknown:'未知',assigned:'已分配',queued:'排队中',pending:'待开始',cancelled:'已取消',idle:'空闲',waiting:'等待中',blocked:'受阻',
    working:'执行中',running:'执行中',testing:'测试中',review:'审查中',reviewing:'审查中',
    completed:'已完成',done:'已完成',failed:'失败',rework:'返工',fixing:'修复中',paused:'暂停'
  };
  const kinds={handoff:'任务转交',agent:'注册角色',register:'注册角色',assign:'派活',review_request:'送审请求',start:'开始任务',wait:'等待依赖',
    task:'任务进展',progress:'进度更新',message:'工作记录',activity:'工作记录',usage:'用量记录',
    token:'用量记录',artifact:'提交产物',review:'审查意见',test:'测试结果',fix:'修复记录',finish:'完成任务',
    complete:'完成任务',dependency:'任务依赖',status:'状态变化',note:'工作记录',error:'异常记录'};
  function tone(status) {
    if(['completed','done','pass','passed'].includes(status))return 'ok';
    if(['failed','fail','rejected','blocked','rework','fixing','changes'].includes(status))return 'problem';
    if(['waiting','paused','pending','assigned','queued','idle','unknown'].includes(status))return 'wait';
    if(['review','reviewing','testing'].includes(status))return 'check';
    return 'run';
  }
  const badge=s=>'<span class="ast-badge ast-'+tone(s)+'">'+esc(statusName[s]||s||'未记录')+'</span>';
  const shortLabel=(s,len=55)=>{s=String(s??'').replace(/\s+/g,' ').trim();return s.length>len?s.slice(0,len-1)+'…':s;};
  const ell=s=>'<span class="ast-ell" title="'+esc(s)+'">'+esc(s)+'</span>';
  function reviewLabel(e,r){
    const verdict=e.result==='pass'?'通过':'未通过';
    if(!r?.current)return '上报'+verdict+' · 未生效或已失效';
    if(!r.independent)return '自检'+verdict;
    if(e.result==='fail')return '独立复核未通过';
    return r.valid?'独立通过':'上报通过 · 不计入验收';
  }
  function formatEvent(e,tasks,agents,reviews) {
    const prefix=agents.get(e.agent)?.name || e.agent || '未署名';
    const task=tasks.get(e.task)?.title || e.title || e.task || '';
    const text=e.text || e.message || e.path || (e.status?statusName[e.status]||e.status:'') || task || e.name || e.id;
    const verdict=e.kind==='review'?reviewLabel(e,reviews.get(e.id)):
      e.result==='pass'?'通过':e.result==='fail'?'未通过':e.result;
    const recipient=e.to?'→ '+(agents.get(e.to)?.name||e.to):'';
    const revision=e.artifact&&e.version?e.artifact+' · '+e.version:'';
    const brief=[verdict,recipient,revision,text].filter(Boolean).join(' · ');
    return {prefix,task,brief};
  }
  function makePanel() {
    host.innerHTML='<div id="ast-work"><div class="ast-header"><div><h2>时间轴回放</h2><span id="ast-summary"></span></div>'+
      '<div class="ast-locate"><label for="ast-when">北京时间</label><input type="datetime-local" id="ast-when" step="0.001">'+
      button('jump','定位','clock')+'</div></div>'+
      '<div id="ast-proof" hidden><div id="ast-proof-info" role="status"></div>'+button('to-map','返回拓扑','graph')+'</div>'+
      '<div class="ast-pane"><section class="ast-box"><div class="ast-top"><h3>并行任务</h3>'+
      '<div class="ast-legend">'+[['run','执行'],['wait','等待'],['check','审查'],['problem','异常 / 返工'],['ok','完成']].map(([c,v])=>'<span>'+symbol('ast-'+c)+v+'</span>').join('')+'</div></div>'+
      '<div id="ast-chart" aria-label="任务甘特图"></div><div id="ast-detail"></div></section>'+
      '<section class="ast-box ast-log"><div class="ast-top"><h3>事件流 <small id="ast-count"></small></h3>'+
      '<select id="ast-filter" aria-label="按角色筛选"><option value="">全部角色</option></select></div>'+
      '<div id="ast-feed"></div><div class="ast-pager">'+button('older','更早','left')+'<span id="ast-page"></span>'+button('newer','更新','right')+'</div></section></div></div>';
    on('jump',jump);
    on('to-map',()=>{
      app.show('topology');
      const target=document.querySelector('#as-wires [aria-pressed="true"],#as-wires [aria-selected="true"]')||
        document.querySelector('[data-nav="topology"]');
      target?.focus({preventScroll:true});
      app.revealGraphFocus();
    });
    $('when').oninput=e=>{e.target.dataset.dirty='1';stop();paintTransport();};
    $('when').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();jump();}};
    $('filter').onchange=e=>{filter=e.target.value;page=0;anchor=null;draw();};
    on('older',()=>{stop();page++;anchor=null;draw();paintTransport();});
    on('newer',()=>{stop();anchor=null;page=Math.max(0,page-1);draw();paintTransport();});
    $('chart').onclick=e=>{
      const row=e.target.closest('[data-ast-task]');
      if(row){inspector=row.dataset.astTask;draw();return;}
      const bar=e.target.closest('[data-time]');
      if(bar){inspector=bar.dataset.owner;go(Number(bar.dataset.time));return;}
      const track=e.target.closest('.ast-band');
      if(track) {
        const box=track.getBoundingClientRect();
        go(between(start+(e.clientX-box.left)/box.width*(end-start)));
      }
    };
    $('feed').onclick=e=>{
      const node=e.target.closest('[data-ast-event]');
      if(!node)return;
      inspector=node.dataset.owner || null;
      go(Number(node.dataset.time),node.dataset.astEvent);
    };
    $('detail').onclick=e=>{
      const n=e.target.closest('[data-ast-task]');
      if(n){inspector=n.dataset.astTask;draw();}
    };
  }
  function draw() {
    if(!visibleData || !host || host.hidden || !$('chart'))return;
    const data=visibleData, snapshot=data.snapshot||{};
    const tasks=new Map((snapshot.tasks||[]).map(t=>[t.id,t]));
    const agents=new Map((snapshot.agents||[]).map(a=>[a.id,a]));
    const reviews=new Map((snapshot.reviews||[]).map(r=>[r.id,r]));
    const stats=snapshot.progress || {};
    const amount=nearest(cursor,true);
    $('summary').textContent=(!live?'只读快照':app.offline()?'离线快照':app.archive()?'历史记录':'跟随上报')+' · 完成 '+(stats.completed||0)+' / '+(stats.total||0)+' 项任务 · 独立复核通过 '+(stats.verified||0)+' 项';
    const segments=new Map();
    for(const span of snapshot.gantt||[]) {
      if(!segments.has(span.task))segments.set(span.task,[]);
      segments.get(span.task).push(span);
    }
    const zoom=end-start<60000?milli:fmt;
    const crossings=times.length && stamp(start).slice(0,10)!==stamp(end).slice(0,10);
    const tick=ms=>crossings?stamp(ms).slice(5,16).replace('T',' '):zoom(ms);
    let axis='<div class="ast-gantt-row ast-ruler"><span>负责人 / 任务</span><div>';
    for(const f of [0,.25,.5,.75,1])axis+='<span>'+esc(tick(start+(end-start)*f))+'</span>';
    axis+='</div><span>状态</span></div>';
    const points=new Map();
    const associations=new Map((snapshot.artifacts||[]).map(a=>[a.id,a.task]));
    for(let i=0;i<amount;i++) {
      const e=events[i];
      if(!['review','handoff'].includes(e.kind) && !['failed','completed','cancelled'].includes(e.status))continue;
      const key=e.task||associations.get(e.artifact);
      if(!key)continue;
      if(!points.has(key))points.set(key,[]);
      points.get(key).push(e);
    }
    if(!tasks.has(inspector))inspector=null;
    const recent=amount?events[amount-1]:null;
    const chosen=tasks.get(inspector)||tasks.get(recent?.task)||tasks.values().next().value;
    const rows=[];
    for(const task of tasks.values()) {
      const owner=agents.get(task.agent);
      const record=segments.get(task.id)||[];
      let spans='';
      for(const s of record) {
        const from=ms(s.start), to=Math.min(cursor,Number.isFinite(ms(s.end))?ms(s.end):cursor);
        if(!Number.isFinite(from)||to<from)continue;
        const desc=(agents.get(s.agent)?.name||s.agent)+' · '+(statusName[s.status]||s.status)+' · '+milli(from)+' 至 '+milli(to)+' · '+sec(to-from);
        spans+='<button type="button" class="ast-block ast-'+tone(s.status)+'" style="left:'+pct(from)+'%;width:'+Math.max(0,pct(to)-pct(from))+
          '%" data-time="'+from+'" data-owner="'+esc(task.id)+'" aria-label="'+esc(desc)+'" title="'+esc(desc)+'"></button>';
      }
      for(const e of (points.get(task.id)||[]).slice(-40)) {
        const when=ms(e.ts);
        const kind=e.kind==='review'?reviewLabel(e,reviews.get(e.id)):
          e.kind==='handoff'?'任务转交至 '+(agents.get(e.to)?.name||e.to):statusName[e.status];
        const hue=e.kind==='review'?'check':e.kind==='handoff'?'wait':e.status==='completed'?'ok':'problem';
        const desc=kind+' · '+(agents.get(e.agent)?.name||e.agent)+' · '+milli(when,true);
        spans+='<button type="button" class="ast-point ast-'+hue+'" style="left:'+pct(when)+
          '%" data-time="'+when+'" data-owner="'+esc(task.id)+'" aria-label="'+esc(desc)+'" title="'+esc(desc)+'"></button>';
      }
      rows.push('<div class="ast-gantt-row'+(task===chosen?' ast-selected':'')+'"><button type="button" class="ast-agent" data-ast-task="'+esc(task.id)+'">'+
        '<b>'+ell(owner?.name || task.agent)+'</b>'+ell(task.title || task.id)+'</button>'+
        '<div class="ast-band">'+spans+'<i class="ast-needle" style="left:'+pct(cursor)+'%"></i></div>'+badge(app.display(task))+'</div>');
    }
    const offset=$('chart').scrollLeft, distance=$('chart').scrollTop;
    $('chart').innerHTML=rows.length?'<div class="ast-gantt">'+axis+rows.join('')+'</div>':'<div class="ast-no">'+
      (times.length?'截至这一刻还没有分配任务。用下方“下一时刻”继续。':'此项目没有可回放的日志。')+'</div>';
    $('chart').scrollLeft=offset;$('chart').scrollTop=distance;
    const deps=(chosen?.depends||[]).map(id=>tasks.has(id)?
      '<button type="button" class="ast-link" data-ast-task="'+esc(id)+'">'+esc(tasks.get(id).title||id)+' · '+esc(statusName[app.display(tasks.get(id))]||app.display(tasks.get(id)))+'</button>':
      '<span>'+esc(id)+'（无记录）</span>');
    $('detail').innerHTML=chosen?'<div class="ast-task-info"><div>'+symbol('ast-'+tone(app.display(chosen)))+'<b>'+esc(chosen.title)+'</b>'+
      '<span>'+esc(app.report(chosen))+' · '+app.time(chosen.report_at)+'</span>'+
      '<span>状态跨度 '+(app.display(chosen)==='unknown'?'不推算':chosen.elapsed_ms?sec(chosen.elapsed_ms):'无区间')+'（非实际工时）</span><span>产物 '+(chosen.artifacts?.length||0)+'</span><span>'+(chosen.verified?'独立复核通过':'未获有效独立复核')+'</span></div>'+
      '<div><span>依赖任务</span>'+(deps.length?deps.join(''):'<span>无已记录的依赖</span>')+'</div></div>':
      '<p class="ast-caption">日志只读，回放不会执行任务或改变原项目。</p>';
    if(filter && !agents.has(filter))filter='';
    const options='<option value="">全部角色</option>'+[...agents.values()].map(a=>'<option value="'+esc(a.id)+'">'+esc(a.name||a.id)+'</option>').join('');
    if($('filter')._options!==options){$('filter').innerHTML=options;$('filter')._options=options;}
    $('filter').value=filter;
    const records=events.slice(0,amount).filter(e=>!filter||e.agent===filter).reverse();
    const size=7, max=Math.max(1,Math.ceil(records.length/size));page=Math.min(max-1,page);
    const index=anchor?records.findIndex(e=>e.id===anchor):-1;
    const linked=index>=0?records[index]:null;
    if(linked){
      page=Math.floor(index/size);
      const at=ms(linked.ts),same=nearest(at,true)-nearest(at);
      $('proof-info').textContent='已定位 '+linked.id+' · '+milli(at,true)+
        (same>1?' · 同一毫秒含 '+same+' 条事件，快照包含该时刻全部记录。':'');
    }
    $('proof').hidden=!linked;
    $('count').textContent=String(records.length);
    $('page').textContent=(page+1)+' / '+max;
    $('older').disabled=page+1>=max;$('newer').disabled=page===0;
    $('feed').innerHTML=records.slice(page*size,(page+1)*size).map(e=>{
      const {prefix,task,brief}=formatEvent(e,tasks,agents,reviews);
      const t=ms(e.ts), hint=[milli(t,true),prefix,task,shortLabel(brief,260)].filter(Boolean).join(' · ');
      return '<button type="button" class="ast-event" '+(e===linked?'aria-current="true" ':'')+'data-ast-event="'+esc(e.id)+'" data-owner="'+esc(e.task)+'" data-time="'+t+'" title="'+esc(hint)+'">'+
        '<span><time>'+milli(t)+'</time><b>'+esc(kinds[e.kind]||e.kind)+'</b>'+ell(prefix)+'</span>'+ell(shortLabel(brief,100))+'</button>';
    }).join('')||'<div class="ast-no">截至此刻暂无匹配事件。</div>';
  }

  // A direct jump supersedes autoplay, a queued scrub and any stale filter.
  function pauseForEvidence(){
    stop();pending=null;preview=null;
    if($('when'))delete $('when').dataset.dirty;
    paintTransport();
  }
  function locate(id){
    if(!visibleData||host.hidden||live)return false;
    const row=events.slice(0,nearest(cursor,true)).find(e=>e.id===id&&ms(e.ts)===cursor);
    if(!row)return false;
    const artifact=visibleData.snapshot?.artifacts?.find(a=>a.id===row.artifact);
    inspector=row.task||artifact?.task||null;
    filter='';anchor=id;page=0;
    draw();
    const button=$('feed').querySelector('[aria-current="true"]');
    if(button){
      button.focus({preventScroll:true});
      button.scrollIntoView({block:'nearest',inline:'nearest'});
    }
    return !!button;
  }
  function mount(options){
    app=options;
    host=document.getElementById('panel-timeline');
    transport=document.getElementById('as-transport');
    controls();
  }
  function render(data) {
    if(!app||!data)return;
    const old=project;
    visibleData=data;project=pid(data);
    if(old!==project) {
      stop();pending=null;filter='';inspector=null;anchor=null;page=0;preview=null;
      if($('when'))delete $('when').dataset.dirty;
    }
    const wasEmpty=!times.length;
    // The API includes the full export log. Do not reveal future-dated events on the observation track.
    const horizon=ms(data.now);
    events=(data.events||[]).filter(e=>ms(e.ts)<=horizon).sort((a,b)=>ms(a.ts)-ms(b.ts));
    times=events.map(e=>ms(e.ts));
    start=times[0]||0;end=times.at(-1)??start;
    if((old!==project || wasEmpty) && times.length) {
      speed=speeds.find(v=>v>=1 && ((end-start)/v<=55000))||speeds.at(-1);
    }
    live=!Number.isFinite(ms(data.at));
    cursor=live?end:between(ms(data.at));
    if(live||(anchor&&!events.some(e=>e.id===anchor&&ms(e.ts)===cursor)))anchor=null;
    if(!host.hidden) {
      if(!$('work'))makePanel();
      draw();
    }
    paintTransport();
  }
  function guide() {
    if(guideDialog?.open)return;
    const d=guideDialog=document.createElement('dialog');
    d.className='ast-guide';d.setAttribute('aria-labelledby','ast-guide-title');
    const step=(n,t,s)=>'<li><b>'+n+'</b><div><strong>'+esc(t)+'</strong><p>'+esc(s)+'</p></div></li>';
    d.innerHTML='<div class="ast-top"><h2 id="ast-guide-title">三分钟看懂一次协作</h2>'+button('close','关闭','close','ast-icon')+'</div><ol>'+
      step('01','选一条数据来源','在「接入项目」加载赛车模拟团队，或运行本地 SDK 示例。前者是虚构日志，后者实际执行本机脚本、生成小报告并核对数字。')+
      step('02','从连线追到具体事件','在「协作拓扑」点线查证据、看等谁处理。定位事件后在时间线查看高亮记录；同一毫秒的记录共用一帧。返回拓扑仍是当时快照，点底部「回到实时」恢复跟随。')+
      step('03','检查交付，不只看“完成”','在「产物与审查」核对当前版本的独立复核。旧版本通过、自检或缺记录都不等于通过。用量只认日志中的已知数字，缺失不当作零。')+
      '</ol><p class="ast-caption">执行中只表示 5 分钟内有状态上报。超过时限显示未知，不代表已停工；状态跨度不等于实际工时。回放只读，不重跑任务。停止在最后一帧仍是历史状态，请点「回到实时」接收新事件。</p>'+
      '<div class="ast-guide-foot">'+button('okay','知道了','check')+'</div>';
    document.body.append(d);
    on('close',()=>d.close());on('okay',()=>d.close());
    d.onclose=()=>{d.remove();guideDialog=null;};d.showModal();
  }
  window.ASTimeline={mount,render,guide,pauseForEvidence,locate,leave(){}};
})();

