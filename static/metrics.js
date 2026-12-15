// 对照口径始终取自服务端。统计面板不再合并累计值或父任务汇总。
'use strict';
window.ASMetrics=ctx=>{
 const {esc,icon,fmt,time,empty,show,reviewResult}=ctx;
 const usageRoot=document.getElementById('panel-usage'),reviewRoot=document.getElementById('panel-reviews');
 let page=0,lastScope='',scope='project',group='by_agent',selected='',project='',filter='all',members,tasks;
 const sumText=n=>n===null?'未报':fmt(n);
 const person=id=>members.get(id)?.name||id||'未登记';
 const projectName=p=>p==='racing-lab'?'赛车实验室':p||'未登记';
 const pick=(key,choices,active)=>`<div class="as-switch as-group">${Object.entries(choices).map(([k,v])=>`<button data-${key}="${esc(k)}" aria-pressed="${active===k}">${v}</button>`).join('')}</div>`;
 const section=(title,info='')=>`<div class="as-between"><h2>${title}</h2>${info}</div>`;
 const kpi=(name,v,s,style='')=>`<div class="as-stat ${style}"><small>${name}</small><strong>${v}</strong><span>${s}</span></div>`;
 function usage(data){
   members=new Map(data.snapshot.agents.map(m=>[m.id,m]));
   const now=scope==='all'?data.usage:data.snapshot.tokens;
   const rows=now[group]||[],top=rows.reduce((peak,r)=>Math.max(peak,r.known),1);
   const identity=[data.project,scope,group].join(':'),pages=Math.max(1,Math.ceil(rows.length/100));
   page=identity===lastScope?Math.min(page,pages-1):0;
   lastScope=identity;
   const subset=rows.slice().sort((a,b)=>group==='daily'?b.date.localeCompare(a.date):b.known-a.known).slice(page*100,page*100+100);
   const pager=pages>1?`<div class="as-group"><button class="btn small" data-usage-page="-1" ${page?'':'disabled'}>上一页</button><small>${page+1} / ${pages} · 共 ${fmt(rows.length)} 项</small><button class="btn small" data-usage-page="1" ${page+1<pages?'':'disabled'}>下一页</button></div>`:'';
   
   const subtitle=scope==='all'?'仅统计本机已接入的上报，排除内置模拟团队，并非模型后台总用量。':'只统计当前项目，未记录不等于未消耗。';
   const d=now.daily||[],days=d.slice(-14),peak=Math.max(1,...days.map(x=>x.known));
   const bars=days.map(x=>`<div class="as-day"><span>${ctx.amount(x)}</span><div><i style="height:${x.known/peak*100}%"></i></div><small>${esc(x.date.slice(5))}</small><small class="as-orange">${x.unknown?'未知 '+x.unknown:''}</small></div>`).join('');
   const rowLabel=r=>group==='daily'?r.date:group==='by_project'?projectName(r.project):scope==='all'?r.project+' / '+r.agent:person(r.agent);
   usageRoot.innerHTML=`
    <div class="as-section-head"><div><h1>Token 统计</h1><p>${subtitle} 缓存已含在输入内，不重复相加；不换算订阅额度。</p></div>
     ${pick('scope',{project:'本项目',all:'全部项目'},scope)}</div>
    <article class="as-box as-stats">
     ${kpi('已知 Token',ctx.amount(now),now.requests||now.snapshots?'去重后 '+fmt(now.requests)+' 个请求':'不推测请求次数','as-aqua')}
     ${kpi('未知请求',now.requests?fmt(now.unknown):'未上报','总量缺失，不计作零','as-orange')}
     ${kpi('已报输入',sumText(now.input),'含缓存的输入总数')}
     ${kpi('已报输出',sumText(now.output),'只合计有记录的部分')}
     ${kpi('其中缓存',sumText(now.cached),'仅展示已报缓存量')}
    </article>
    <div class="as-split">
      <article class="as-box as-pad">${section('每日已知用量','<small>北京时间 · 最近 14 个有记录日期</small>')}
      ${days.length?`<div class="as-days" tabindex="0" aria-label="每日用量柱图"><div style="min-width:${days.length*86}px">${bars}</div></div>`:empty('暂无用量事件','当前范围没有可统计记录。','stats')}</article>
      <article class="as-box as-pad">${section('计数核对')}
      <dl class="as-audit">${[['重复请求观测',now.duplicates],['已排除父级汇总',now.summaries],['累计快照',now.snapshots],['缺总量快照',now.unknown_snapshots],['回退快照',now.rollbacks],['同请求数据冲突',now.conflicts],['已知总量但分类不完整',now.partial]].map(([k,v])=>`<dt>${k}</dt><dd>${fmt(v)}</dd>`).join('')}</dl></article>
    </div>
    <article class="as-box as-pad">${section('分组明细',pick('group',{by_agent:'按成员',by_project:'按项目',daily:'按日'},group))}
     ${pager}${rows.length?`<div class="as-table-scroll" tabindex="0" role="region" aria-label="分组用量，可左右滚动">
     <table class="as-table"><thead><tr><th>${{by_agent:'成员',daily:'日期',by_project:'项目'}[group]}</th><th>已知 Token</th><th>未知请求</th><th>输入</th><th>输出</th><th>缓存</th><th>去重请求</th></tr></thead>
     <tbody>${subset.map(r=>`<tr>
       <th scope="row">${group==='by_agent'&&r.project===data.project?`<button class="as-link" data-to-agent="${esc(r.agent)}">${esc(rowLabel(r))}${icon('right',14)}</button>`:esc(rowLabel(r))}</th>
       <td><div class="as-tbar"><i><b style="width:${r.known/top*100}%"></b></i><strong>${ctx.amount(r)}</strong></div></td>
       <td class="${r.unknown?'as-orange':''}">${fmt(r.unknown)}</td><td>${sumText(r.input)}</td><td>${sumText(r.output)}</td><td>${sumText(r.cached)}</td><td>${fmt(r.requests)}</td>
       </tr>`).join('')}</tbody></table></div>${pager}`:empty('没有分组数据','请接入含请求或快照用量的事件。','stats')}
    </article>`;
   usageRoot.onclick=e=>{
     const b=e.target.closest('button');if(!b)return;
     if(b.dataset.scope){scope=b.dataset.scope;usage(data);}
     if(b.dataset.group){group=b.dataset.group;usage(data);}
     if(b.dataset.usagePage){page+=Number(b.dataset.usagePage);usage(data);usageRoot.querySelector('.as-table-scroll')?.scrollIntoView({block:'start'});}
     if(b.dataset.toAgent)show('topology',b.dataset.toAgent);
   };
 }
 function verdict(f){
   if(f.approved)return '<span class="as-valid">独立通过</span>';
   if(f.verdict==='fail')return '<span class="as-fail">未通过</span>';
   return '<span class="as-orange">待复核</span>';
 }
 function flow(f,reviews){
   const latest=reviews.findLast(r=>r.agent===f.reviewer&&r.current);
   const step=(ico,label,value,desc,cls='')=>`<div class="as-stage ${cls}"><div>${icon(ico,19)}${label}</div><strong>${esc(value)}</strong><small>${esc(desc)}</small></div>`;
   const arrow=`<span class="as-flow-arrow">${icon('arrow',20)}</span>`;
   return `<div class="as-flow">${step('code','当前作者',person(f.agent),f.authors?.length>1?'共 '+f.authors.length+' 位开发或修复人':'开发 / 修复')}${arrow}
     ${step('cube','当前版本',f.version,tasks.get(f.task)?.title||f.task||'未关联任务')}${arrow}
     ${step('review','有效独立审查人',f.reviewer?person(f.reviewer):'待复核',latest?time(latest.ts):'以当前版本为准',f.approved?'as-passed':'')}</div>`;
 }
 function evidence(f,data){
   const s=data.snapshot,rs=s.reviews.filter(r=>r.artifact===f.id);
   const lookup=new Map(rs.map(r=>[r.id,r])),items=data.events.filter(e=>e.artifact===f.id&&['review','test','artifact','fix'].includes(e.kind)&&Date.parse(e.ts)<=Date.parse(s.at)).reverse();
   return `<div class="as-rev-head">${section(esc(f.path||f.id),verdict(f))}<p>${esc(f.id)} · 当前测试：${f.test_result?reviewResult(f.test_result):'未上报'} · ${f.fixes.length} 次修复 · ${rs.length} 次审查</p></div>
    ${f.retest_needed?'<p class="as-note as-orange">此前测试失败，当前版本仍待复测。修复记录不能替代复测。</p>':''}
    ${flow(f,rs)}
    ${f.authors?.length>1?`<p class="as-note">参与开发或修复：${esc(f.authors.map(person).join('、'))}。参与者的自检不计独立通过。</p>`:''}
    ${section('版本与复核记录','<small>最新在前 · 北京时间</small>')}
    <div class="as-records">${items.map(e=>{
      const r=lookup.get(e.id),kind={review:'审查',test:'测试',artifact:'发布',fix:'修复'}[e.kind];
      return `<div class="as-record ${e.result||e.kind}"><div class="as-between"><div class="as-group"><strong>${kind}</strong><span>${esc(person(e.agent))}</span><code>${esc(e.version)}</code>${e.result?reviewResult(e.result):''}</div><small>${time(e.ts)}</small></div>
        ${e.text?`<p>${esc(e.text)}</p>`:''}${r?`<small class="${r.valid?'as-valid':'as-orange'}">${esc(r.reason)}</small>`:''}
        </div>`;
    }).join('')}</div>`;
 }
 function reviews(data,agentId){
   const s=data.snapshot;
   members=new Map(s.agents.map(m=>[m.id,m]));tasks=new Map(s.tasks.map(t=>[t.id,t]));
   if(project!==data.project){selected='';filter='all';project=data.project;}
   if(agentId){selected=s.artifacts.find(f=>f.agent===agentId)?.id||s.reviews.find(r=>r.agent===agentId)?.artifact||'';filter='all';}
   const files=s.artifacts.filter(f=>filter==='all'||(filter==='ok'?f.approved:!f.approved));
   const f=files.find(x=>x.id===selected)||files[0];selected=f?.id;
   const available=new Set(s.artifacts.map(a=>a.id)),orphans=s.reviews.filter(r=>!available.has(r.artifact));
   reviewRoot.innerHTML=`<div class="as-section-head"><div><h1>产物与审查</h1><p>当前独立通过 ${s.artifacts.filter(x=>x.approved).length} / ${s.artifacts.length} 项。路径与版本只取自上报记录，不读取文件。</p></div>
    ${pick('approval',{all:'全部',ok:'独立通过',pending:'未通过或待核'},filter)}</div>
    <div class="as-review-grid">
      <aside class="as-box as-file-list">${section('产物索引',`<small>${files.length} 项</small>`)}
      ${files.map(x=>`<button data-file="${esc(x.id)}" aria-pressed="${x.id===selected}"><span>${icon('cube',16)}${esc(x.path||x.id)}</span>
      <small>${esc(person(x.agent))} · ${esc(x.version)} ${verdict(x)}</small></button>`).join('')||'<p class="as-note">此范围暂无产物。</p>'}</aside>
      <article id="as-evidence" class="as-box as-pad">${f?evidence(f,data):empty('没有匹配产物','可以切换筛选范围或检查产物发布事件。','folder')}</article>
    </div>
    ${orphans.length?`<article class="as-box as-pad">${section('尚未关联产物的审查')}<div class="as-records">${orphans.map(r=>`<div class="as-record"><strong>${esc(r.artifact)} · ${esc(r.version)}</strong> · ${esc(person(r.agent))} ${reviewResult(r.result)}<p>${esc(r.text)}</p><small>${esc(r.reason)}</small></div>`).join('')}</div></article>`:''}`;
   reviewRoot.onclick=e=>{
     const b=e.target.closest('button');if(!b)return;
     if(b.dataset.approval){filter=b.dataset.approval;reviews(data);}
     if(b.dataset.file){selected=b.dataset.file;reviews(data);if(innerWidth<780)document.getElementById('as-evidence').scrollIntoView();}
   };
 }
 return {usage,reviews};
};
