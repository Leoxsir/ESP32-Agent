'use strict';
const kb=id=>$('#kb-'+id);
let lookup=0,hintTimer,hintVersion=0,offsetKB=0;
const kbScope=()=>localStorage.getItem('forge-kb-others:'+state.project)==='yes';
const queryKB=(query,options={})=>api(projectURL('knowledge'),{query:query.slice(0,1500),others:kbScope(),...options});
const cleanGoal=value=>value.replace(/^\/(design|run)\s*/,'').replace(/\[\[kb:[^\]]+\]\]/g,'').trim();

function resetKnowledgeHint(){
  clearTimeout(hintTimer);hintVersion++;kb('hint').hidden=true;
}
function hintText(items){
  const chosen=items.find(r=>['故障','生产','维修'].includes(r.kind))||items.find(r=>r.usable);
  return chosen?'历史'+chosen.kind+' · '+chosen.title+'  〉':'';
}
$('#chat-input').addEventListener('input',()=>{
  resetKnowledgeHint();
  const raw=$('#chat-input').value.trim(),query=cleanGoal(raw),id=hintVersion;
  if(!state.project||query.length<2||!/^\/design\s|^\/run\s/.test(raw))return;
  hintTimer=setTimeout(async()=>{
    try{
      const results=await queryKB(query);
      if(id!==hintVersion||raw!==$('#chat-input').value.trim())return;
      const msg=hintText(results.items);
      if(msg){
        kb('hint').textContent=msg;kb('hint').hidden=false;
        kb('hint').onclick=()=>openKnowledge(query);
      }
    }catch{ /* Explicit searches display any indexing errors. */ }
  },600);
});

let runLookup;
function knowledgeForRun(run,card){
  if(run.references?.length){
    const section=node('details',undefined,'kb-references');
    section.dataset.key='kb-'+run.id;
    section.append(node('summary','本次引用 · '+run.references.length+' 条历史摘要'));
    for(const r of run.references)section.append(node('strong',r.title),node('small',r.source),node('p',r.lines.join('\n')));
    card.append(section);
  }
  const query=cleanGoal(run.goal);
  if(!query)return;
  const key=[state.project,run.id,run.revision,kbScope()].join('/');
  if(runLookup?.key!==key)runLookup={key,promise:queryKB(query,{exclude:run.id})};
  const hint=node('button',undefined,'kb-run-hint');hint.hidden=true;card.append(hint);
  runLookup.promise.then(result=>{
    const msg=hintText(result.items);
    if(msg){hint.hidden=false;hint.textContent=msg;hint.onclick=()=>openKnowledge(query);}
  }).catch(()=>{});
}
function addReference(row){
  const input=$('#chat-input'),current=input.value.trim();
  if(current.startsWith('/')&&!/^\/design(\s|$)/.test(current)){
    kb('status').textContent='请先处理输入框中的其他命令。';return;
  }
  const marker='[[kb:'+(row.project===state.project?'':row.project+':')+row.key+']]';
  if(current.includes(marker)){kb('status').textContent='这条经验已在输入框中。';return;}
  if((current.match(/\[\[kb:/g)||[]).length>=4){kb('status').textContent='一次最多引用 4 条。';return;}
  const goal=current.replace(/^\/design\s*/,'');
  input.value='/design '+goal+' '+marker;
  kb('dialog').close();input.focus();input.setSelectionRange(8+goal.length,8+goal.length);
  input.dispatchEvent(new Event('input'));
}
async function lookupKB(offset=0){
  const ticket=++lookup,project=state.project;
  kb('status').textContent='正在核对项目资料和审核记录…';
  kb('results').replaceChildren();
  kb('prev').disabled=kb('next').disabled=true;
  try{
    const data=await queryKB(kb('query').value.trim(),{kind:kb('kind').value,offset});
    if(ticket!==lookup||project!==state.project)return;
    offsetKB=offset;
    kb('status').textContent=data.total+' 条匹配'+(data.total?' · 第 '+(offset/40+1)+' / '+Math.ceil(data.total/40)+' 页':'')+
      (data.skipped?' · 已跳过 '+data.skipped+' 条未完成或无法核验的记录':'');
    kb('prev').disabled=!offset;kb('next').disabled=offset+40>=data.total;
    for(const r of data.items){
      const item=node('article'),top=node('div',undefined,'kb-line');
      top.append(node('span',r.kind,'kb-badge'),node('strong',r.title));
      if(r.usable){
        const add=node('button','加入设计需求','small-button');
        add.onclick=()=>addReference(r);top.append(add);
      }
      item.append(top,node('small',r.source));
      if(r.matched.length)item.append(node('small','命中 · '+r.matched.join(' / '),'kb-match'));
      for(const line of r.lines.slice(0,3))item.append(node('div',line));
      if(r.lines.length>3){
        const more=node('details');more.append(node('summary','展开其余 '+(r.lines.length-3)+' 项'));
        for(const line of r.lines.slice(3))more.append(node('div',line));
        item.append(more);
      }
      kb('results').append(item);
    }
    if(!data.total)kb('results').append(node('p','没有匹配记录。可改用器件型号、I²C 或 GPIO 等关键词。'));
    kb('results').scrollTop=0;
  }catch(e){if(ticket===lookup)kb('status').textContent=e.message;}
}
function openKnowledge(query){
  kb('query').value=query.slice(0,1500);kb('kind').value='';kb('others').checked=kbScope();
  modal('kb-dialog');lookupKB();
}
kb('open').onclick=()=>openKnowledge(cleanGoal($('#chat-input').value));
kb('others').onchange=()=>{
  localStorage.setItem('forge-kb-others:'+state.project,kb('others').checked?'yes':'no');lookupKB();
};
kb('refresh').onclick=kb('kind').onchange=()=>lookupKB();
kb('query').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)lookupKB();};
kb('query').onsearch=()=>lookupKB();
kb('prev').onclick=()=>lookupKB(offsetKB-40);
kb('next').onclick=()=>lookupKB(offsetKB+40);
