// A point-in-time inbox. Ownership/status comes from the projection, not the
// organization tree, the latest note, or the name of the last person to write.
'use strict';
window.RelayWaiting = (() => {
  const pages = new WeakMap(), size = 8;
  const labels = {pending:'待启动', running:'执行中', waiting:'等待', blocked:'阻塞',
    failed:'失败', completed:'已完成', cancelled:'已取消', unknown:'状态未知'};
  const explicit = new Set(['waiting', 'blocked', 'failed']);

  function collect(ctx) {
    const data=ctx.snapshot, s=data?.snapshot;
    if (!s) return [];
    const tasks=new Map(s.tasks.map(t=>[t.id,t])), events=new Map(), items=[];
    const requests=new Map(), selfChecks=new Map(), failures=new Map(), tests=new Map();
    const versions=new Map(s.artifacts.map(f=>[f.id,f.version]));
    const accepted=new Map((s.relations||[]).filter(r=>r.type==='review_request').map(r=>[r.id,r]));
    const reviews=new Map((s.reviews||[]).filter(r=>r.current).map(r=>[r.id,r]));
    // /api/state includes the entire journal even during replay. Only join
    // exact report IDs within this prefix. Store order breaks millisecond ties.
    const cutoff=Date.parse(s.at);
    for (const e of data.events||[]) {
      if (e.project!==data.project || !(Date.parse(e.ts)<=cutoff)) continue;
      events.set(e.id,e);
      const key=e.artifact;
      if (!key) continue;
      // A same-label fix or republication starts a different revision.
      if (e.kind==='artifact' || e.kind==='fix') {
        requests.delete(key);
        failures.delete(key);tests.delete(key);
      } else if (accepted.has(e.id)) {
        if (!requests.has(key)) requests.set(key,new Map());
        requests.get(key).set(accepted.get(e.id).receiver,e);
      } else if (reviews.has(e.id)) {
        const review=reviews.get(e.id);
        requests.get(key)?.delete(review.agent);
        if (!review.independent) selfChecks.set(key,review);
        if (review.independent && review.result==='fail') failures.set(key,e);
      } else if (e.kind==='test' && e.result==='fail' && e.version===versions.get(key)) tests.set(key,e);
    }
    function stage(t) {
      if (!t) return '未登记';
      if (t.status==='completed') return t.verified?'已完成 · 独验通过':'已完成 · 未获独验签收';
      if (t.status==='running' && (!data.at && ctx.offline?.() || t.display_status!=='running')) return '状态未知';
      return labels[ctx.display?.(t)||t.display_status||t.status]||'状态未知';
    }
    function report(t) {
      const event=events.get(t?.report_id);
      return event && event.task===t.id ? event : null;
    }
    for (const t of s.tasks) {
      if (t.status==='completed' || t.status==='cancelled') continue;
      const deps=t.depends||[];
      const open=deps.filter(id=>tasks.get(id)?.status!=='completed');
      const stated=explicit.has(t.status);
      if (!stated && !open.length) continue;
      const cause=stated ? report(t)?.text?.trim() || '原因未知 · 本次上报未说明' : '';
      items.push({
        key:'task:'+t.id, level:t.status==='failed'||t.status==='blocked'?0:stated?1:3,
        stage:stage(t), title:t.title, owner:t.agent, event:report(t), cause,
        target:open.map(id=>tasks.get(id)?.agent||''), waiting:t.status==='waiting'||t.status==='blocked', stated,
        task:t.id,
        details:()=>deps.map(id=>{
          const dep=tasks.get(id);
          return {owner:dep?.agent,title:dep?.title||id,stage:stage(dep),event:report(dep),
            note:explicit.has(dep?.status)?report(dep)?.text?.trim()||'原因未知 · 本次上报未说明':''};
        })
      });
    }
    for (const f of s.artifacts||[]) {
      const t=tasks.get(f.task);
      if (t?.status==='cancelled') continue;
      const title=f.id+' · '+f.version, task=t?.id, owner=t?.agent||f.agent;
      // A failed test is not a rejected review. A subsequent revision may
      // need a retest but must not inherit the earlier failure's text.
      if (f.verdict==='fail' || f.retest_needed) {
        const test=f.test_result==='fail';
        const event=(test?tests:failures).get(f.id);
        const reason=event?.version===f.version && (test ? event.kind==='test' :
          !f.retest_needed && event.kind==='review' && f.reviewer===event.agent) ? event : null;
        items.push({key:'fix:'+f.id,level:f.verdict==='fail'?0:1,
          stage:test?'测试失败':f.retest_needed?'待复测':'独验未通过',
          title,task,owner,event:reason,cause:f.retest_needed&&!test?'此前测试失败，本版尚需复测':
            reason?.text?.trim()||'原因未知 · 本次上报未说明'});
      }
      for (const event of requests.get(f.id)?.values()||[]) {
        if (event.version!==f.version) continue;
        const reviewer=accepted.get(event.id).receiver;
        const note=f.authors?.includes(reviewer)?'接收人参与制作，此次仅可自检':
          f.approved?'已有有效独验，未见该成员后续同版审查':
          selfChecks.has(f.id)?'已报自检，尚未独验通过':'仅已送审，未见该成员后续同版审查';
        items.push({key:'request:'+event.id,level:2,stage:'待回复',title,task,owner:event.agent,
          target:[reviewer],event,cause:note,request:true,extra:event.text?.trim()});
      }
    }
    items.sort((a,b)=>a.level-b.level);
    return items;
  }

  function element(tag,cls,text) {
    const el=document.createElement(tag);
    if (cls) el.className=cls;
    if (text) el.textContent=text;
    return el;
  }

  function render(ctx) {
    const {root,snapshot:data}=ctx, s=data?.snapshot;
    if (!root) return;
    if (!s) {root.replaceChildren();pages.delete(root);return;}
    const rows=collect(ctx), names=new Map(s.agents.map(a=>[a.id,a.name||a.id]));
    // A display name is not an identity, particularly for two parallel reviewers.
    const counts=new Map();
    for (const value of names.values()) counts.set(value,(counts.get(value)||0)+1);
    const name=id=>{
      if (!id) return '待指派';
      const value=names.get(id)||id;
      return counts.get(value)>1 ? value+' ('+id+')' : value;
    };
    const state=pages.get(root)?.project===data.project ? pages.get(root) : {project:data.project,page:0,open:null};
    pages.set(root,state);
    const total=Math.max(1,Math.ceil(rows.length/size));
    const urgent=rows.filter(r=>r.level===0).length;
    const head=element('div','rtw-heading');
    head.append(element('h2','','等谁处理'),element('span',urgent?'rtw-danger':'',
      !rows.length?'无已上报阻塞':(urgent?urgent+' 项异常 · ':'')+rows.length+' 条待看'));
    if (!rows.length) {root.replaceChildren(head);state.open=null;state.page=0;state.scroll=0;return;}

    const list=element('div','rtw-list');
    list.setAttribute('role','list');
    list.setAttribute('aria-label','前置任务、状态上报与送审请求');
    const pager=element('div','rtw-pager');
    const active=root.contains(document.activeElement)?document.activeElement.dataset.waitFocus:null;
    const previous=state.scroll||0;
    list.onscroll=()=>{if (list.getClientRects().length) state.scroll=list.scrollTop;};
    function control(label,key,run) {
      const btn=element('button','rtw-action',label);
      btn.type='button';
      btn.dataset.waitFocus=key;
      btn.onclick=run;
      return btn;
    }
    function member(id,key) {
      if (!id || !names.has(id) || !ctx.select) return element('span','',name(id));
      const btn=control(name(id),key,()=>ctx.select(id));
      btn.setAttribute('aria-label','查看成员：'+name(id));
      return btn;
    }
    function trace(host,e,key) {
      if (!ctx.seek || !e?.id) return;
      const button=control('回看上报',key,async()=>{
        try {await ctx.seek(e.ts,e.id);}
        catch {button.textContent='重试回看';}
      });
      button.title=(ctx.time?.(e.ts,'full')||e.ts)+' · '+e.id;
      button.setAttribute('aria-label','回看上报：'+button.title);
      host.append(button);
    }
    function describe(row,body) {
      const by=element('div','rtw-by');
      by.append(row.request?'送审人：':'负责人：',member(row.owner,row.key+'.a'));
      if (row.request) by.append('　审查人：',member(row.target[0],row.key+'.b'));
      trace(by,row.event,row.key+'.e');
      body.append(by);
      if (row.extra) body.append(element('p','rtw-cause',row.extra));
      const deps=row.details?.()||[];
      if (!deps.length && row.stated) body.append(element('small','','未登记前置任务'));
      deps.forEach((d,i)=>{
        const box=element('div','rtw-dep'), key=row.key+'.d'+i;
        const title=element('p','','前置 · '+d.title);
        const status=element('div','rtw-by');
        status.append(member(d.owner,key),element('span','',d.stage));
        trace(status,d.event,key+'.e');
        box.append(title,status);
        if (d.note) box.append(element('p','rtw-cause',d.note));
        body.append(box);
      });
    }
    function draw() {
      state.page=Math.min(state.page,total-1);
      const start=state.page*size;
      list.replaceChildren();
      for (const r of rows.slice(start,start+size)) {
        const el=element('div','rtw-item'), button=element('button','rtw-toggle');
        el.setAttribute('role','listitem');
        el.dataset.waitTask=r.task||'';
        const banner=element('span','rtw-top');
        const ids=[...new Set(r.target||[])];
        const owner=name(r.owner);
        const targets=ids.length>2?ids.length+' 方':ids.map(name).join('、');
        const relation=ids.length?(r.request?' → 送审给 ':r.waiting&&!ids.includes(r.owner)?' · 等 ':' · 前置 ')+targets:'';
        banner.append(element('span','rtw-people',owner+relation),
          element('span',r.level===0?'rtw-danger':r.level===3?'rtw-info':'rtw-warn',r.stage));
        button.type='button';
        button.dataset.waitFocus=r.key;
        button.append(banner,element('span','rtw-title',r.title));
        if (r.cause) button.append(element('span','rtw-cause',r.cause));
        const body=element('div','rtw-body');
        function toggle(open) {
          body.hidden=!open;
          button.setAttribute('aria-expanded',String(open));
          if (open && !body.childNodes.length) describe(r,body);
        }
        button.onclick=()=>{
          if (body.hidden) {
            const expanded=list.querySelector('.rtw-toggle[aria-expanded="true"]');
            if (expanded) {expanded.setAttribute('aria-expanded','false');expanded.nextElementSibling.hidden=true;}
          }
          state.open=body.hidden?r.key:null;
          toggle(!!state.open);
          if (state.open) list.scrollTop=el.offsetTop;
          state.scroll=list.scrollTop;
        };
        toggle(state.open===r.key);
        el.append(button,body);
        list.append(el);
      }
      if (total>1) {
        function page(delta) {
          state.page+=delta;state.open=null;
          draw();list.scrollTop=0;state.scroll=0;
          list.querySelector('button')?.focus({preventScroll:true});
        }
        const back=control('上一页','prev',()=>page(-1)),forward=control('下一页','next',()=>page(1));
        back.disabled=!state.page;forward.disabled=state.page===total-1;
        pager.replaceChildren(back,element('span','',(state.page+1)+' / '+total),forward);
      }
    }
    draw();
    root.replaceChildren(head,list);
    if (total>1) root.append(pager);
    list.scrollTop=previous;
    if (active) [...root.querySelectorAll('[data-wait-focus]')].find(x=>x.dataset.waitFocus===active)?.focus({preventScroll:true});
  }
  return {render};
})();
