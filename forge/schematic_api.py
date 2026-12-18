"""Fixed EasyEDA Pro API operations. All design data enters via JSON, never as executable expressions."""

PREFLIGHT = r"""
const found = [];
for (const part of input) {
  const d = await eda.lib_Device.getByLcscIds(part.lcsc);
  const props = d?.otherProperty;
  if (!d?.symbol?.uuid || !d.footprint?.uuid || !d.libraryUuid || !d.name ||
      props?.["Supplier Part"] !== part.lcsc || props["Manufacturer Part"] !== part.mpn)
    throw Error(part.lcsc+" 型号或库绑定不匹配 "+part.mpn);
  const g = await eda.lib_Symbol.getGeometry(d.symbol.uuid,d.symbol.libraryUuid);
  if (!g?.fullBBox || !g.pins?.length) throw Error(part.lcsc+" 缺少引脚几何");
  found.push({lcsc:part.lcsc,mpn:part.mpn,libraryUuid:d.libraryUuid,name:d.name,
    footprint:props["Supplier Footprint"],bbox:g.fullBBox,vertical:g.pins.some(p=>["top","bottom"].includes(p.side)),
    anchor:{x:g.pins[0].x,y:g.pins[0].y},pins:g.pins.map(p=>String(p.pinNumber))});
}
return found;
"""

CREATE = r"""
const id = await eda.dmt_Project.createProject(input,input,undefined,undefined,
  "Hardware Agent Forge",undefined,"eprj3");
if (!id) throw Error("无法创建本地工程");
return id;
"""

OPEN = r"""
if (!await eda.dmt_Project.openProject(input)) throw Error("新工程打开失败");
return true;
"""

PAGE = r"""
const sleep = () => new Promise(resolve=>setTimeout(resolve,250));
let sheets=[];
for(let attempt=0;attempt<48;attempt++){
  if(await eda.dmt_Project.waitForReady(input,1000)){
    const p=await eda.dmt_Project.getCurrentProjectInfo();
    if(p?.uuid!==input) throw Error("当前工程与新建工程不符");
    sheets=await eda.dmt_Schematic.getAllSchematicsInfo();
    if(sheets.length===1 && sheets[0].page?.length===1 && sheets[0].parentProjectUuid===input)break;
    if(attempt===24 && !sheets.length && !await eda.dmt_Board.createBoard())throw Error("创建板卡失败");
  }
  await sleep();
}
if (sheets.length!==1 || sheets[0].page?.length!==1 || sheets[0].parentProjectUuid!==input)
  throw Error("没有唯一的新图页");
const s = sheets[0];
return {projectId:input,schematicName:s.name,pageName:s.page[0].name,doc:s.page[0].uuid};
"""

COMMON = r"""
const {doc,...a}=input.page;
let p;
for(let n=0;n<3;n++){
  try { p=await eda.dmt_Project.getCurrentProjectInfo(); }
  catch(e){ if(n===2)throw e; }
  if(p?.uuid)break;
  await new Promise(resolve=>setTimeout(resolve,250));
}
if (p?.uuid!==a.projectId) throw Error("工程发生变化，停止操作");
async function checked(operation) {
  const r=await operation;
  if (!r?.ok) throw Error((r?.error?.code||"SOURCE_ERROR")+" "+(r?.error?.message||""));
  return r.value;
}
"""

PLACE = COMMON + r"""
const part=input.part;
const c=await checked(eda.sch_SourcePrimitiveComponent.add({...a,libraryUuid:part.libraryUuid,
  name:part.name,designator:part.ref,x:part.x,y:part.y}));
if (c.designator!==part.ref) throw Error(part.ref+" 位号不匹配");
const pins=await checked(eda.sch_SourcePin.getGeometry({...a,primitiveId:c.primitiveId}));
if (pins.length!==part.pins.length) throw Error(part.ref+" 引脚数量不符");
const wires=[];
for (const pin of pins) {
  const expected=part.pins.find(e=>e.number===String(pin.pinNumber));
  if (!expected) throw Error(part.ref+" 缺引脚 "+pin.pinNumber);
  if (expected.net===null) {
    await checked(eda.sch_SourcePin.setNoConnect({...a,primitiveId:c.primitiveId,pinId:pin.pinId,noConnect:true}));
    continue;
  }
  const vector={left:[-1,0],right:[1,0],top:[0,1],bottom:[0,-1]}[pin.side];
  if (!vector) throw Error("未知引出方向 "+pin.side);
  const len=part.lead;
  const line=[pin.x,pin.y,pin.x+len*vector[0],pin.y+len*vector[1]];
  const wire=await checked(eda.sch_SourcePrimitiveWire.add({...a,net:expected.net,line}));
  wires.push({number:expected.number,line,id:wire.primitiveId,net:wire.net});
}
return {ref:c.designator,count:pins.length,wires};
"""

# Only IDs returned by PLACE in the same new project and this editor session.
REPAIR = COMMON + r"""
const w=input.wire;
await checked(eda.sch_SourcePrimitiveWire.remove({...a,primitiveId:w.id}));
const replacement=await checked(eda.sch_SourcePrimitiveWire.add({...a,net:w.expected,line:w.line}));
return {id:replacement.primitiveId,net:replacement.net};
"""

DRC = COMMON + r"""
if (!(await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:20000})).ok) throw Error("画布未同步");
return await eda.sch_Drc.check(true,false,true);
"""

PERSIST = COMMON + r"""
const state=await checked(eda.sch_SourceDocument.waitForPersistReady({projectId:a.projectId,timeoutMs:30000}));
if (state.notApplicable || state.pendingDocs?.length || state.pendingManifest) throw Error("未确认工程落盘");
return true;
"""

EXPORT = COMMON + r"""
const tab=await eda.dmt_EditorControl.openDocument(doc);
if (!tab || !await eda.dmt_EditorControl.waitForDocumentReady(tab,15000)) throw Error("图页未就绪");
if (!(await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:20000})).ok) throw Error("画布未同步");
return JSON.parse(await eda.sch_Netlist.getNetlist("JLCEDA"));
"""

PREVIEW = COMMON + r"""
const file=await checked(eda.sch_Document.renderRegion({...a,region:input.region,width:1800,format:"png"}));
const bytes=new Uint8Array(await file.arrayBuffer());
let text="";
for(let i=0;i<bytes.length;i+=8192)text+=String.fromCharCode(...bytes.subarray(i,i+8192));
return btoa(text);
"""
