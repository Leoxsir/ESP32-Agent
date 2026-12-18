const $ = selector => document.querySelector(selector);
const token = $('meta[name="forge-token"]').content;
const state = {projects:[], project:null, conversation:null, run:null, events:[], eventCursor:0, busy:false,
  renderKey:'', conversations:[], settings:[], files:[], fileArea:'all', code:null, codeCache:new Map(),
  terminalJobs:new Map(), terminalLogs:new Map(), serialLogs:new Map(), serialCursor:new Map(),
  terminalTab:'terminal', virtualConnected:false, serialConnected:false, pollBusy:false, design:null};
const statusNames = {ready:'待执行',running:'执行中',waiting_approval:'等待确认',completed:'已完成',failed:'失败',rejected:'已拒绝'};
const eventNames = {'optimize.started':'开始比较布局与布线','optimize.finished':'已归档候选比较','optimize.failed':'方案比较中断',
  'route.started':'开始独立布线','route.finished':'已保存布线检查报告','route.failed':'自动布线中断',
  'pcb.started':'开始 PCB 初排','pcb.finished':'已保存 PCB 初排报告','pcb.failed':'PCB 初排中断',
  'eda.started':'开始生成原理图','eda.finished':'已生成原理图与核对报告','eda.failed':'原理图生成失败','run.created':'已建立工作流','step.started':'开始阶段','model.response':'模型回复已返回',
  'model.summary':'阶段摘要','tool.result':'工具执行','step.completed':'阶段产物已归档','approval.requested':'等待你的确认',
  'approval.granted':'已确认，继续执行','approval.rejected':'本次运行已拒绝','run.completed':'工作流结束',
  'context.reduced':'已缩短资料摘录，原文保留在工具记录中','model.retry':'重试当前模型请求','run.failed':'执行失败','design.revised':'按修改意见重新生成'};
const projectURL = action => '/api/projects/'+encodeURIComponent(state.project)+'/'+action;
function node(tag,text,className){const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(className)n.className=className;return n;}
function pretty(value){return JSON.stringify(value,null,2);}
function time(value){return value?new Date(value).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'}):'';}
function date(value){return value?new Date(value).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'';}
async function api(path,body){
  const options={headers:{'X-Forge-Token':token}};
  if(body!==undefined){options.method='POST';options.headers['Content-Type']='application/json';options.body=JSON.stringify(body);}
  const response=await fetch(path,options);const data=await response.json();
  if(!response.ok)throw new Error(data.error||'请求失败');return data;
}
function showError(error){$('#error').textContent=error.message||String(error);$('#error').hidden=false;}
function clearError(){$('#error').hidden=true;}
function setBusy(busy,label){state.busy=busy;$('#chat-send').disabled=busy;$('#code-ai-submit').disabled=busy;$('#settings-save').disabled=busy;$('#activity-label').textContent=busy?(label||'正在生成回复…'):'对话与产物自动保存在本机';}
function modal(id){$('#'+id).showModal();}
for(const button of document.querySelectorAll('[data-close]'))button.onclick=()=>$('#'+button.dataset.close).close();
function markdown(text){
  const root=node('div',undefined,'markdown');const lines=String(text||'').split('\n');let code=null,table=null;
  for(const line of lines){
    if(line.startsWith('```')){if(code){root.append(code);code=null;}else code=node('pre');table=null;continue;}
    if(code){code.textContent+=line+'\n';continue;}
    if(/^\s*\|/.test(line)){
      if(/^\s*\|[\s:|\-]+\|?\s*$/.test(line))continue;
      if(!table){table=node('table');root.append(table);}
      const row=node('tr');for(const cell of line.trim().replace(/^\||\|$/g,'').split('|'))row.append(node('td',cell.trim()));table.append(row);continue;
    }
    table=null;
    if(/^#{1,3}\s/.test(line)){const level=line.match(/^#+/)[0].length;root.append(node('h'+level,line.replace(/^#+\s*/,'')));}
    else if(line.trim()){const p=node('p',line.replace(/^[-*]\s/,'• '));root.append(p);}
  }
  if(code)root.append(code);return root;
}
function scrollToBottom(force=false){const el=$('#conversation-scroll');if(force||el.scrollHeight-el.scrollTop-el.clientHeight<200)el.scrollTop=el.scrollHeight;}
function currentProject(){return state.projects.find(p=>p.id===state.project);}
async function refreshProjects(){state.projects=await api('/api/projects');renderProjects();}
function renderProjects(){
  const nav=$('#project-list');nav.replaceChildren();
  for(const p of state.projects){
    const entry=node('div',undefined,'project-entry');const row=node('button',undefined,'project-row'+(p.id===state.project?' active':''));
    row.append(node('span','▱','folder'),node('span',p.title,'name'),node('span',String(p.conversations||0),'count'));
    row.title=p.path;row.onclick=()=>selectProject(p.id).catch(showError);entry.append(row);
    if(p.id===state.project){const list=node('div',undefined,'conversation-list');
      for(const c of state.conversations){const b=node('button',undefined,'conversation-link'+(c.id===state.conversation?.id?' active':''));b.append(node('span',c.title||'新对话'),node('small',date(c.created_at)));b.onclick=()=>selectConversation(c.id).catch(showError);list.append(b);}entry.append(list);}
    nav.append(entry);
  }
}
function remember(){try{localStorage.setItem('forge-selection',pretty({project:state.project,session:state.conversation?.id}));}catch(_){}}
async function newConversation(){
  if(!state.project)return;
  const c=await api(projectURL('conversations'),{provider:$('#provider').value,workflow:$('#workflow').value});
  state.conversations=await api(projectURL('conversations'));await selectConversation(c.id);await refreshProjects();$('#chat-input').focus();
}
async function selectProject(id){
  cacheCode();state.project=id;state.conversation=null;state.run=null;state.events=[];state.eventCursor=0;state.renderKey='';state.virtualConnected=false;state.serialConnected=false;state.design=null;
  state.conversations=await api(projectURL('conversations'));
  $('#project-title').textContent=currentProject()?.title||id;
  $('#terminal-cwd').textContent=id;$('#terminal-cwd').title=currentProject()?.path||id;
  let saved=null;try{saved=JSON.parse(localStorage.getItem('forge-selection')||'null');}catch(_){}
  const next=state.conversations.find(c=>c.id===saved?.session)||state.conversations[0];
  if(next)await selectConversation(next.id);else await newConversation();
  await Promise.all([loadCode(),loadDesign(),refreshPorts()]);renderProjects();renderTerminal();
}
async function selectConversation(id){
  window.resetKnowledgeHint?.();
  const c=await api(projectURL('conversations')+'/'+id);state.conversation=c;state.run=null;state.events=[];state.eventCursor=0;state.renderKey='';
  $('#conversation-title').textContent=c.title||'新对话';$('#conversation-title').title=c.directory||'';
  if(c.provider&&[...$('#provider').options].some(o=>o.value===c.provider))$('#provider').value=c.provider;
  if(c.workflow)$('#workflow').value=c.workflow;
  remember();await refreshConversation(true);renderProjects();await refreshAttachments();
}
async function refreshConversation(force=false){
  if(!state.project||!state.conversation)return;
  const project=state.project,id=state.conversation.id;
  const c=await api('/api/projects/'+project+'/conversations/'+id);
  if(project!==state.project||id!==state.conversation?.id)return;
  state.conversation=c;$('#conversation-title').textContent=c.title||'新对话';
  let run=null;
  if(c.run_id){run=await api('/api/runs/'+c.run_id);
    if(project!==state.project||id!==state.conversation?.id)return;
    if(state.run?.id!==run.id){state.events=[];state.eventCursor=0;}
    let more=await api('/api/runs/'+run.id+'/events?after='+state.eventCursor);
    if(project!==state.project||id!==state.conversation?.id)return;
    if(more.length){state.events.push(...more);state.eventCursor=more.at(-1).seq;}
  }
  state.run=run;
  const key=c.id+c.updated_at+(run?.updated_at||'')+state.eventCursor+String(state.busy);
  if(force||key!==state.renderKey){state.renderKey=key;renderTimeline(force);}
}
function renderTimeline(force=false){
  const scroller=$('#conversation-scroll');const nearBottom=scroller.scrollHeight-scroller.scrollTop-scroller.clientHeight<180;
  const oldTop=scroller.scrollTop;const container=$('#timeline');
  const opened=new Set([...container.querySelectorAll('details[open][data-key]')].map(n=>n.dataset.key));
  const feedback=container.querySelector('#review-feedback')?.value||'';
  const revisionStage=container.querySelector('#revision-stage')?.value;
  container.replaceChildren();
  const timeline=state.conversation?.timeline||[];$('#welcome').hidden=timeline.length>0||Boolean(state.run);
  for(const m of timeline){
    const message=node('section',undefined,'message '+m.role);const header=node('div',undefined,'message-header');
    header.append(node('span',m.role==='user'?'你':'F','avatar'),node('span',m.role==='user'?'你':m.role==='error'?'处理未完成':'Forge'),node('time',time(m.time)));
    const content=m.role==='user'?node('div',m.content,'message-body'):markdown(m.content);
    content.classList.add('message-body');message.append(header,content);container.append(message);
  }
  if(state.run)container.append(renderRun(state.run,feedback,revisionStage));
  if(state.busy){const n=node('div',undefined,'thinking');const dots=node('span',undefined,'dots');for(let i=0;i<3;i++)dots.append(node('i'));n.append(dots,node('span','正在处理 · 阶段与工具操作会显示在这里'));container.append(n);}
  for(const el of container.querySelectorAll('details[data-key]'))if(opened.has(el.dataset.key))el.open=true;
  scroller.scrollTop=force||nearBottom?scroller.scrollHeight:oldTop;
}
function renderRun(run,feedback,revisionStage){
  const card=node('section',undefined,'run-card');
  if(run.workflow==='esp32-sensor-design'){
    const review=node('button','设计审查与实验记录','small-button');
    review.id='open-assurance';
    review.onclick=()=>openAssurance(run);
    card.append(review);
  }
  const heading=node('div',undefined,'run-heading');heading.append(node('i',undefined,'status-dot'+(run.status==='running'?' running':'')),node('span',statusNames[run.status]||run.status),node('small','工作流 '+run.id));card.append(heading);
  const steps=node('div',undefined,'step-list');run.steps.forEach((s,i)=>{const n=node('div',undefined,'step-item'+(i<run.index?' done':i===run.index?' current':''));n.append(node('span',i<run.index?'✓':String(i+1).padStart(2,'0'),'step-index'),node('span',s.title));steps.append(n);});card.append(steps);
  const activity=node('details',undefined,'activity');activity.dataset.key='activity-'+run.id;activity.open=run.status==='running';activity.append(node('summary','运行过程 · '+state.events.length+' 条阶段与工具记录'));
  for(const event of state.events){const row=node('div',undefined,'activity-row');row.append(node('span',time(event.time),'event-time'));const tool=event.data.call?.name;const toolNames={'chips.list':'筛选乐鑫型号','parts.search':'查询器件库','datasheet.fetch':'下载厂商手册','eda.doctor':'检测 EDA 连接','eda.list':'列出 EDA 工程','eda.inspect':'检查 EDA 副本','sources.search':'检索项目资料','files.read':'读取资料','files.write':'保存产物','tasks.run':'运行检查','serial.capture':'采集串口','serial.replay':'回放日志'};row.append(node('span',event.data.summary||((eventNames[event.kind]||event.kind)+(tool?' · '+(toolNames[tool]||tool):event.data.step?' · '+event.data.step:''))));
    if(event.kind==='tool.result'||event.kind==='run.failed'){const details=node('details');details.dataset.key='event-'+event.seq;details.append(node('summary',' 查看结果'),node('pre',pretty(event.data)));row.append(details);}activity.append(row);}
  card.append(activity);
  if(run.workflow==='esp32-sensor-design')window.knowledgeForRun?.(run,card);
  if(run.status==='waiting_approval'&&run.pending){
    const p=run.pending;const box=node('section',undefined,'review-box');box.append(node('h3',p.title||'请确认当前操作'));
    if(p.report)box.append(markdown(p.report));
    if(p.validation?.errors?.length)box.append(node('div','待解决：'+p.validation.errors.join('；'),'review-errors'));
    if(p.call||p.task){const details=node('details');details.append(node('summary','核对具体执行内容'),node('pre',pretty(p.call||p.task)));box.append(details);}
    const controls=node('div',undefined,'review-controls');
    const approve=node('button','确认并继续','small-button primary');approve.disabled=p.validation?.ready_for_review===false||state.busy;approve.onclick=()=>runAction(run,'approve').catch(showError);
    const reject=node('button','拒绝此运行','small-button');reject.onclick=()=>runAction(run,'reject').catch(showError);controls.append(approve,reject);
    if(p.reviews){const select=node('select');select.id='revision-stage';for(const s of run.steps.slice(0,run.index+1).filter(s=>s.design_phase)){const option=node('option',s.title);option.value=s.id;select.append(option);}select.value=revisionStage||p.reviews;
      const input=node('textarea');input.id='review-feedback';input.placeholder='提出修改意见，或选择前序阶段重新设计…';input.value=feedback;
      const revise=node('button','按意见修改','small-button');revise.onclick=()=>runAction(run,'revise',{feedback:input.value,step:select.value,provider:$('#provider').value}).catch(showError);box.append(select,input);controls.append(revise);}
    box.append(controls);card.append(box);
  }
  if(run.status==='ready'){const b=node('button','继续执行','small-button');b.onclick=()=>runAction(run,'advance').catch(showError);card.append(b);}
  if(run.error)card.append(node('p',run.error,'review-errors'));
  if(run.status==='failed'&&run.retryable){
    const retry=node('button','重试当前模型请求','small-button primary');
    retry.disabled=state.busy;
    retry.onclick=()=>runAction(run,'retry').catch(showError);
    card.append(node('p','保留已完成阶段和工具结果。重试会再次调用原模型，可能产生费用。'),retry);
  }
  if(run.workflow==='environment-c1-test'){
    const c=run.results.circuit;
    card.append(node('p','C1 已导入 · 仅用于工程验证，未获正式批准'));
    const details=node('details');
    details.append(node('summary','导入时的待复核事项与资料缺口'),node('pre',[...c.deliverable.blocking_items,...c.validation.errors].join('\n')));
    const draw=node('button','云端绘图 / 原始报告','small-button primary');
    draw.disabled=state.busy;
    draw.onclick=()=>drawProject(run).catch(showError);
    const sources=node('button','核对原厂资料','small-button');
    sources.onclick=()=>checkSources(run).catch(showError);
    const fix=node('button','修订名称 / 复核报告','small-button');
    fix.onclick=()=>drawProject(run,true).catch(showError);
    const review=node('button','电气审查','small-button primary');
    review.onclick=()=>reviewCircuit(run).catch(showError);
    review.disabled=sources.disabled=fix.disabled=state.busy;
    card.append(details,draw,sources,fix,review);
    return card;
  }
  if(run.status==='completed'){card.append(node('p',run.completion_boundary==='approved_for_schematic_only'?'三次审核完成，可进入后续原理图设计。':'本次工作流已完成，产物已按时间归档。'));
    if(run.workflow==='esp32-sensor-design'&&run.results.schematic_review?.human_reviewed){
      const draw=node('button','生成 / 查看原理图','small-button primary');
      draw.disabled=state.busy;
      draw.onclick=()=>drawProject(run).catch(showError);
      const pcb=node('button','PCB 初排 / 布线','small-button');
      pcb.disabled=state.busy;
      pcb.onclick=()=>openPcb(run);
      card.append(draw,pcb);
    }
    const b=node('button','查看输出资料','small-button');b.onclick=()=>openFiles().catch(showError);card.append(b);}
  return card;
}
function openPcb(run){
  if(state.busy||state.run?.id!==run.id||state.project!==run.project)return;
  const form=$('#pcb-form');
  form.reset();
  const compare=$('#pcb-optimize');
  compare.disabled=true;
  $('#pcb-route').onchange=event=>{
    compare.disabled=!event.target.checked;
    if(compare.disabled)compare.checked=false;
  };
  $('#pcb-version').textContent=run.project+' · 审核版本 '+run.revision;
  $('#pcb-error').textContent='';
  form.onsubmit=event=>{
    event.preventDefault();
    let board;
    try{
      board=JSON.parse($('#pcb-options').value.trim()||'{}');
      if(!board||Array.isArray(board)||typeof board!=='object'||Object.keys(board).some(k=>!['fixed','near','keepouts','memory_clock','top_signals','power_top'].includes(k)))throw Error();
    }catch{
      $('#pcb-error').textContent='请填写有效的 JSON 对象，仅可包含 fixed、near、keepouts、memory_clock、top_signals 和 power_top。';return;
    }
    board.width_mm=$('#pcb-width').valueAsNumber;
    board.height_mm=$('#pcb-height').valueAsNumber;
    const route=$('#pcb-route').checked;
    if(route&&board.keepouts?.length){$('#pcb-error').textContent='含摆件禁区时只能初排。';return;}
    $('#pcb-dialog').close();
    placeBoard(run,board,route,route&&compare.checked).catch(showError);
  };
  modal('pcb-dialog');
}
function showComparison(r){
  const body=$('#document-body');
  const best=r.candidates.find(c=>c.profile===r.winner);
  $('#document-title').textContent='PCB 自动比较 · 未放行';
  body.replaceChildren(node('h3',best?'优先复核 · '+best.label:'可比方案不足，未推荐'),
    node('p','最差时钟地铜覆盖 45 分，时钟总长 25 分，电源最窄线宽和过孔数各 15 分。'));
  function download(file,label){
    const b=node('button',label,'small-button');
    b.onclick=()=>downloadFile({path:r.directory+'/'+file,name:file.split('/').pop()}).catch(showError);
    return b;
  }
  body.append(download('comparison.md','下载对比报告'),download('optimize-report.json','下载评分数据'));
  const gallery=node('div',undefined,'compare-gallery');
  const dialog=$('#document-dialog'),urls=[];
  dialog.addEventListener('close',()=>urls.forEach(url=>URL.revokeObjectURL(url)),{once:true});
  body.append(node('p','绿色为底层地铜，黄色为顶层关键时钟，红色为未覆盖采样点。'),gallery);
  for(const c of r.candidates){
    if(c.clocks?.length){
      const figure=node('figure'),image=node('img');
      image.alt=c.label+'地铜覆盖图';
      const caption=node('figcaption',c.label+' · '+(c.score==null?'未参评':c.score+' 分'));
      figure.append(image,caption);gallery.append(figure);
      const path=r.directory+'/'+c.profile+'/return-path.svg';
      fetch(projectURL('download')+'?path='+encodeURIComponent(path),{headers:{'X-Forge-Token':token}})
        .then(async response=>{
          if(!response.ok)throw Error();
          const bytes=await response.arrayBuffer();
          if(!dialog.open||!gallery.isConnected)return;
          const url=URL.createObjectURL(new Blob([bytes],{type:'image/svg+xml'}));
          urls.push(url);image.src=url;
        }).catch(()=>{caption.textContent+=' · 预览不可用';});
    }
    body.append(node('h3',c.label+' · '+(c.score==null?'未参评':c.score+' 分')));
    if(c.rejected.length)body.append(node('p',c.rejected.join('、')));
    if(c.coverage==null)continue;
    body.append(node('p','飞线 '+c.ratlines+' · DRC '+c.violations+' · 地铜覆盖 '+(100*c.coverage).toFixed(2)+'% · 时钟 '+c.clock+' mm · 电源 '+c.power+' mil · 过孔 '+c.vias));
    if(c.focus.length)body.append(node('p','单网调整 '+c.focus.join('、')));
    if(c.blockers.length)body.append(node('p','待复核 '+c.blockers.join('、')));
    for(const [file,label] of [['preflight.md','预审'],['routing.svg','走线图'],['route-report.json','工程路径与检查记录']]){
      body.append(download(c.profile+'/'+file,label));
    }
    if(c.clocks.length)body.append(download(c.profile+'/return-path.svg','地铜覆盖图'));
  }
  modal('document-dialog');
}
async function placeBoard(run,board,route,optimize){
  if(state.busy||state.run?.id!==run.id||state.project!==run.project||state.run.revision!==run.revision)return;
  clearError();setBusy(true,optimize?'正在逐组布线、重开并比较，请勿关闭嘉立创…':route?'正在独立工程中初排、布线和复查，请勿关闭嘉立创…':'正在创建独立工程，重开 PCB 核对布局，请勿关闭嘉立创…');
  try{
    const r=await api('/api/runs/'+run.id+(optimize?'/optimize':route?'/route':'/pcb'),{project:run.project,revision:run.revision,board});
    if(state.project!==run.project||state.run?.id!==run.id)return;
    if(optimize)return showComparison(r);
    const response=await fetch(projectURL('download')+'?path='+encodeURIComponent(r.directory+(route?'/routing.svg':'/board.svg')),{headers:{'X-Forge-Token':token}});
    if(!response.ok)throw new Error('请在项目中查看 '+r.directory);
    const image=node('img');image.alt=route?'回读走线示意 · 红色顶层，蓝色底层，铺铜隐藏':'按回读焊盘和封装包络绘制的布局示意';
    const url=URL.createObjectURL(new Blob([await response.arrayBuffer()],{type:'image/svg+xml'}));
    image.src=url;image.className='board-preview';
    $('#document-dialog').addEventListener('close',()=>URL.revokeObjectURL(url),{once:true});
    $('#document-title').textContent=route?'自动布线存档 · 禁止投板':'PCB 初排存档 · 未布线，禁止投板';
    const body=$('#document-body');
    body.replaceChildren(node('p',board.width_mm+' × '+board.height_mm+' mm · 重开核对 '+r.components+' 个器件、'+r.pads+' 个焊盘 · 飞线 '+(r.ratlines??'未知')),
      node('p','PCB DRC '+r.drc+' · '+(r.violations??'未知')+' 条记录 '+JSON.stringify(r.rules)),
      node('p','源文件格式'+(r.format_ok?'通过':'未通过')+' · '+JSON.stringify(r.format_summary.byCode||{})),
      node('p',r.manifest),image,node('p',image.alt));
    const files=['board.svg','board.json','placement.json'];
    if(route){
      body.prepend(node('p',r.segments+' 段走线 · '+r.vias+' 个过孔 · '+r.fills+' 个铺铜区域 · '+(r.routed?'布线检查通过':'布线检查未通过')));
      const labels={connected:'飞线',drc:'规则',ground_planes:'铺地',clock_top:'时钟层',traces:'走线',persisted:'落盘',original_vias:'原过孔网络'};
      body.append(node('p',Object.entries(r.checks).map(([k,v])=>(labels[k]||k)+(v?' ✓':' ×')).join(' · ')));
      if(r.preflight){
        const q=r.preflight;
        body.append(node('h3','生产前预审 · 未放行'),
          node('p','电源最窄 '+(q.metrics.power_mil.minimum??'未测')+' mil · 线与过孔距板边最小 '+q.metrics.edge_mil.minimum+' mil'));
        for(const [name,row] of Object.entries(q.plane.nets)){
          body.append(node('p',name+' · 底层地铜未覆盖 '+row.uncovered+' / '+row.samples+' 个采样点'));
        }
        if(q.plane.error)body.append(node('p','地铜检查未完成，'+q.plane.error));
        const reviewNames={...labels,source_format:'源文件格式',dfm_screen:'几何初筛',power_evidence:'电源走线',power_top:'电源换层',memory_clock_declared:'存储器时钟声明',critical_top:'关键线换层',plane_samples:'时钟下方地铜'};
        body.append(node('p','待复核 '+(q.blockers.map(k=>reviewNames[k]||k).join('、')||'人工签核')));
        if(q.plane.scale)files.push('return-path.svg');
        files.push('preflight.md','preflight.json','ground-regions.json');
      }else body.append(node('p','旧存档缺少生产前预审数据，未放行。'));
      files.push('routing.svg','route-report.json','route-drc.json','route-format.json','format-audit.json','net-lengths.json','routing-settings.json','routed-pads.json','copper.json');
    }else files.push('pcb-report.json','pcb-pads.json','pcb-drc.json','pcb-format.json');
    for(const file of files){
      const b=node('button','下载 '+file,'small-button');
      b.onclick=()=>downloadFile({path:r.directory+'/'+file,name:file}).catch(showError);body.append(b);
    }
    modal('document-dialog');
  }finally{setBusy(false);await refreshConversation(true);}
}
async function reviewCircuit(run){
  if(state.busy||run.id!==state.run?.id||run.project!==state.project)return;
  clearError();setBusy(true,'核对本机设计、资料与归档网表…');
  try{
    const r=await api('/api/runs/'+run.id+'/electrical',{project:run.project,revision:run.revision});
    if(state.project!==run.project||state.run?.id!==run.id)return;
    const body=$('#document-body'),m=r.metrics;
    $('#document-title').textContent='C1 电气审查 · 未批准投产';
    body.replaceChildren(node('p',r.netlist+' · '+r.counts.block+' 项异常 · '+r.counts.review+' 项待复核 · '+r.counts.matched+' 项符合草案'));
    body.append(node('p','按 85% 效率估算，输入 5 V / 4.5 V 时为 '+m.input_ma_at_5v+' / '+m.input_ma_at_4v5+' mA，转换损耗 '+m.converter_loss_w+' W，低压时 F1 标称余量 '+m.fuse_headroom_ma+' mA。'),
      node('p','输入电容上偏差值 '+m.cin_upper_uf+' µF · L2 压降 '+m.l2_drop_mv+' mV · EN 时间常数 '+m.en_tau_ms+' ms · 晶体负载 '+m.crystal_load_pf+' pF（假设寄生 3 pF）。以上均为估算。'));
    const matched=node('details');matched.append(node('summary','查看符合草案的项目'));
    for(const status of ['block','review','matched']){
      for(const item of r.checks.filter(x=>x.status===status)){
        const line=node('p',item.name+' · '+item.note,status==='block'?'review-errors':'');
        (status==='matched'?matched:body).append(line);
      }
    }
    const download=node('button','下载电气审查 JSON','small-button');
    download.onclick=()=>downloadFile({path:r.path,name:'electrical.json'}).catch(showError);
    body.append(matched,node('p','缺原厂资料 '+r.missing_refs.length+' 个位号 · '+r.missing_refs.join('、')),download);
    modal('document-dialog');
  }finally{setBusy(false);await refreshConversation(true);}
}
function showSources(body,r){
  if(r.electrical){
    const counts=r.electrical.counts;
    body.append(node('p','自动电气审查 · '+counts.block+' 项异常 · '+counts.review+' 项待复核。点击工作台“电气审查”查看明细。'));
  }
  body.append(node('p','补充资料后仍有 '+r.missing_refs+' 个位号缺少原厂引用，正式审核保持待处理。'));
  for(const part of r.added)body.append(node('p',part.refs.join('、')+' · '+part.mpn+' · '+Object.values(part.specs).join(' / ')));
  const pending=node('details');
  pending.append(node('summary','查看未覆盖料号'));
  for(const part of r.pending)pending.append(node('p',part.refs.join('、')+' · '+part.mpn+' · '+part.reason));
  const file=node('button','下载补充草案及校验结果','small-button');
  file.onclick=()=>downloadFile({path:r.directory+'/supplemented.json',name:'supplemented.json'}).catch(showError);
  body.append(pending,file);
}
async function checkSources(run){
  if(state.busy||run.id!==state.run?.id||run.project!==state.project)return;
  if(!confirm('向三星和国巨查询支持的电容型号，将原始资料和摘录归档到本项目。继续吗？'))return;
  clearError();setBusy(true,'正在核对原厂规格…');
  try{
    const r=await api('/api/runs/'+run.id+'/supplement',{project:run.project,revision:run.revision});
    if(state.project!==run.project||state.run?.id!==run.id)return;
    $('#document-title').textContent='C1 · 厂商资料核对';
    const body=$('#document-body');body.replaceChildren();showSources(body,r);
    modal('document-dialog');
  }finally{setBusy(false);await refreshConversation(true);}
}
async function drawProject(run,refine=false){
  if(state.busy||run.id!==state.run?.id||run.project!==state.project)return;
  const cloud=run.workflow==='environment-c1-test';
  if(refine&&!confirm('首次复核会查询尚未归档的三星和国巨电容资料，在本次嘉立创个人云端测试工程内恢复最多 8 个器件的库名称模板，保存后独立复读。已有修订报告只读。继续吗？'))return;
  if(!refine&&!confirm(cloud?'首次运行将把器件、参数和连接关系写入嘉立创个人云端独立测试工程，保存后重新打开并核对网表。已有报告只读。继续吗？':'检查版本 '+run.revision+' 的批准记录并向嘉立创库查询料号。首次执行将新建工程并运行规则检查。若连续三次核实本次写入的网名错误，最多重建 8 根本次生成的导线一次。已有结果仅显示存档。继续吗？'))return;
  clearError();setBusy(true,'正在核对器件并生成原理图，请勿关闭客户端…');
  try{
    const r=await api('/api/runs/'+run.id+(refine?'/refine':'/draw'),{project:run.project,revision:run.revision,cloud});
    if(state.project!==run.project||state.run?.id!==run.id)return;
    const response=await fetch(projectURL('download')+'?path='+encodeURIComponent(r.directory+'/preview.png'),{headers:{'X-Forge-Token':token}});
    if(!response.ok)throw new Error('预览读取失败，请查看项目内的绘图报告');
    const image=node('img');image.alt='嘉立创 EDA 原理图预览';image.width=760;
    const url=URL.createObjectURL(await response.blob());image.src=url;
    $('#document-dialog').addEventListener('close',()=>URL.revokeObjectURL(url),{once:true});
    const drc=r.drc;
    const incomplete=r.overlap&&(r.overlap.collisions||r.overlap.unchecked||r.overlap.checked!==r.components);
    const preview=node('div',undefined,'sheet-preview');
    const zoom=node('button','放大查看','small-button');
    zoom.onclick=()=>{
      const large=preview.classList.toggle('is-large');
      zoom.textContent=large?'适应宽度':'放大查看';
      zoom.setAttribute('aria-pressed',String(large));
    };
    preview.append(image);
    const issues=drc?.status==='unavailable'||!drc?'规则检查未完成':('原理图 DRC · '+drc.errors+' 个错误 · '+drc.warnings+' 条警告');
    $('#document-title').textContent=!r.matched?'原理图 · 网表不一致，请勿使用':!incomplete&&drc?.status==='clean'?'原理图 · 网表一致，待人工复核':'原理图 · 网表一致，规则检查待处理';
    const body=$('#document-body');
    body.replaceChildren(node('p',r.components+' 个元件 · '+r.pins+' 个引脚 · '+r.nets+' 个网络 · '+issues),zoom,preview,
      node('p','EDA 工程 '+r.manifest),node('p','项目内报告 '+r.directory));
    if(r.layout){
      const l=r.layout;
      body.append(node('p',l.frames?l.frames+' 个功能区 · '+l.labels+' 条参数标注 · '+l.flags+' 个电源与地符号 · '+l.links+' 段母线 · '+l.traces+' 条同网直连':'功能区无法放入单页，已采用紧凑布局。'));
    }
    if(r.overlap)body.append(node('p',(refine?'修订前':'')+'器件边界检查 · 已查 '+r.overlap.checked+' 个 · 重叠 '+r.overlap.collisions+' 对 · 未查 '+r.overlap.unchecked+' 个'));
    if(r.repair_count)body.append(node('p','尝试重建 '+r.repair_count+' 根导线，详见 verification.json。'));
    if(drc?.reason)body.append(node('p',drc.reason));
    if(drc?.rules)for(const [rule,count] of Object.entries(drc.rules))body.append(node('p',rule+' × '+count));
    if(!r.matched||drc?.status==='review')body.append(node('p','请查看差异与规则明细。设计有误时回退对应阶段，修订并重新审核。'));
    if(r.format_summary?.warning)body.append(node('p','源文件检查有 '+r.format_summary.warning+' 条警告，详见 format.json。'));
    if(r.errors.length)body.append(node('pre',r.errors.join('\n')));
    if(r.cloud){
      if(!refine&&r.recovery)body.append(node("p",r.recovery));
      body.append(node('p','个人云端测试 · 重开工程网表'+(r.reopened.matched?'一致':'不一致')+' · 未运行本地源文件格式检查'));
      if(r.reopened.errors.length)body.append(node('pre',r.reopened.errors.join('\n')));
    }
    if(refine){
      $('#document-title').textContent=r.verified?'名称修订 · 独立复读与 DRC 通过':'名称修订 · 仍需检查';
      body.append(node('p',r.only_names_changed?'网表仅名称发生变化':'网表出现预期之外的差异'));
      for(const c of r.changes)body.append(node('p',c.ref+' · '+c.before+' → '+c.after));
      showSources(body,{...r.sources,directory:r.directory,electrical:r.electrical});
    }
    const files=refine?['report.json','changes.json','before-drc.json','drc.json','reopened.json','preview.png']:
      ['netlist.json','comparison.json',r.cloud?'reopened.json':'format.json','preview.png'];
    if(!refine&&r.layout)files.push('sheet.json','layout.json','overlap.json');
    if(!refine&&drc)files.push('verification.json','drc.json');
    if(!refine&&r.repair_count)files.push('before-repair.json');
    for(const file of files){
      const b=node('button','下载 '+file,'small-button');
      b.onclick=()=>downloadFile({path:r.directory+'/'+file,name:file}).catch(showError);body.append(b);
    }
    modal('document-dialog');
  }finally{setBusy(false);await refreshConversation(true);}
}
async function runAction(run,action,body={}){
  clearError();
  if(run.id!==state.run?.id||run.project!==state.project||run.updated_at!==state.run.updated_at)
    throw new Error('运行已变化，请重新核对当前方案');
  await api('/api/runs/'+run.id+'/'+action,{...body,project:run.project});
  await refreshConversation(true);
  await Promise.all([refreshAttachments(),loadDesign()]);
}
async function send(command){
  const text=typeof command==='string'?command:$('#chat-input').value.trim();if(!text||state.busy)return;
  if(!state.conversation)await newConversation();
  if(text.includes('[[kb:')&&!confirm('将所选历史摘要和出处随需求发送给本次设计使用的模型，可能包含其他项目的器件和电路信息。确认继续？'))return;
  window.resetKnowledgeHint?.();
  if(text.startsWith('/code ')){await generateCodeDraft(text.slice(6));$('#chat-input').value='';return;}
  const project=state.project,session=state.conversation.id;
  if(typeof command!=='string')$('#chat-input').value='';
  clearError();setBusy(true,text.startsWith('/eda ')?'正在检查嘉立创 EDA…':text.startsWith('/parts ')?'正在回查嘉立创器件…':text.startsWith('/datasheet ')?'正在下载并索引厂商手册…':undefined);
  const request=api('/api/chat',{project,session_id:session,text,provider:$('#provider').value,workflow:$('#workflow').value});request.catch(()=>{});
  try{
    await new Promise(resolve=>setTimeout(resolve,60));await refreshConversation(true);
    const result=await request;
    if(state.project===project&&state.conversation?.id===session&&result.project!==project){await refreshProjects();await selectProject(result.project);await selectConversation(result.session_id);}
    if(state.project===project&&state.conversation?.id===session){if(result.provider)$('#provider').value=result.provider;if(result.workflow)$('#workflow').value=result.workflow;await refreshConversation(true);await refreshAttachments();}
    await refreshProjects();state.conversations=await api(projectURL('conversations'));renderProjects();
  }catch(error){showError(error);}finally{setBusy(false);await refreshConversation();await loadDesign();}
}
async function loadEdaProjects(){
  const project=state.project, select=$('#eda-path');
  select.replaceChildren();
  $('#eda-inspect').disabled=true;
  $('#eda-location').textContent=(currentProject()?.path||'')+'/hardware/eda/';
  try{
    const paths=await api(projectURL('eda-projects'));
    if(state.project!==project)return;
    for(const path of paths)select.add(new Option(path,path));
    if(!paths.length)select.add(new Option('尚无工程，请将工程放入下方目录',''));
    $('#eda-inspect').disabled=!paths.length;
  }catch(error){$('#eda-location').textContent=error.message;}
}
$('#eda-open').onclick=()=>{if(!state.busy){modal('eda-dialog');loadEdaProjects();}};
$('#chips-list').onclick=()=>{$('#eda-dialog').close();send('/chips').catch(showError);};
for(const [id,cmd] of [['parts-search','/parts'],['manual-fetch','/datasheet']]){
  $('#'+id).onclick=()=>{
    const query=$('#parts-query').value.trim();
    if(!query){$('#parts-query').focus();return;}
    $('#eda-dialog').close();
    send(cmd+' '+query).catch(showError);
  };
}
$('#eda-refresh').onclick=loadEdaProjects;
$('#eda-folder').onclick=()=>api(projectURL('open-folder'),{area:'eda'}).catch(error=>{$('#eda-location').textContent=error.message;});
$('#eda-doctor').onclick=()=>{$('#eda-dialog').close();send('/eda doctor').catch(showError);};
$('#eda-inspect').onclick=()=>{$('#eda-dialog').close();send('/eda inspect '+$('#eda-path').value).catch(showError);};
$('#chat-send').onclick=send;
$('#chat-input').onkeydown=e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)){e.preventDefault();send();}};
for(const b of document.querySelectorAll('[data-prompt]'))b.onclick=()=>{$('#chat-input').value=b.dataset.prompt;$('#chat-input').focus();};
$('#new-project').onclick=()=>{modal('project-dialog');$('#project-name').focus();};
$('#new-chat').onclick=()=>newConversation().catch(showError);
$('#refresh-projects').onclick=()=>refreshProjects().catch(showError);
$('#project-form').onsubmit=async e=>{e.preventDefault();try{const p=await api('/api/projects',{title:$('#project-name').value});$('#project-dialog').close();$('#project-name').value='';await refreshProjects();await selectProject(p.id);}catch(error){showError(error);}};
$('#import-trial').onclick=async()=>{
  if(state.busy||!state.project)return;
  const project=state.project;
  clearError();setBusy(true,'校验环境监测设计和来源文件…');
  try{
    const r=await api(projectURL('import-design'),{});
    if(project!==state.project)return;
    state.conversations=await api(projectURL('conversations'));
    await selectConversation(r.id);
  }catch(error){showError(error);}
  finally{setBusy(false);}
};
$('#open-folder').onclick=()=>api(projectURL('open-folder'),{session_id:state.conversation?.id}).catch(showError);

async function loadSettings(){state.settings=await api('/api/settings');const select=$('#settings-provider');const value=select.value;select.replaceChildren();for(const s of state.settings.filter(s=>s.id!=='mock')){const o=node('option',s.id);o.value=s.id;select.append(o);}if(value)select.value=value;showSettings();}
function showSettings(){const s=state.settings.find(s=>s.id===$('#settings-provider').value);if(!s)return;$('#settings-model').value=s.model;$('#settings-url').value=s.base_url;$('#settings-key').value='';$('#settings-note').textContent=s.needs_key?(s.key_ready?'密钥已配置':'密钥仅用于本次会话，或保存到系统凭据库'):'本地模型无需密钥';}
$('#settings-open').onclick=()=>{loadSettings().then(()=>modal('settings-dialog')).catch(showError);};$('#settings-provider').onchange=showSettings;
$('#settings-save').onclick=async()=>{try{const provider=$('#settings-provider').value;await api('/api/settings',{provider,model:$('#settings-model').value,base_url:$('#settings-url').value,api_key:$('#settings-key').value||undefined,remember:$('#settings-remember').checked});$('#settings-key').value='';await loadSettings();await loadConfig();$('#provider').value=provider;$('#settings-note').textContent='配置已保存';}catch(error){$('#settings-note').textContent=error.message;}};
async function refreshAttachments(){if(!state.conversation)return;state.files=await api(projectURL('files')+'?session='+state.conversation.id);const row=$('#attachments');row.replaceChildren();for(const f of state.files.filter(f=>f.path.includes('/uploads/')&&!f.name.includes('.part')).slice(0,4)){const b=node('button','▤ '+f.name.replace(/^\d{8}-\d{6}-\d+_[a-f0-9]+_/,''),'attachment');b.title=f.path;b.onclick=()=>previewFile(f).catch(showError);row.append(b);}if($('#files-dialog').open)renderFiles();}
$('#upload-open').onclick=()=>modal('upload-dialog');
$('#upload-submit').onclick=async()=>{
  const files=[...$('#upload-files').files];if(!files.length){$('#upload-state').textContent='请先选择文件';return;}
  $('#upload-submit').disabled=true;clearError();const uploadProject=state.project,uploadSession=state.conversation.id;
  try{for(const file of files){if(file.size>15*1024*1024)throw new Error('单个文件最多 15MB');$('#upload-state').textContent='正在保存 '+file.name;
      const content=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result).split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file);});
      const source=$('#upload-url').value?{url:$('#upload-url').value,kind:$('#upload-kind').value,locator:$('#upload-locator').value}:null;
      const result=await api('/api/projects/'+uploadProject+'/upload',{session_id:uploadSession,name:file.name,content,source});$('#upload-state').textContent=result.note;}
    $('#upload-files').value='';await refreshAttachments();$('#upload-dialog').close();
  }catch(error){$('#upload-state').textContent=error.message;}finally{$('#upload-submit').disabled=false;}
};
async function openFiles(){await refreshAttachments();$('#conversation-folder').textContent=(currentProject()?.path||'')+'/'+(state.conversation?.directory||'');renderFiles();modal('files-dialog');}
$('#files-open').onclick=()=>openFiles().catch(showError);
for(const b of document.querySelectorAll('[data-file-area]'))b.onclick=()=>{state.fileArea=b.dataset.fileArea;document.querySelectorAll('[data-file-area]').forEach(n=>n.classList.toggle('active',n===b));renderFiles();};
function renderFiles(){const list=$('#file-list');list.replaceChildren();const files=state.files.filter(f=>state.fileArea==='all'||f.path.includes('/'+state.fileArea+'/'));for(const f of files){const row=node('div',undefined,'file-row');const info=node('div',undefined,'file-info');info.append(node('b',f.name),node('small',date(f.modified_at)+' · '+(f.size/1024).toFixed(1)+' KB · '+f.path.split('/').at(-2)));info.onclick=()=>previewFile(f).catch(showError);const download=node('button','下载');download.onclick=()=>downloadFile(f).catch(showError);row.append(node('span','▤'),info,download);list.append(row);}if(!files.length)list.append(node('p','这里还没有文件。','empty-note'));}
async function previewFile(file){const data=await api(projectURL('file')+'?path='+encodeURIComponent(file.path));$('#document-title').textContent=file.name;$('#document-body').replaceChildren(markdown(data.content));modal('document-dialog');}
async function downloadFile(file){const response=await fetch(projectURL('download')+'?path='+encodeURIComponent(file.path),{headers:{'X-Forge-Token':token}});if(!response.ok)throw new Error((await response.json()).error);const url=URL.createObjectURL(await response.blob());const a=node('a');a.href=url;a.download=file.name;a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);}

function cacheCode(){if(state.code&&state.project){state.code.code=$('#code-editor').value;state.codeCache.set(state.project+':'+state.code.path,{...state.code});}}
async function loadCode(path){
  const project=state.project;if(!project)return;
  const data=await api('/api/projects/'+project+'/code'+(path?'?path='+encodeURIComponent(path):''));if(project!==state.project)return;
  const cached=state.codeCache.get(project+':'+data.path);state.code=cached?.dirty?cached:{...data,dirty:false};
  const select=$('#code-path');select.replaceChildren();for(const f of data.files){const o=node('option',f.replace(/^firmware\//,''));o.value=f;select.append(o);}select.value=data.path;
  $('#code-editor').value=state.code.code;updateCodeState();updateLineNumbers();const period=bench.useCodeTiming(state.code.code);setPeriodOption(period);
}
function updateCodeState(){$('#code-state').textContent=state.code?.dirty?'● 未保存':'已保存';$('#code-state').classList.toggle('dirty',Boolean(state.code?.dirty));}
function updateLineNumbers(){const e=$('#code-editor');const count=e.value.split('\n').length;$('#line-numbers').textContent=Array.from({length:count},(_,i)=>i+1).join('\n');$('#line-numbers').scrollTop=e.scrollTop;$('#code-lines').textContent=count+' 行';const before=e.value.slice(0,e.selectionStart).split('\n');$('#code-position').textContent='Ln '+before.length+', Col '+(before.at(-1).length+1);}
$('#code-editor').oninput=()=>{if(state.code){state.code.code=$('#code-editor').value;state.code.dirty=true;cacheCode();updateCodeState();}updateLineNumbers();};
$('#code-editor').onscroll=()=>{$('#line-numbers').scrollTop=$('#code-editor').scrollTop;};$('#code-editor').onclick=updateLineNumbers;$('#code-editor').onkeyup=updateLineNumbers;
$('#code-editor').onkeydown=e=>{if(e.key==='Tab'){e.preventDefault();const start=e.target.selectionStart,end=e.target.selectionEnd;e.target.setRangeText('    ',start,end,'end');e.target.dispatchEvent(new Event('input'));}if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'){e.preventDefault();saveCode().catch(showError);}};
$('#code-path').onchange=()=>{cacheCode();loadCode($('#code-path').value).catch(showError);};
$('#code-reload').onclick=()=>loadCode(state.code?.path).catch(showError);
async function saveCode(){if(!state.code)return;clearError();const project=state.project,path=state.code.path;const data=await api(projectURL('code'),{session_id:state.conversation.id,path:state.code.path,code:$('#code-editor').value,base_sha256:state.code.sha256});if(project!==state.project||path!==state.code?.path)return;state.code={...data,dirty:false};state.codeCache.set(state.project+':'+data.path,state.code);updateCodeState();const period=bench.useCodeTiming(data.code);setPeriodOption(period);await refreshAttachments();}
$('#code-save').onclick=()=>saveCode().catch(showError);
$('#code-ai-open').onclick=()=>modal('code-ai-dialog');
function renderPatch(el,diff){
  el.replaceChildren();
  for(const line of diff.split('\n')){
    const cls=line.startsWith('+')?'add':line.startsWith('-')?'remove':'';
    el.append(node('span',line,cls));
  }
}
async function generateCodeDraft(instruction){
  if(!instruction.trim()||!state.code||state.busy)return;
  setBusy(true,'AI 正在生成固件修改草稿…');clearError();
  try{
    const project=state.project,session_id=state.conversation.id,code=state.code,base=$('#code-editor').value;
    const valid=()=>project===state.project&&session_id===state.conversation?.id&&code===state.code&&base===$('#code-editor').value;
    const result=await api(projectURL('code-draft'),{session_id,path:code.path,code:base,instruction,provider:$('#provider').value});
    if(!valid())throw Error('编辑内容或会话已变化，草稿仅归档。');
    $('#code-ai-dialog').close();
    $('#draft-summary').textContent=result.summary;
    renderPatch($('#draft-diff'),result.diff||'没有可见的行差异');
    $('#draft-accept').disabled=!result.diff;
    $('#draft-accept').onclick=()=>{
      $('#draft-preview').close();
      if(!valid())return showError(Error('内容已变化，请重新生成草稿。'));
      $('#code-editor').value=result.code;
      $('#code-editor').dispatchEvent(new Event('input'));
      $('#code-instruction').value='';
    };
    modal('draft-preview');await refreshAttachments();
  }finally{setBusy(false);}
}
$('#code-ai-submit').onclick=()=>generateCodeDraft($('#code-instruction').value).catch(showError);

function logFor(map){return map.get(state.project)||'';}
function appendLog(map,text){map.set(state.project,(logFor(map)+text).slice(-100000));renderTerminal();}
function renderTerminal(){const serial=state.terminalTab==='serial';$('#terminal-tab').classList.toggle('active',!serial);$('#serial-tab').classList.toggle('active',serial);$('#serial-toolbar').hidden=!serial;$('#bench-strip').hidden=!serial||!state.serialConnected;$('#terminal-input').placeholder=serial?'发送 UTF-8 文本到所选串口…':'在项目目录运行命令…';$('#terminal-prompt').textContent=serial?'TX':'❯';const output=$('#terminal-output');const bottom=output.scrollHeight-output.scrollTop-output.clientHeight<80;output.textContent=serial?logFor(state.serialLogs):logFor(state.terminalLogs)||'终端就绪。每条命令从项目目录执行，支持停止与日志归档。\n';if(bottom)output.scrollTop=output.scrollHeight;const job=state.terminalJobs.get(state.project);$('#terminal-stop').hidden=serial||!job||job.done;}
$('#terminal-tab').onclick=()=>{state.terminalTab='terminal';renderTerminal();};$('#serial-tab').onclick=()=>{state.terminalTab='serial';renderTerminal();};
$('#terminal-toggle').onclick=()=>{$('.terminal-panel').classList.toggle('collapsed');};$('#terminal-clear').onclick=()=>{(state.terminalTab==='serial'?state.serialLogs:state.terminalLogs).set(state.project,'');renderTerminal();};
async function executeTerminal(){const input=$('#terminal-input');const command=input.value;if(!command.trim())return;input.value='';clearError();if(state.terminalTab==='serial'){await sendSerial(command);return;}if(command.trim()==='clear'){state.terminalLogs.set(state.project,'');renderTerminal();return;}appendLog(state.terminalLogs,'\n❯ '+command+'\n');const project=state.project;const job=await api(projectURL('terminal'),{session_id:state.conversation.id,command});state.terminalJobs.set(project,{id:job.id,cursor:0,done:false});await pollTerminal();renderTerminal();}
$('#terminal-input').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();executeTerminal().catch(showError);}};$('#terminal-run').onclick=()=>executeTerminal().catch(showError);
$('#terminal-stop').onclick=()=>{const job=state.terminalJobs.get(state.project);if(job)api('/api/terminal/'+job.id+'/stop',{}).catch(showError);};
async function pollTerminal(){const job=state.terminalJobs.get(state.project);if(!job||job.done)return;const project=state.project;const cursor=job.cursor;const result=await api('/api/terminal/'+job.id+'?after='+cursor);if(job.done||job.cursor!==cursor)return;job.cursor=result.cursor;const text=(state.terminalLogs.get(project)||'')+result.output;if(result.status!=='running'){job.done=true;state.terminalLogs.set(project,text+'\n[任务 '+result.status+' · 退出码 '+result.exit_code+']\n');if(job.idf)idfCompleted(project,result);refreshAttachments().catch(showError);}else state.terminalLogs.set(project,text);if(project===state.project)renderTerminal();}
async function refreshPorts(){const result=await api('/api/serial/ports');const select=$('#serial-port'),old=select.value;select.replaceChildren();const virtual=node('option','SIM0 · 模拟串口');virtual.value='SIM0';select.append(virtual);for(const port of result.ports){const o=node('option',port.device+' · '+port.description);o.value=port.device;select.append(o);}if([...select.options].some(o=>o.value===old))select.value=old;select.title=result.available?'系统实际串口；打开端口可能触发设备复位':result.message;}
$('#serial-refresh').onclick=()=>refreshPorts().catch(showError);
$('#serial-connect').onclick=async()=>{try{const port=$('#serial-port').value;if(port==='SIM0'){state.virtualConnected=!state.virtualConnected;$('#serial-connect').textContent=state.virtualConnected?'断开':'连接';$('#serial-note').textContent=state.virtualConnected?'已连接模拟端口':'未连接';if(state.virtualConnected)appendLog(state.serialLogs,'[SIM0 已连接，点击右侧运行开始接收]\n');}else if(state.serialConnected){await api(projectURL('serial'),{action:'disconnect'});state.serialConnected=false;$('#serial-port').disabled=false;$('#serial-connect').textContent='连接';$('#serial-note').textContent='未连接';}else{await api(projectURL('serial'),{action:'connect',session_id:state.conversation.id,port,baud:Number($('#serial-baud').value)});state.serialConnected=true;$('#serial-port').disabled=true;state.serialCursor.set(state.project,0);$('#serial-connect').textContent='断开';$('#serial-note').textContent='已连接 '+port;}state.terminalTab='serial';renderTerminal();}catch(error){showError(error);}};
$('#serial-port').onchange=()=>{if(state.serialConnected){$('#serial-note').textContent='已有实物串口连接，请先断开';}else{$('#serial-connect').textContent=$('#serial-port').value==='SIM0'&&state.virtualConnected?'断开':'连接';$('#serial-note').textContent=$('#serial-port').value==='SIM0'&&state.virtualConnected?'已连接模拟端口':'未连接';}};
async function sendSerial(text){if($('#serial-port').value==='SIM0'){if(!state.virtualConnected)throw new Error('请先连接 SIM0');appendLog(state.serialLogs,'[SIM TX] '+text+'\n');try{const command=JSON.parse(text);appendLog(state.serialLogs,'[SIM RX] '+JSON.stringify({version:1,type:'ack',seq:Math.floor(bench.elapsed/1000)+1,timestamp_ms:Math.round(bench.elapsed),payload:{reply_to:command.seq??null,simulated:true}})+'\n');}catch(_){appendLog(state.serialLogs,'[SIM RX] '+text+'\n');}}else await api(projectURL('serial'),{action:'send',text:text+'\n'});}
const idfBuilds=new Map(),lastConnections=new Map();
let sdkInfo=null;
let activePlan=null;
const verdicts=new Map();
const peripheralAPI=(action,data={})=>api(projectURL('peripherals'),{action,session_id:state.conversation.id,...data});
function planCurrent(){
  return activePlan&&activePlan.session===state.conversation?.id&&activePlan.project===state.project;
}
async function openPeripherals(){
  const session=state.conversation.id,project=state.project;
  const plan=await peripheralAPI('plan');
  if(session!==state.conversation?.id||project!==state.project)return;
  activePlan={...plan,project,session};
  const msg=$('#peripheral-message'),container=$('#peripheral-rows');
  container.replaceChildren();msg.textContent='';
  const connection=lastConnections.get(project);
  const key=JSON.stringify([session,plan.token,connection]);
  const records=verdicts.get(key)||plan.rows.map(()=>({status:'待验',note:''}));
  verdicts.set(key,records);
  $('#peripheral-summary').textContent=plan.target+' · 版本 '+plan.revision+' · '+plan.rows.length+' 个外设 · '+(state.serialConnected?$('#serial-port').value:'未连接，请先编译下载外设固件');
  const perform=async fn=>{
    msg.textContent='';
    try{
      if(!planCurrent())throw Error('请重新打开当前设计的验收清单');
      await fn();
    }catch(error){msg.textContent=error.message;}
  };
  for(const row of plan.rows){
    const record=records[row.slot],card=node('section');
    const title=node('strong',row.ref+' · '+row.mpn+' · '+row.interface);
    const nets=row.links.map(l=>l.signal+' → '+l.net+' (封装脚 '+l.package_pin+')').join('，');
    card.append(title,node('p',nets),node('p',row.guide),node('p','验收要求 · '+row.criteria.join(' / ')));
    if(row.mode){
      const run=node('button','执行探测','small-button');
      const input=node('input');
      input.placeholder=row.mode!==4?'7 位地址，如 0xXX':'有效电平 0 或 1';
      if([1,4,7,8].includes(row.mode))card.append(input);
      const outcome=node('p','等待串口','probe-result');
      outcome.dataset.slot=row.slot;
      run.onclick=()=>perform(async()=>{
        const port=$('#serial-port').value;
        if(!state.serialConnected||!connection||connection!==lastConnections.get(project)||port==='SIM0')throw Error('请连接实物板卡后重新打开清单。');
        const arg=input.value.trim()||([1,4,7,8].includes(row.mode)?null:'0');
        if(arg===null||!/^(0x[0-9a-f]{1,2}|[0-9]{1,3})$/i.test(arg))throw Error('请填写地址或有效电平。');
        if(!confirm(port+' · '+row.ref+' · GPIO '+row.gpios.join(', ')+'\n'+nets+'\n'+row.guide+'\n确认板卡、引脚及工装条件，并执行本项？'))return;
        await peripheralAPI('probe',{connection,port,confirm:true,token:plan.token,slot:row.slot,arg:Number(arg)});
        status.value=record.status='待验';
        await pollSerial();
      });
      card.append(node('span','GPIO '+row.gpios.join(' / ')+'　'),run,outcome);
    }
    const status=node('select'),note=node('input');
    for(const text of ['待验','通过','失败'])status.add(new Option(text,text));
    status.value=record.status;note.value=record.note;note.maxLength=500;note.placeholder='实测依据或失败现象';
    status.onchange=()=>record.status=status.value;
    note.oninput=()=>record.note=note.value;
    card.append(status,note);container.append(card);
  }
  $('#peripheral-source').onclick=()=>perform(async()=>{
    const saved=await peripheralAPI('generate',{token:plan.token});
    msg.textContent='已保存至对话产物 · '+saved.file;
  });
  $('#peripheral-save').onclick=()=>perform(async()=>{
    if(!connection||lastConnections.get(project)!==connection)throw Error('请先连接板卡并重新打开清单');
    const saved=await peripheralAPI('report',{token:plan.token,connection,entries:records});
    msg.textContent=(saved.passed?'各项均已人工确认通过':'仍有待验或失败项')+' · '+saved.file;
  });
  $('#peripheral-build').onclick=()=>perform(async()=>{
    $('#peripheral-dialog').close();await idfOpen();
    $('#idf-kind').value='peripherals';$('#idf-target').value=plan.target;idfState();
  });
  modal('peripheral-dialog');
}
$('#peripheral-open').onclick=()=>openPeripherals().catch(showError);
let productSelection=null;
function selectedProduct(){
  return planCurrent()&&productSelection?.session===activePlan.session&&productSelection?.token===activePlan.token?productSelection:null;
}
async function openProduct(){
  const session=state.conversation.id,project=state.project;
  const plan=await peripheralAPI('plan');
  if(session!==state.conversation?.id||project!==state.project)return;
  activePlan={...plan,project,session};
  const box=$('#product-channels'),msg=$('#product-message'),live=$('#product-live');
  box.replaceChildren();msg.textContent='';live.textContent='';
  $('#product-context').textContent=plan.chip+' · '+plan.target+' · 设计版本 '+plan.revision;
  const key='forge-acquisition:'+session+':'+plan.token;
  let old=selectedProduct()?.options;
  try{old=old||JSON.parse(localStorage.getItem(key));}catch{}
  $('#product-period').value=old?.period||2000;
  const transport=$('#product-transport'),flash=$('#radio-flash');
  const names={serial:'USB 串口',wifi:'Wi-Fi + 串口 · 双分区 OTA',ble:'BLE + 串口 · NimBLE'};
  transport.replaceChildren(...plan.transports.map(k=>new Option(names[k],k)));
  transport.value=plan.transports.includes(old?.transport)?old.transport:'serial';
  function updateRadio(){
    $('#radio-options').hidden=transport.value==='serial';
    $('#radio-tip').textContent=(transport.value==='wifi'?'先用 USB 烧录和配网。首次写入改变分区。':'首次配对需要查看 USB 串口显示的动态 PIN。')+' 归档源码后按 WIRELESS.md 启动网关，可选 MQTT 转发。';
    flash.checked=false;
  }
  updateRadio();transport.onchange=()=>{invalidate();updateRadio();};flash.onchange=invalidate;
  const controls=[];
  for(const row of plan.rows){
    const label=node('label'),check=node('input'),address=node('select');
    check.type='checkbox';check.disabled=!row.acquisition;
    const saved=old?.channels?.find(c=>c.slot===row.slot);
    check.checked=!!saved&&!check.disabled;
    const description=row.acquisition?row.acquisition+' · GPIO '+row.gpios.join(' / '):'未适配持续采集';
    label.append(check,node('span',row.ref+' · '+row.mpn+' · '+description));
    if(row.mode===7){
      address.add(new Option('请选择实际地址',''));
      for(const v of [68,69])address.add(new Option('0x'+v.toString(16),String(v)));
      address.value=String(saved?.address||'');
      label.append(address);
    }
    box.append(label);controls.push({row,check,address});
  }
  function invalidate(){productSelection=null;live.textContent='';msg.textContent='';}
  box.onchange=invalidate;$('#product-period').oninput=invalidate;
  async function run(action){
    try{
      msg.textContent='';
      const channels=controls.filter(c=>c.check.checked).map(({row,address})=>({slot:row.slot,address:address.value?Number(address.value):null}));
      const options={period:Number($('#product-period').value),channels,transport:transport.value,flash4:flash.checked};
      const base={kind:'product',token:plan.token,options};
      const config=await peripheralAPI('configure',base);
      if(session!==state.conversation?.id||project!==state.project||!$('#product-dialog').open)return;
      const request={...base,product_id:config.id};
      productSelection={...request,session};
      try{localStorage.setItem(key,JSON.stringify({...options,flash4:false}));}catch{}
      if(action==='production'){
        $('#product-dialog').close();await openProduction(config);
      }else if(action==='build'){
        $('#product-dialog').close();await idfOpen();
        $('#idf-kind').value='product';$('#idf-target').value=plan.target;idfState();
      }else if(action==='dashboard'){
        const saved=await peripheralAPI(action,request);
        if(project!==state.project||session!==state.conversation?.id)return;
        await downloadFile({path:saved.path,name:saved.file});
        msg.textContent='已归档 · 用桌面 Chrome 或 Edge 打开 HTML，连接前请断开工作台串口。';
      }else if(action==='generate'){
        const saved=await peripheralAPI(action,request);
        msg.textContent='已归档至对话产物 · '+saved.file+' · 配置 '+config.id;
      }else{
        const port=$('#serial-port').value,connection=lastConnections.get(project);
        if(!connection||!state.serialConnected||port==='SIM0')throw Error('请先连接目标板卡串口');
        const period=Number($('#product-delay').value);
        if(action==='set_period'&&!confirm('确认将 '+port+' 的轮间等待临时调整为 '+period+' ms？'))return;
        await peripheralAPI(action,{...request,port,connection,period});
        live.textContent='等待匹配的设备回包…';await pollSerial();
      }
    }catch(error){msg.textContent=error.message;}
  }
  for(const [id,action] of [['dashboard','dashboard'],['source','generate'],['production','production'],['build','build'],['sample','sample'],['set','set_period']])
    $('#product-'+id).onclick=()=>run(action);
  modal('product-dialog');
}
$('#product-open').onclick=()=>openProduct().catch(showError);
function idfState(){
  const build=idfBuilds.get(state.project),target=$('#idf-target').value,kind=$('#idf-kind').value;
  const match=build&&build.target===target&&build.kind===kind;
  const busy=state.terminalJobs.get(state.project);
  $('#idf-status').textContent=sdkInfo?sdkInfo.version+' · '+sdkInfo.targets.length+' 个目标 · '+state.project:'请先检测 SDK 和工具目录。';
  const invalid=['peripherals','product'].includes(kind)&&(!planCurrent()||activePlan.target!==target||(kind==='product'&&!selectedProduct()));
  if(invalid)$('#idf-status').textContent=kind==='product'&&!selectedProduct()?'请从「业务固件」选择采集通道。':planCurrent()?'请检测 SDK 并选择 '+activePlan.target:'请从「外设验收」打开已审核设计。';
  $('#idf-build').disabled=invalid||!sdkInfo||!target||Boolean(busy&&!busy.done);
  $('#idf-flash').disabled=$('#idf-build').disabled||!match||!$('#idf-port').value||state.serialConnected;
  $('#idf-build-info').textContent=match?'已编译 '+build.target+' · '+Object.keys(build.files).length+' 个镜像 · '+build.path:'下载前请编译当前目标。自检固件使用默认控制台，串口参数 115200。';
}
async function idfOpen(){
  const id=state.project;
  const [paths,ports]=await Promise.all([api('/api/idf'),api('/api/serial/ports')]);
  if(id!==state.project)return;
  $('#idf-error').textContent='';
  $('#idf-sdk').value=paths.sdk;$('#idf-tools').value=paths.tools;
  const port=$('#idf-port');port.replaceChildren(new Option('请选择已确认的板卡端口',''));
  for(const p of ports.ports)port.add(new Option(p.device+' · '+p.description,p.device));
  const b=idfBuilds.get(id);
  if(b){$('#idf-kind').value=b.kind;$('#idf-target').value=b.target;}
  idfState();modal('idf-dialog');
}
$('#idf-open').onclick=()=>idfOpen().catch(showError);
for(const el of ['#idf-sdk','#idf-tools'])$(el).oninput=()=>{sdkInfo=null;idfState();};
for(const el of ['#idf-port','#idf-target','#idf-kind'])$(el).onchange=idfState;
$('#idf-detect').onclick=async()=>{
  const button=$('#idf-detect');button.disabled=true;
  sdkInfo=null;idfState();$('#idf-error').textContent='';$('#idf-status').textContent='正在检测原生工具链…';
  const sdk=$('#idf-sdk').value,tools=$('#idf-tools').value;
  try{
    const result=await api(projectURL('idf'),{action:'detect',sdk,tools});
    if(sdk!==$('#idf-sdk').value||tools!==$('#idf-tools').value)return;
    sdkInfo=result;
    const target=$('#idf-target');
    target.replaceChildren(new Option('请选择目标芯片',''));
    for(const name of result.targets)target.add(new Option(name,name));
    target.value=['peripherals','product'].includes($('#idf-kind').value)&&planCurrent()?activePlan.target:idfBuilds.get(state.project)?.target||'';
  }catch(error){$('#idf-error').textContent=error.message;}
  finally{button.disabled=false;idfState();}
};
async function idfRun(action){
  const project=state.project,session_id=state.conversation.id;
  const kind=$('#idf-kind').value,target=$('#idf-target').value,port=$('#idf-port').value;
  if(kind==='firmware'&&(state.code?.dirty||[...state.codeCache].some(([k,v])=>k.startsWith(project+':')&&v.dirty)))throw Error('请先保存固件编辑器中的修改。');
  const build=idfBuilds.get(project);
  if(action==='flash'&&!confirm('确认写入 '+target+' · '+port+'？\n固件来源为 '+(kind==='bringup'?'板卡自检':kind==='peripherals'?'外设验收':kind==='product'?'业务固件（'+(selectedProduct()?.options.transport||'serial')+'，上电后自动采集）':'当前项目')+'。请核对实际芯片和端口，现有固件和分区数据可能被覆盖。'))return;
  const job=await api(projectURL(['peripherals','product'].includes(kind)?'peripherals':'idf'),{...(kind==='product'?selectedProduct():{}),action,session_id,kind,target,port,token:activePlan?.token,confirm:build?.id,monitor:$('#idf-monitor').checked,baud:kind==='firmware'?Number($('#serial-baud').value):115200});
  if(action==='build')idfBuilds.delete(project);
  state.terminalJobs.set(project,{id:job.id,cursor:0,done:false,idf:true});
  $('#idf-dialog').close();
  state.terminalTab='terminal';$('.terminal-panel').classList.remove('collapsed');
  appendLog(state.terminalLogs,'\n❯ '+job.command+'\n');
  await pollTerminal();
}
for(const action of ['build','flash'])$('#idf-'+action).onclick=()=>idfRun(action).catch(error=>{$('#idf-error').textContent=error.message;});
function idfCompleted(project,job){
  const result=job.result;
  if(!result?.ok)return;
  if(result.action==='build')idfBuilds.set(project,result);
  if(state.project!==project)return;
  if(result.action==='build')appendLog(state.terminalLogs,'[编译成功] '+result.target+' · '+result.path+'\n');
  if(result.monitor_error)appendLog(state.terminalLogs,'[下载成功，串口未连接] '+result.monitor_error+'\n');
  if(result.monitor){
    state.terminalTab='serial';state.virtualConnected=false;state.serialCursor.set(project,0);
    $('#serial-baud').value=String(result.baud||115200);refreshPorts().catch(showError);
  }
  idfState();
}
const lastProbe=new Map();
function probeKey(){return JSON.stringify([state.project,state.conversation?.id,$('#serial-port').value,$('#serial-baud').value]);}
$('#bench-open').onclick=()=>{
  const old=lastProbe.get(probeKey());
  $('#bench-command').value=old?.command||'';
  $('#bench-expected').value=old?.expected||'';
  $('#bench-target').value=idfBuilds.get(state.project)?.target||old?.target||$('#idf-target').value;
  $('#bench-error').textContent='';modal('bench-dialog');
};
async function verifySerial(mode){
  const port=$('#serial-port').value;
  if(!state.serialConnected||port==='SIM0')throw Error('请连接实物串口。');
  const key=probeKey(),probe={action:'verify',mode,port,session_id:state.conversation.id,
    target:$('#bench-target').value.trim().toLowerCase().replaceAll('-',''),
    command:$('#bench-command').value,expected:$('#bench-expected').value};
  await api(projectURL('serial'),probe);
  lastProbe.set(key,probe);
  $('#bench-dialog').close();await pollSerial();
}
for(const [id,mode] of [['self','selftest'],['match','match']])$('#bench-'+id).onclick=()=>verifySerial(mode).catch(e=>{$('#bench-error').textContent=e.message;});
const testLabel={running:'验证中',passed:'通过',failed:'失败'};
function comparison(test){
  return (test.previous?'上次'+testLabel[test.previous.status]+' → 本次':'')+testLabel[test.status]+' '+(test.reason||'');
}
$('#diagnose').onclick=async()=>{
  try{
    const project=state.project,session_id=state.conversation.id,connection=lastConnections.get(project);
    const code=state.code;
    if(!code||code.dirty)throw Error('请先保存当前固件文件，诊断将对照已保存的代码。');
    const report=await api(projectURL('serial'),{action:'diagnose',session_id,connection,path:code.path});
    if(project!==state.project||session_id!==state.conversation?.id||connection!==lastConnections.get(project))return;
    const {file,chip,findings,mapping,notes,test,sample}=report;
    $('#diagnosis-context').textContent=[report.port,report.baud,chip||'未审核引脚',file,report.sha256.slice(0,8)].join(' · ');
    const body=$('#diagnosis-body');body.replaceChildren();
    function group(title,items){
      if(items.length)body.append(node('strong',title),...items.map(item=>node('p',item)));
    }
    if(test)group('功能验证',[comparison(test)]);
    if(sample)group('最近自检遥测',[sample.target+' · 运行 '+sample.uptime_ms+' ms · 可用堆 '+sample.heap_bytes+' B']);
    group('排查建议',findings.length?findings:['当前规则未发现异常，仍需按功能逐项验证。']);
    const pins=mapping.map(p=>'L'+p.line+' · '+p.macro+' = GPIO'+p.actual+' / '+p.net+' = GPIO'+p.expected+' '+p.refs.join('、')+(p.mismatch?' · 待核对':''));
    group('引脚与原理图网络',[...pins,...notes]);
    const dialog=$('#diagnosis-dialog');
    const review=$('#diagnosis-review'),answer=$('#diagnosis-answer');
    const stale=()=>code!==state.code||code.dirty||code.sha256!==report.sha256||session_id!==state.conversation?.id;
    const patch=report.repair,apply=$('#repair-apply'),info=$('#repair-info');
    $('#repair-panel').hidden=!patch;
    let saved=false;
    if(!patch&&mapping.some(p=>p.mismatch)){
      group('人工核对',['未生成自动修正。请确认当前会话、审核版本、固件类型及宏定义是否唯一，等待验证结束后再诊断。']);
    }
    if(patch){
      renderPatch($('#repair-diff'),patch.diff);
      info.textContent=patch.target+' · 请核实总线和板卡版本。保存时备份原文件，不会自动烧录。'+
        (test?.mode==='match'?'已记录自定义命令基线。':'建议先做一次自定义命令验证，保留修复前基线。');
      apply.disabled=stale();
      apply.onclick=async()=>{
        if(stale()||connection!==lastConnections.get(project))return void(info.textContent='上下文已变化，请重新诊断。');
        if(!confirm('确认将以上 GPIO 差异写入 '+file+'？原文件将备份到当前会话。'))return;
        apply.disabled=true;
        try{
          const result=await api(projectURL('serial'),{action:'repair',session_id,connection,path:file,confirm:patch.token});
          idfBuilds.delete(project);
          if(stale()||project!==state.project)return void(info.textContent='已写入磁盘，请重新加载后核对。');
          saved=true;
          state.code={...result.saved,dirty:false};
          state.codeCache.set(project+':'+file,state.code);
          $('#code-editor').value=result.saved.code;
          updateCodeState();updateLineNumbers();
          review.disabled=true;$('#diagnosis-draft').disabled=true;
          info.textContent='已归档 '+result.file+'。请编译当前项目，断开监视器后下载，勾选下载后连接串口，再复测相同命令。';
          apply.textContent='已保存 · 待验证';
          await refreshAttachments();
        }catch(e){info.textContent=e.message;}
      };
      apply.textContent='确认差异并保存';
    }
    let advice='';
    review.disabled=stale()||state.busy;
    answer.textContent='';
    $('#diagnosis-draft').disabled=!findings.length||stale();
    review.onclick=async()=>{
      const provider=$('#provider').value;
      if(stale()||state.busy||connection!==lastConnections.get(project)){answer.textContent='状态已变化，请重新诊断。';return;}
      if(provider==='mock'){answer.textContent='请先选择真实模型。当前仅使用本地规则。';return;}
      if(!confirm('向所选模型 '+provider+' 发送当前已保存的源码、审核引脚和最新诊断摘要？不发送原始串口日志。'))return;
      review.disabled=true;setBusy(true,'正在分析板卡异常…');
      answer.textContent='正在分析…';
      const current=review.onclick;
      try{
        const result=await api(projectURL('serial'),{action:'review',provider,session_id,connection,path:file,sha256:report.sha256,design:report.design});
        if(current!==review.onclick||stale())return;
        advice=result.answer;answer.textContent='AI 分析 · 待验证\n'+advice;
        $('#diagnosis-draft').disabled=false;
      }catch(error){if(current===review.onclick)answer.textContent=error.message;}
      finally{setBusy(false);review.disabled=false;}
    };
    $('#diagnosis-draft').onclick=()=>{
      dialog.close();
      if(code!==state.code||code.dirty||session_id!==state.conversation?.id)return showError(Error('文件或会话已切换，请重新诊断。'));
      const instruction=['根据以下本地诊断线索，分析当前源码，只修复有依据的问题，说明复测方法。硬件问题请保留为待核对项，不绕过保护，不擅自改引脚。',...findings,...pins,...notes,advice].join('\n').slice(0,10000);
      const field=$('#code-instruction');
      if(field.value&&!confirm('替换已有的 AI 修改需求？'))return;
      field.value=instruction;modal('code-ai-dialog');
    };
    $('#diagnosis-retry').disabled=$('#bench-open').disabled;
    $('#diagnosis-retry').onclick=()=>{dialog.close();$('#bench-open').click();};
    $('#diagnosis-build').onclick=async()=>{
      dialog.close();
      try{
        await idfOpen();
        if(saved&&project===state.project){
          $('#idf-kind').value='firmware';$('#idf-target').value=patch.target;
          $('#idf-monitor').checked=true;idfState();
        }
      }catch(e){showError(e);}
    };
    modal('diagnosis-dialog');
  }catch(error){showError(error);}
};
async function pollSerial(){
  if(!state.project)return;
  const project=state.project;
  const result=await api(projectURL('serial')+'?after='+(state.serialCursor.get(project)||0));
  if(project!==state.project)return;
  if(result.connection&&lastConnections.get(project)!==result.connection){
    lastConnections.set(project,result.connection);
    if(state.serialCursor.get(project)){state.serialCursor.set(project,0);return;}
    state.serialLogs.set(project,'[实物串口 '+result.port+']\n');
  }
  state.serialCursor.set(project,result.cursor);
  if(result.output)appendLog(state.serialLogs,result.output);
  const select=$('#serial-port');
  select.disabled=result.connected;$('#serial-baud').disabled=result.connected;
  state.serialConnected=result.connected;
  if(result.connected){
    if(![...select.options].some(o=>o.value===result.port))select.add(new Option(result.port,result.port));
    select.value=result.port;$('#serial-baud').value=String(result.baud);
  }
  if(select.value!=='SIM0'){
    $('#serial-connect').textContent=result.connected?'断开':'连接';
    $('#serial-note').textContent=result.error||(result.connected?'已连接 '+result.port:'未连接');
  }
  const b=result.bench,s=b?.sample,t=b?.test;
  if($('#peripheral-dialog').open&&planCurrent()){
    for(const el of document.querySelectorAll('.probe-result')){
      const id=el.dataset.slot;
      const latest=t?.status==='running'&&t?.probe?.token===activePlan.token&&String(t.probe.slot)===id?t:b?.probes?.[activePlan.token+'-'+id];
      el.textContent=result.session_id!==state.conversation.id?'请在当前对话连接板卡':latest?
        comparison(latest)+(latest.status==='passed'?(latest.temperature_c!==undefined?
          ' · '+latest.temperature_c+' °C · '+latest.humidity_pct+' %RH':latest.probe.mode===8?
          ' · ID 0x'+latest.value.toString(16):latest.probe.mode===1?' · 地址 0x'+latest.value.toString(16)+' 应答':
          [5,6].includes(latest.probe.mode)?' · 四字节一致':' · 返回值 '+latest.value):''):'尚未探测';
    }
  }
  if($('#product-dialog').open&&t?.mode==='product'&&result.session_id===state.conversation?.id&&selectedProduct()?.product_id===t.config.id){
    const lines=[comparison(t)];
    for(const [slot,r] of Object.entries(t.readings||{})){
      const value=r.temperature_c!==undefined?r.temperature_c+' °C · '+r.humidity_pct+' %RH':r.level!==undefined?'电平 '+r.level:'ADC '+r.adc_raw;
      lines.push(r.ref+' · '+value);
    }
    if(t.error)lines.push('错误详情 '+JSON.stringify(t.error));
    $('#product-live').textContent=lines.join('\n');
  }
  const alerts=Object.keys(b?.events||{}).length+Object.keys(b?.product?.errors||{}).length+Number(Boolean(b?.product?.stale))+Number(t?.status==='failed')+Number(Boolean(b?.stale));
  $('#diagnose').disabled=!result.connection||result.session_id!==state.conversation?.id;
  $('#diagnose').textContent=alerts?'诊断 · '+alerts+' 项':'诊断';
  $('#bench-open').disabled=!result.connected||t?.status==='running'||result.session_id!==state.conversation?.id;
  $('#bench-strip').hidden=state.terminalTab!=='serial'||!result.connected;
  $('#bench-live').textContent=s?s.target+' · '+(s.uptime_ms/1000).toFixed(1)+' s · 堆 '+s.heap_bytes+' B · Flash '+s.flash_bytes+' B'+(b.stale?' · 遥测超时':''):'可发送命令或启动功能验证';
  if(b?.product){
    const p=b.product;
    const value=p.rc!==undefined?'采集错误 '+p.rc:p.temperature_c!==undefined?p.temperature_c+' °C · '+p.humidity_pct+' %RH':
        p.adc_raw!==undefined?'ADC '+p.adc_raw:p.level!==undefined?'电平 '+p.level:'等待首轮采集';
    $('#bench-live').textContent=[p.target,'采集固件 '+p.plan.slice(0,8),p.period_ms+' ms',
        p.slot!==undefined?'通道 '+p.slot:'',value,p.recovered?'已恢复':'',p.stale?'遥测超时':''].filter(Boolean).join(' · ');
  }
  $('#bench-status').dataset.state=t?.status||'';
  $('#bench-status').textContent=t?.regression?'回归报告 · '+t.regression:t?comparison(t):'';
}
const bench=new FunctionalBench(text=>{if(state.project&&state.virtualConnected)appendLog(state.serialLogs,text);});
async function loadDesign(){if(!state.project)return;const project=state.project;const data=await api(projectURL('design'));if(project!==state.project)return;const changed=!state.design||state.design.chip!==data.chip||state.design.run_id!==data.run_id||state.design.approved!==data.approved;state.design=data;if(changed){bench.setDesign(data);$('#sim-run').textContent='▶ 运行';}$('#sim-chip').textContent=data.chip;$('#sim-source').textContent=data.approved?'已确认引脚 · 虚拟外设试验台':'演示连接 · 尚无已确认引脚';}
$('#sim-run').onclick=()=>{bench.running=!bench.running;$('#sim-run').textContent=bench.running?'Ⅱ 暂停':'▶ 运行';};
$('#sim-input').oninput=e=>{bench.input=Number(e.target.value);$('#sim-value').value=e.target.value;bench.update();};
$('#sim-button').onclick=()=>{bench.button=!bench.button;$('#sim-button').textContent='按键：'+(bench.button?'按下':'松开');bench.update();};$('#sim-mode').onchange=e=>{bench.mode=e.target.value;};$('#sim-period').onchange=e=>{bench.period=Number(e.target.value);};
function setPeriodOption(period){if(!period)return;const select=$('#sim-period');if(![...select.options].some(o=>Number(o.value)===period)){const o=node('option',period+' ms');o.value=String(period);select.append(o);}select.value=String(period);}
$('#sim-save').onclick=()=>api(projectURL('simulation-save'),{session_id:state.conversation.id,snapshot:bench.snapshot()}).then(refreshAttachments).catch(showError);
$('#pin-doc').onclick=async()=>{try{await loadDesign();$('#document-title').textContent='ESP32 引脚功能说明';$('#document-body').replaceChildren(markdown(state.design.document||'芯片和引脚方案通过第二次审核后，会自动生成 docs/esp32-pin-functions.md。'));modal('document-dialog');}catch(error){showError(error);}};
async function loadConfig(){const config=await api('/api/config');const provider=$('#provider'),old=provider.value;provider.replaceChildren();for(const p of config.providers){const o=node('option',p.id==='mock'?'Mock · 离线':p.id+(p.configured?'':' · 待配置'));o.value=p.id;o.disabled=!p.configured;provider.append(o);}if(old)provider.value=old;const workflow=$('#workflow'),previous=workflow.value;workflow.replaceChildren();for(const w of config.workflows){const o=node('option',w.id==='esp32-sensor-design'?'ESP32 三次审核':w.id==='full-stack'?'完整研发流程':w.name);o.value=w.id;workflow.append(o);}workflow.value=previous||'esp32-sensor-design';}
async function init(){await loadConfig();await refreshProjects();const remembered=JSON.parse(localStorage.getItem('forge-selection')||'null');const selected=state.projects.find(p=>p.id===remembered?.project)||state.projects[0];if(selected)await selectProject(selected.id);setInterval(async()=>{if(state.pollBusy)return;state.pollBusy=true;try{await Promise.all([refreshConversation(),pollTerminal(),pollSerial()]);if(state.run?.status==='running'||state.run?.status==='ready')await loadDesign();}catch(error){showError(error);}finally{state.pollBusy=false;}},1000);}
init().catch(showError);

function openAssurance(run){
  const dialog=node('dialog'), head=node('header'), close=node('button','关闭','small-button');
  dialog.id='assurance';
  head.append(node('h2','设计审查与实验记录'),close);
  close.onclick=()=>dialog.close();
  dialog.onclose=()=>dialog.remove();
  const info=node('section'), error=node('div','','review-errors'), budget=node('div',undefined,'review-controls');
  const limit=node('input'), apply=node('button','保存上限','small-button'), used=node('span');
  limit.type='number';limit.min=0;limit.max=1000;limit.setAttribute('aria-label','模型调用上限');
  budget.append(used,limit,apply);
  const lab=node('details'), form=node('form'), grid=node('div',undefined,'lab-grid'), logs=node('section');
  const candidate=node('select'), download=node('button','导出审查包','small-button primary');
  candidate.setAttribute('aria-label','本版 PCB 候选');
  lab.append(node('summary','录入实验读数'),form);
  for(const [key,title] of Object.entries({board:'板号',fixture:'仪器 / 工装',conditions:'测试条件',test:'测量项目',unit:'单位',low:'下限（含）',high:'上限（含）',firmware:'固件镜像 SHA-256',raw:'原始读数（逗号或空白分隔）'})){
    const field=node(key==='raw'?'textarea':'input'), label=node('label',title);
    field.name=key;field.required=true;field.maxLength=key==='raw'?32000:160;
    if(key==='firmware')field.pattern='[0-9a-f]{64}';
    label.append(field);grid.append(label);
  }
  const submit=node('button','保存并判定','small-button primary');
  form.append(grid,submit);
  dialog.append(head,error,candidate,info,budget,logs,lab,download);
  document.body.append(dialog);dialog.showModal();
  const session_id=state.conversation.id, url=projectURL('assurance');
  async function update(op,fields={}){
    error.textContent='';
    const controls=[candidate,apply,submit,download];
    controls.forEach(b=>b.disabled=true);
    try{
      const r=await api(url,{op,session_id,run_id:run.id,revision:run.revision,selected:candidate.value,...fields});
      if(op==='export'){await downloadFile(r);return;}
      candidate.replaceChildren(new Option('选择本版 PCB 候选',''),...r.candidates.map(x=>new Option(x,x)));
      candidate.hidden=!r.candidates.length;candidate.value=r.selected||'';
      const title=node('div',undefined,'assurance-score');
      title.append(node('strong',r.score+' / 100'),node('span',(r.chip||'待选型')+' · R'+r.revision+' · 证据评分'));
      info.replaceChildren(title,node('p','仅核对本地证据。缺项不得分，满分仍需人工复核，不授权投产。'));
      for(const row of r.rows){
        const item=node('div',undefined,'assurance-row');
        item.append(node('b',row.points+' / '+row.weight),node('span',row.label),node('span',row.remedy||'已核对'));
        info.append(item);
      }
      info.append(node('p','人工复核 · '+r.manual.join('、')));
      if(r.history.length)info.append(node('b','同系列故障线索'),...r.history.map(h=>node('div',h.title+' · '+h.lines.join(' / '))));
      if(r.ports.length){
        const ports=node('details');
        ports.append(node('summary','项目串口记录 · 最近 '+r.ports.length+' 条'),...r.ports.map(x=>node('div',date(x.time)+' · '+x.action+' · '+x.port_id)));
        info.append(ports);
      }
      if(r.failures.length)info.append(node('div','近期失败 · '+r.failures.map(f=>f.kind+' '+(f.step||'')).join(' / ')));
      const feedback=$('#review-feedback');
      if(feedback && r.rows.some(x=>x.remedy)){
        const insert=node('button','将整改项填入修改意见','small-button');
        insert.onclick=()=>{
          const target=$('#review-feedback');
          if(!target || state.run?.id!==run.id || state.run.revision!==run.revision)return;
          target.value=[target.value,...r.rows.filter(x=>x.remedy).map(x=>x.label+' · '+x.remedy)].filter(Boolean).join('\n');
          dialog.close();target.focus();
        };
        info.append(insert);
      }
      used.textContent='本次设计已调用模型 '+r.calls+' 次　上限';limit.value=r.limit;
      logs.replaceChildren(node('b','人工记录 '+r.lab.length+' 条 · 失效或证据不符 '+r.invalid+' 条'));
      for(const row of r.lab){
        const item=node('details');
        item.append(node('summary',row.board+' · '+row.test+' · '+row.minimum+' – '+row.maximum+' '+row.unit+' · 超限 '+row.failures+'/'+row.count+' · '+(row.builds?.length?'匹配构建镜像':'无匹配构建')),
                    node('pre',JSON.stringify(row,null,2)));
        logs.append(item);
      }
      if(op==='record'){form.elements.raw.value='';lab.open=false;}
    }catch(e){error.textContent=e.message;dialog.scrollTop=0;}
    finally{controls.forEach(b=>b.disabled=false);}
  }
  candidate.onchange=()=>update('review');
  apply.onclick=()=>update('budget',{limit:limit.valueAsNumber});
  form.onsubmit=e=>{e.preventDefault();update('record',Object.fromEntries(new FormData(form)));};
  download.onclick=()=>update('export');
  update('review');
}
