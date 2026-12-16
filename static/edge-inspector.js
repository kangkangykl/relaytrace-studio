// Every card is scoped to a relation in the active snapshot. Raw history is
// not a source of new edges (the server returns future rows during replay).
(() => {
  'use strict';
  const labels = {
    parent:'组织关系', depends:'任务依赖', assign:'真实派活',
    handoff:'任务转交', review_request:'送审请求', review:'审查结果'
  };
  const byId = rows => new Map(rows.map(row => [row.id, row]));
  const stamp = ts => {
    const ms = Date.parse(ts);
    return Number.isFinite(ms)
      ? new Date(ms + 8 * 3600000).toISOString().slice(0,23).replace('T',' ')
      : '时间未登记';
  };
  const keyOf = e => JSON.stringify([e.type,e.sender,e.receiver]);
  const pair = (a,b) => JSON.stringify([a,b]);
  const el = (tag,cls='',text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = String(text);
    return node;
  };
  function verdict(r) {
    if (r.current && r.valid && r.independent && r.result === 'pass')
      return ['独立通过 · 有效','ok'];
    const report = r.result === 'pass' ? '报告通过' : '报告未通过';
    if (!r.current) return ['历史记录 · '+report,'past'];
    if (!r.independent) return ['自检'+(r.result === 'pass'?'通过':'未通过')+' · 非独立','warn'];
    if (r.result === 'fail') return ['报告未通过 · 独立审查','fail'];
    return ['报告通过 · 不计入验收','warn'];
  }

  // The raw stream is ordered by (UTC millisecond, insertion sequence). A
  // version string can be reused; match by the publication/fix ID, not tag.
  // Only IDs in the projected snapshot may participate, even within one ms.
  function evidence(data,edge) {
    const s = data.snapshot;
    const agents = byId(s.agents), tasks = byId(s.tasks);
    const {sender,receiver,type} = edge;
    if (!agents.has(sender) || !agents.has(receiver) || sender === receiver) return;
    const name = id => agents.get(id)?.name || id;
    const base = {from:name(sender),to:name(receiver),tasks};
    const rows = [];
    if (type === 'parent') {
      if (agents.get(receiver).parent !== sender) return;
      return {...base,rows:[{title:'上级 → 下属',text:'依据成员登记的上级关系。组织归属不代表发生了派活、送审或转交。'}]};
    }
    if (type === 'depends') {
      for (const after of tasks.values()) {
        if (after.agent !== receiver) continue;
        for (const id of after.depends || []) {
          const before = tasks.get(id);
          if (before?.agent === sender) rows.push({before,after});
        }
      }
      return {...base,rows};
    }

    const cut = Date.parse(s.at || data.at || data.now);
    const allowed = e => Number.isFinite(cut) && Date.parse(e.ts) <= cut;
    const selected = byId((type === 'review'
      ? s.reviews.filter(r => r.agent === sender && r.author === receiver)
      : s.relations.filter(r => r.type === type && r.sender === sender && r.receiver === receiver)
    ).filter(allowed));
    if (!selected.size) return;
    // Corrections and publications are read from the snapshot;
    // order alone is recovered from the source stream. No raw artifact paths
    // or later event text is dereferenced by this view.
    const updates = new Map(), reviews = new Map(), revision = new Map();
    const latestReview = new Map();
    if (type === 'review_request') {
      const items = new Set(Array.from(selected.values(),r => r.artifact));
      for (const item of s.artifacts) if (items.has(item.id)) {
        for (const r of [...item.history, ...item.fixes]) if (allowed(r)) updates.set(r.id,r);
      }
      for (const r of s.reviews) {
        if (r.agent === receiver && items.has(r.artifact) && allowed(r)) reviews.set(r.id,r);
      }
    }
    let seq = 0;
    for (const raw of data.events) {
      ++seq;
      const id = raw.id;
      const publication = updates.get(id);
      if (publication) revision.set(publication.artifact,publication);
      const review = reviews.get(id), published = review && revision.get(review.artifact);
      if (published && published.version === review.version) {
        const key = pair(review.artifact,published.id), prev = latestReview.get(key);
        // A later, non-counting review must not erase a still-valid approval.
        if (!prev?.review.valid) latestReview.set(key,{seq,review});
      }
      const r = selected.get(id);
      if (!r || raw.project !== data.project || raw.ts !== r.ts || raw.kind !== type ||
          raw.agent !== sender || (type !== 'review' && raw.to !== receiver)) continue;
      const pub = revision.get(r.artifact);
      rows.push({...r,seq,text:type === 'review' ? r.text : raw.text,
        task:r.task || pub?.task, title:type === 'review' ? null : raw.title,
        revision:pub?.id, source:raw.source});
    }
    if (type === 'review_request') for (const row of rows) {
      const last = revision.get(row.artifact);
      const next = latestReview.get(pair(row.artifact,row.revision));
      row.replaced = !!last && !!row.revision && last.id !== row.revision;
      // A request is not a review. A later review of the same revision by
      // the recipient is context, not proof of a unique request/response ID.
      if (next && next.seq > row.seq) row.peer = next.review;
    }
    return {...base,rows:rows.reverse()};
  }

  const batch = 20;
  let host,seek,data,chosen=null,limit=batch;
  function clear(restoreFocus=false,announce=true) {
    const prev = chosen;
    chosen = null;
    host.hidden = true;
    host.replaceChildren();
    if (announce && prev) document.dispatchEvent(new CustomEvent('as:edge-clear',{
      detail:{key:keyOf(prev),restoreFocus}
    }));
  }
  function taskTitle(t) {
    return t && t.title && t.title !== t.id ? t.title+' · '+t.id : t?.id;
  }
  function jump(r) {
    const b = el('button','rt-evidence-jump','定位时间线 ↗');
    b.type = 'button';
    b.dataset.eventId = r.id;
    b.setAttribute('aria-label','定位时间线：'+stamp(r.ts)+'，事件 '+r.id);
    b.onclick = async () => {
      if (b.disabled || !host.contains(b)) return;
      b.disabled = true;
      try { await seek(r.ts,r.id); }
      catch {
        if (!host.contains(b)) return;
        const error = el('small','rt-evidence-fail','时间线暂不可用，请重试。');
        error.setAttribute('role','alert');
        b.parentNode.querySelector('[role=alert]')?.remove();
        b.parentNode.append(error);
      } finally { b.disabled = false; }
    };
    return b;
  }
  function card(r,tasks,type) {
    const row = el('article','rt-evidence-row');
    if (r.before) {
      row.append(el('small','','前置任务'),el('h3','',taskTitle(r.before)),
        el('small','','后续任务'),el('h3','',taskTitle(r.after)));
      return row;
    }
    if (!r.id) {
      row.append(el('h3','',r.title),el('p','',r.text));
      return row;
    }
    row.dataset.eventId = r.id;
    const when = el('time','',stamp(r.ts));
    when.dateTime = r.ts;
    const source = ({sdk:'本机 SDK',manual:'手工',sample:'模拟',import:'导入'})[r.source];
    const top = el('div','rt-evidence-meta');
    top.append(when);
    if (source) top.append(el('small','',source));
    row.append(top);
    const title = r.title || tasks.get(r.task)?.title || r.task;
    if (r.artifact) {
      const item = el('h3','rt-evidence-item',r.artifact);
      item.append(el('code','',r.version));
      row.append(item);
      if (title) row.append(el('small','','任务 · '+taskTitle({id:r.task,title})));
    } else if (title) row.append(el('h3','',taskTitle({id:r.task,title})));

    if (type === 'review') {
      const [text,tone] = verdict(r);
      row.append(el('strong','rt-evidence-'+tone,text));
      if (r.reason) row.append(el('small','',r.reason));
    } else if (type === 'review_request') {
      if (r.revision) row.append(el('small','','送审时的发布记录 · '+r.revision));
      if (r.replaced) row.append(el('strong','rt-evidence-past','历史送审 · 已重新提交'));
      if (r.peer) {
        const [text,tone] = verdict(r.peer);
        row.append(el('strong','rt-evidence-'+tone,'收件人后续同版审查：'+text));
        const peer = el('div','rt-evidence-peer');
        const clock = el('time','',stamp(r.peer.ts));
        clock.dateTime = r.peer.ts;
        peer.append(clock,el('code','',r.peer.id),jump(r.peer));
        row.append(peer);
        if (r.peer.reason && !r.peer.valid) row.append(el('small','',r.peer.reason));
      } else if (!r.replaced) {
        row.append(el('strong','rt-evidence-warn','已送审 · 未见收件人后续同版审查'));
      }
    }
    if (r.text) row.append(el('p','',r.text));
    const foot = el('div','rt-evidence-foot');
    foot.append(el('code','',r.id),jump(r));
    row.append(foot);
    return row;
  }

  function render(state,opening=false) {
    data = state;
    if (!chosen) return;
    if (!state?.snapshot || state.project !== chosen.project) return clear();
    const model = evidence(state,chosen);
    if (!model?.rows.length) return clear();
    const {type} = chosen;
    const structural = type === 'parent' || type === 'depends';
    const scroll = opening ? 0 : host.scrollTop;
    const focus = !opening && host.contains(document.activeElement) ? document.activeElement : null;
    const header = el('header','rt-evidence-head');
    // Long team names must not make a sticky header cover the event list.
    if ((model.from+model.to+chosen.sender+chosen.receiver).length > 72)
      header.classList.add('rt-evidence-tall');
    const top = el('div','as-between');
    const close = el('button','rt-evidence-close','×');
    close.type = 'button';
    close.setAttribute('aria-label','关闭连线详情，返回关系图');
    close.title = '返回关系图（Esc）';
    close.onclick = () => clear(true);
    top.append(el('h2','','连线证据 · '+labels[type]),close);
    const route = el('div','rt-evidence-route');
    const actor = (name,id) => {
      const who = el('span','',name);
      if (id !== name) who.append(el('small','',id));
      return who;
    };
    route.append(actor(model.from,chosen.sender),el('b','','→'),actor(model.to,chosen.receiver));
    const context = structural
      ? '按快照关系推导 · '+model.rows.length+' 组，非派活事件'
      : model.rows.length+' 条记录 · 最新在前 · 北京时间';
    header.append(top,route,el('small','',(state.at?'回放时点 · ':'')+context));
    const list = el('div','rt-evidence-list');
    for (const row of model.rows.slice(0,limit)) list.append(card(row,model.tasks,type));
    const more = el('button','btn small rt-evidence-more','查看更多（还剩 '+(model.rows.length-limit)+' 条）');
    if (model.rows.length > limit) {
      more.type = 'button';
      more.onclick = () => {
        const next = limit;
        limit += batch;
        render(data);
        const first = host.querySelectorAll('.rt-evidence-row')[next];
        if (first) { first.tabIndex = -1; first.focus(); }
      };
      list.append(more);
    }
    host.hidden = false;
    host.dataset.edgeType = type;
    host.replaceChildren(header,list);
    host.scrollTop = scroll;
    if (opening) {
      close.focus({preventScroll:true});
      // Target the header, not the whole overflow container: older Chromium
      // subtracts the container's own scroll-padding on a tall card list.
      if (innerWidth <= 930) header.scrollIntoView({block:'start'});
    } else if (focus) {
      const activeRow = focus.closest('article')?.dataset.eventId;
      const replacement = focus.dataset.eventId
        ? Array.from(host.querySelectorAll('.rt-evidence-jump')).find(b =>
            b.dataset.eventId === focus.dataset.eventId && b.closest('article')?.dataset.eventId === activeRow)
        : focus.classList.contains('rt-evidence-more') && more.isConnected ? more : null;
      (replacement || close).focus({preventScroll:true});
    }
  }
  function select(event) {
    const e = event.detail;
    if (!e) return clear(false,false);
    if (!data?.snapshot || !Object.hasOwn(labels,e.type) || (e.project && e.project !== data.project)) return;
    // Only the tuple identifies a selection. Never trust caller-supplied
    // summaries or event IDs, which can belong to a later snapshot.
    chosen = {project:data.project,type:e.type,sender:e.sender,receiver:e.receiver};
    limit = batch;
    render(data,true);
  }
  function escape(e) {
    if (e.key !== 'Escape' || !chosen || e.defaultPrevented || !host.getClientRects().length ||
        document.querySelector('dialog[open]')) return;
    if (host.contains(e.target) || e.target === document.body || e.target.closest?.('#as-wires')) {
      e.preventDefault();
      clear(true);
    }
  }
  function closeFromGraph(e) {
    if (chosen && (!e.detail?.key || e.detail.key === keyOf(chosen))) clear(false,false);
  }
  function init(options) {
    host = options.root;
    seek = options.seek;
    host.setAttribute('aria-label','连线证据');
    document.addEventListener('as:edge-select',select);
    document.addEventListener('as:edge-clear',closeFromGraph);
    document.addEventListener('keydown',escape);
  }
  window.ASEdgeInspector = {init,render};
})();
