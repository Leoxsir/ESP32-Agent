'use strict';
const prod=id=>$('#prod-'+id);
const stationDialog=$('#production-dialog');
const measureNames={temperature_c:'温度 °C',humidity_pct:'湿度 %',adc_raw:'ADC 原始码',level:'电平'};
const measureFields={2:['level'],3:['adc_raw'],7:['temperature_c','humidity_pct']};
const factoryAPI=(action,options={})=>api(projectURL('production'),{action,session_id:state.conversation.id,...options});
let productionConfig,stationTask,stationTimer,batches=[],setupKey,productionRequest;
const showProductionError=e=>{prod('note').textContent=e.message;};
function stationOperation(id,fn){
  prod(id).onclick=async()=>{
    prod('note').textContent='';
    try{await fn();}catch(e){showProductionError(e);}
  };
}
function productionTab(history){
  prod('history').hidden=!history;prod('panel').hidden=history;
  prod('live').classList.toggle('chosen',!history);prod('past').classList.toggle('chosen',history);
  prod('note').textContent='';
  if(history)return loadBatches();
}
function makeMetrics(parent,items){
  const grid=node('div',undefined,'prod-metrics');
  for(const [k,v] of items){
    const cell=node('div',k);cell.append(node('strong',String(v)));grid.append(cell);
  }
  parent.append(grid);
}
function stationTable(parent,units){
  const wrap=node('div',undefined,'prod-table'),table=node('table'),head=node('tr');
  for(const title of ['序列号 / 端口','出厂 MAC','阶段','结果','读数与说明'])head.append(node('th',title));
  table.append(head);
  for(const u of units){
    const row=node('tr'),sn=node('td',u.sn),details=node('td',u.detail||'');
    sn.append(node('small',u.port));
    for(const r of Object.values(u.readings||{})){
      const items=Object.entries(r).filter(([k])=>measureNames[k]).map(([k,v])=>measureNames[k]+' '+v);
      details.append(node('small',r.ref+' · '+items.join(' / ')));
    }
    row.append(sn,node('td',u.mac||'—'),node('td',u.stage||'识别中'),
      node('td',u.status||'—',u.status==='合格'?'prod-good':'prod-warn'),details);table.append(row);
  }
  wrap.append(table);parent.append(wrap);
}
function drawStations(job){
  stationTask=job;
  const active=!!job.active,waiting=job.phase==='待确认';
  prod('start').disabled=active||!productionConfig;
  prod('setup').disabled=active;
  prod('form').disabled=active;
  prod('approval').hidden=!waiting;
  prod('form').hidden=active||!productionConfig;
  const box=prod('monitor');box.replaceChildren();
  if(!job.id)return;
  box.append(node('strong',job.batch+' · '+job.target+' · '+job.phase));
  if(job.message)box.append(node('p',job.message));
  const done=job.units.filter(u=>u.status).length;
  const bar=node('progress');bar.max=job.units.length;bar.value=done;
  box.append(node('small','已返回 '+done+' / '+job.units.length+'　·　并发 '+job.jobs),bar);
  const limits=Object.entries(job.limits).flatMap(([slot,fields])=>Object.entries(fields).map(([k,p])=>slot+' / '+measureNames[k]+' '+p.join(' – ')));
  box.append(node('small','配置 '+job.plan+'　·　'+limits.join('，')));
  stationTable(box,job.units);
  if(waiting){
    prod('code').placeholder='FLASH '+job.batch;
    box.append(node('p','请核对工位、MAC、备份和夹具。将覆盖引导程序、分区表和应用。请在 180 秒内输入 FLASH '+job.batch+'，期间不要换板。','prod-warn'));
  }
}
async function monitorProduction(){
  clearTimeout(stationTimer);
  if(!stationDialog.open)return;
  try{
    const status=await factoryAPI('status');
    drawStations(status);
    if(!status.active)return;
  }catch(e){showProductionError(e);}
  stationTimer=setTimeout(monitorProduction,850);
}
async function loadStations(){
  const box=prod('units'),saved=new Map([...box.querySelectorAll('input[type=text]')].map(el=>[el.dataset.port,el.value]));
  const {ports}=await api('/api/serial/ports');
  box.replaceChildren();
  for(const {device,description} of ports){
    const row=node('div'),label=node('label'),check=node('input'),sn=node('input');
    check.type='checkbox';label.append(check,document.createTextNode(device));label.title=description;
    sn.type='text';sn.placeholder='产品序列号';sn.maxLength=48;sn.dataset.port=device;sn.value=saved.get(device)||'';
    sn.disabled=true;check.onchange=()=>{sn.disabled=!check.checked;};
    row.append(label,sn);box.append(row);
  }
  if(!ports.length)box.append(node('p','未检测到串口。连接夹具后刷新。'));
}
async function openProduction(config){
  const key=[state.project,state.conversation?.id,config?.id].join('/');
  const reset=setupKey!==key;
  setupKey=key;productionConfig=config;productionRequest=selectedProduct();
  if(reset){
    prod('batch').value='';prod('limits').replaceChildren();prod('units').replaceChildren();
    for(const c of config?.channels||[]){
      for(const field of measureFields[c.mode]){
        const row=node('div');row.dataset.slot=c.slot;row.dataset.field=field;
        row.append(node('span',c.slot+' · '+c.ref+' / '+measureNames[field]));
        for(const title of ['下限','上限']){
          const n=node('input');n.type='number';n.placeholder=title;n.step='any';n.setAttribute('aria-label',c.ref+' '+measureNames[field]+title);row.append(n);
        }
        prod('limits').append(row);
      }
    }
  }
  prod('context').textContent=config?config.target+'　·　配置 '+config.id+'　·　请先编译相同配置，断开串口监视器。':'从「业务固件」选择通道和配置，完成编译后开始生产。';
  prod('code').value='';drawStations({});productionTab(false);modal('production-dialog');
  await monitorProduction();
  if(config&&!stationTask?.active)await loadStations();
  if(!config&&!stationTask?.active)await productionTab(true);
}
$('#production-open').onclick=()=>openProduction().catch(showProductionError);
stationDialog.addEventListener('close',()=>clearTimeout(stationTimer));
stationOperation('setup',async()=>{stationDialog.close();await openProduct();});
stationOperation('live',()=>productionTab(false));
stationOperation('past',()=>productionTab(true));
stationOperation('ports',loadStations);
stationOperation('start',async()=>{
  const units=[...prod('units').querySelectorAll('input[type=text]:enabled')].map(el=>({port:el.dataset.port,sn:el.value.trim()}));
  const limits={};
  for(const row of prod('limits').children){
    const pair=[...row.querySelectorAll('input')].map(el=>el.valueAsNumber);
    const field=row.dataset.field;
    if(!pair.every(Number.isFinite)||pair[0]>pair[1])throw Error('请完整填写测量范围，下限不能超过上限。');
    (limits[row.dataset.slot]??={})[field]=pair;
  }
  if(!units.length||units.some(u=>!u.sn)||!prod('batch').value.trim())throw Error('请填写批次、勾选工位并填写序列号。');
  if(!confirm('将打开并复位 '+units.length+' 块板卡以读取芯片和 MAC。核对后另行确认写入。'))return;
  prod('start').disabled=true;prod('code').value='';
  try{
    await peripheralAPI('production-start',{...productionRequest,units,limits,batch:prod('batch').value.trim(),jobs:prod('jobs').valueAsNumber});
  }finally{await monitorProduction();}
});
stationOperation('confirm',async()=>{
  if(!productionRequest||productionRequest.product_id!==stationTask.plan)throw Error('请在当前会话重新选择原业务固件配置。');
  await peripheralAPI('production-confirm',{...productionRequest,job:stationTask.id,confirm:prod('code').value});
  await monitorProduction();
});
stationOperation('cancel',async()=>{await factoryAPI('cancel',{job:stationTask.id});await monitorProduction();});

async function loadBatches(){
  batches=await api('/api/production');await filterBatches();
}
async function filterBatches(){
  const q=prod('query').value.trim().toLowerCase();
  const list=batches.filter(r=>(r.batch+' '+r.target).toLowerCase().includes(q));
  const sum=k=>list.reduce((s,r)=>s+r[k],0),total=sum('total'),passed=sum('passed');
  const picker=prod('picker'),chart=prod('chart'),faults=prod('faults'),summary=prod('summary');
  for(const el of [picker,chart,faults,summary,prod('results')])el.replaceChildren();
  makeMetrics(summary,[['批次',list.length],['设备记录',total],['总体通过率',total?(100*passed/total).toFixed(1)+'%':'—'],['不合格',sum('failed')],['待复核',sum('pending')]]);
  for(const r of list.slice(0,12).reverse()){
    const bar=node('progress'),label=node('div',r.batch);
    bar.max=1;bar.value=r.rate;label.title=r.batch;
    label.append(bar,node('b',(r.rate*100).toFixed(1)+'%'));chart.append(label);
  }
  const errors=new Map();
  for(const r of list){
    picker.add(new Option(r.batch+' · '+r.target+' · '+date(r.started),r.batch));
    for(const [key,value] of Object.entries(r.faults))errors.set(key,(errors.get(key)||0)+value);
  }
  for(const [key,value] of [...errors].sort((a,b)=>b[1]-a[1])){
    const row=node('div',key);row.append(node('b',String(value)));faults.append(row);
  }
  if(!errors.size)faults.textContent='暂无异常记录';
  if(!list.length)chart.textContent='暂无匹配批次';
  await showBatch();
}
async function showBatch(){
  const batch=prod('picker').value,box=prod('results');
  box.replaceChildren();prod('excel').disabled=prod('labels').disabled=true;
  if(!batch)return;
  const record=await api('/api/production?batch='+encodeURIComponent(batch));
  if(batch!==prod('picker').value)return;
  box.append(node('strong',record.batch+'　·　合格 '+record.passed+' / '+record.total+'　·　'+(100*record.rate).toFixed(1)+'%'));
  stationTable(box,record.units);
  prod('excel').disabled=false;prod('labels').disabled=!record.passed;
}
stationOperation('refresh',loadBatches);
prod('query').oninput=()=>filterBatches().catch(showProductionError);
prod('picker').onchange=()=>showBatch().catch(showProductionError);
for(const kind of ['excel','labels'])stationOperation(kind,async()=>{
  const result=await factoryAPI(kind==='excel'?'xlsx':kind,{batch:prod('picker').value});
  prod('note').textContent='已保存到 '+result.path+(kind==='labels'?'　·　打开 HTML 后打印，二维码内容为序列号。':'');
});
