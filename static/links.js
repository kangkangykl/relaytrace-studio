// Only read files the operator selects. Never evaluate an event or dereference its paths.
'use strict';
window.ASLinks=(()=>{
  let ctx,dialog,busy=false;
  const $=s=>dialog.querySelector(s);
  const escape=s=>ctx.esc(s);
  const uid=()=>crypto.getRandomValues(new Uint32Array(2)).join('-');
  function mount(context){
    ctx=context;
    dialog=document.createElement('dialog');
    dialog.id='as-links';
    dialog.setAttribute('aria-labelledby','link-title');
    dialog.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
    document.body.append(dialog);
  }
  function panel(title,hint,body,submit){
    dialog.innerHTML='<div class="lk-head"><h2 id="link-title">'+escape(title)+'</h2><button class="btn as-icon" type="button" aria-label="关闭" id="link-close">'+ctx.icon('close')+'</button></div>'+
      '<p class="lk-hint">'+escape(hint)+'</p><form id="link-form">'+body+
      '<p id="link-error" role="alert" hidden></p><div class="lk-bottom"><button class="btn" type="button" id="link-cancel">'+(submit?'取消':'完成')+'</button>'+
      (submit?'<button id="link-submit" class="btn primary" type="submit">'+escape(submit)+'</button>':'')+'</div></form>';
    $('#link-close').onclick=$('#link-cancel').onclick=()=>{if(!busy)dialog.close();};
    $('#link-form').onsubmit=e=>e.preventDefault();
    dialog.showModal();
  }
  function fail(message){
    const box=$('#link-error');box.hidden=false;box.textContent=message;
    box.scrollIntoView({block:'nearest'});
  }
  function post(fn){
    $('#link-form').onsubmit=async e=>{
      e.preventDefault();if(busy)return;
      const submit=$('#link-submit'),title=submit.textContent;
      $('#link-error').hidden=true;
      const disabled=[...dialog.querySelectorAll('button,input,select')].filter(x=>!x.disabled);
      busy=true;disabled.forEach(x=>x.disabled=true);submit.textContent='正在保存…';
      let receipt;
      try{
        receipt=await fn();
        await ctx.refresh(receipt.project);
        dialog.close();
        ctx.show('topology');
        ctx.notify('新增 '+receipt.inserted+' 条事件 · 跳过 '+receipt.duplicates+' 条重复记录'+(receipt.projects.length>1?' · 已写入 '+receipt.projects.length+' 个项目':''));
      }catch(err){
        fail(receipt?'事件已保存，但刷新未完成。请关闭弹窗再刷新页面。':err.message||'请检查填写内容。');
      }finally{
        busy=false;disabled.forEach(x=>x.disabled=false);submit.textContent=title;
      }
    };
  }
  function importFile(){
    panel('导入协作日志','只处理你选中的文件。导入内容会保存在本机事件库中，先移除密钥和私人信息。',`
      <label class="lk-file"><span>选择日志文件</span>
        <input id="log-file" type="file" accept=".json,.jsonl,.csv" required>
        <small id="log-info">UTF-8 格式 · 最高 32 MiB、20,000 条事件</small>
      </label>
      <p class="lk-tip">按项目与事件 ID 去重。若同一个 ID 的内容发生变化，整批不会写入。导入不读取产物路径。</p>
      <details><summary>文件要怎么写？</summary>
        <p>JSON 支持单条或数组；JSONL 每行一条；CSV 第一行是字段名。下面是一条虚构注册记录，可复制到空白文本并保存为 .json 文件。</p>
        <pre>{"id":"reg-1","project":"practice","agent":"lead","ts":"2026-12-01T09:00:00+08:00","kind":"agent","name":"林岚","role":"负责人"}</pre>
        <p>角色与任务分开记录。没有活动时显示“无活动”。完整字段及含跨日请求的校准样例在项目目录的 events/事件格式.md。</p>
      </details>`,'确认导入');
    const file=$('#log-file');
    file.onchange=()=>{
      const f=file.files[0];$('#link-error').hidden=true;
      $('#log-info').textContent=f?f.name+' · '+f.size.toLocaleString()+' 字节':'请重新选择文件';
    };
    post(async()=>{
      const f=file.files[0];
      const format=f?.name.match(/\.(jsonl|csv|json)$/i)?.[1].toLowerCase();
      if(!format||!f.size)throw Error('请选择非空的 JSON、JSONL 或 CSV 文件。');
      if(f.size>32*1024*1024)throw Error('文件超过 32 MiB，请拆分后再试。');
      return ctx.api('/api/import?format='+format,f);
    });
  }
  function exportFile(){
    const {project,events,at}=ctx.getData();
    if(!project)return ctx.notify('请先接入项目。','error');
    panel('导出完整事件','项目 '+project+' · 共 '+events.length+' 条事件。'+(at?'即使在回放中，也会导出当前时刻之后的全部记录。':''),`
      <div class="lk-exports">${[['jsonl','逐行事件 · 推荐备份'],['json','完整数组 · 适合程序读取'],['csv','表格形式 · 适合核对']].map(([ext,title])=>'<a class="btn" id="download-'+ext+'" download href="/api/export?project='+encodeURIComponent(project)+'&amp;format='+ext+'"><b>'+ext.toUpperCase()+'</b><span>'+title+'</span>'+ctx.icon('download',16)+'</a>').join('')}</div>
      <p class="lk-tip">导出可能包含项目路径与审查原文，分享前请检查。来源标记不随文件转移，重导时记为外部导入。${project==='racing-lab'?'内置赛车项目仅供模拟，若要复用这些事件，请先在副本里更改 project。':''}</p>`);
  }
  function addAgent(){
    const {project,projects,snapshot}=ctx.getData();
    const current=project!=='racing-lab'?project:null;
    panel('新增协作成员','创建一条可回放的手工记录，不会创建真实 AI 进程。可在本地新建项目，或在当前项目登记分工。',`
      <div class="lk-grid">
        <label>所属项目<select id="agent-project">${current?'<option selected value="'+escape(current)+'">'+escape(current)+'</option>':''}<option value="">新建项目</option></select></label>
        <label id="lk-new">项目编号<input id="new-project" required maxlength="96" value="team-${uid()}"></label>
        <label id="lk-parent">上级成员<select id="agent-parent"><option value="">无上级 · 独立节点</option>${(current?snapshot?.agents||[]:[]).map(a=>'<option value="'+escape(a.id)+'">'+escape(a.name)+' · '+escape(a.id)+'</option>').join('')}</select></label>
        <label>成员名称<input id="agent-name" required maxlength="120" placeholder="如：林岚"></label>
        <label>角色<input id="agent-role" list="lk-roles" required maxlength="120" placeholder="输入或选择">
          <datalist id="lk-roles">${['主 Agent','子 Agent','负责人','开发人员','测试人员','独立审查'].map(s=>'<option value="'+s+'">').join('')}</datalist></label>
        <label>成员编号<input id="agent-id" maxlength="96" required value="agent-${uid()}"></label>
        <label>使用模型（可选）<input id="agent-model" maxlength="180" placeholder="不清楚就留空"></label>
        <label>当前任务（可选）<input id="agent-task" maxlength="300" placeholder="留空表示暂无活动"></label>
        <label>任务状态<select id="agent-status" disabled>${['pending','running','waiting','blocked','completed','failed','cancelled'].map(x=>'<option value="'+x+'">'+ctx.label(x)+'</option>').join('')}</select></label>
      </div><p class="lk-tip">编号可用英文字母、数字、点、横线和下划线。赛车模拟不支持改写；要添加到其他项目，请先在主窗口切换项目。</p>`,'保存成员');
    const val=id=>$('#'+id).value.trim();
    const setProject=()=>{
      const first=!val('agent-project');
      $('#new-project').disabled=!first;
      $('#lk-new').hidden=!first;
      $('#lk-parent').hidden=first;
    };
    $('#agent-project').onchange=setProject;setProject();
    $('#agent-task').oninput=()=>{$('#agent-status').disabled=!val('agent-task');};
    $('#agent-name').focus();
    const reg='reg-'+uid(),job='task-'+uid();
    let submitted;
    post(async()=>{
      const target=val('agent-project')||val('new-project'),agent=val('agent-id');
      if(!target||target==='racing-lab')throw Error('请输入非保留的项目编号。');
      if(!val('agent-project')&&projects.some(p=>p.project===target))throw Error('这个项目已存在，请换一个编号。');
      if(target===current&&snapshot.agents.some(a=>a.id===agent))throw Error('该成员编号已存在，请使用不同编号。');
      submitted??=new Date().toISOString();
      const base={project:target,agent,ts:submitted};
      const row={...base,id:reg,kind:'agent',name:val('agent-name'),role:val('agent-role')};
      if(val('agent-model'))row.model=val('agent-model');
      if(target===current&&val('agent-parent'))row.parent=val('agent-parent');
      const items=[row];
      if(val('agent-task'))items.push({...base,id:job,kind:'task',task:job,title:val('agent-task'),status:val('agent-status')});
      return ctx.api('/api/manual',items);
    });
  }
  return {mount,importFile,exportFile,addAgent};
})();
