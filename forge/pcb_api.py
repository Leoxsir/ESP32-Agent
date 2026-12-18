"""Canvas operations restricted to the unique PCB in a newly generated project."""
from .schematic_api import COMMON

OPEN = COMMON + r"""
const boards=await eda.dmt_Board.getAllBoardsInfo();
const b=boards[0],id=b?.pcb?.uuid;
if(boards.length!==1||!id||b.pcb.parentProjectUuid!==a.projectId||
   b.schematic?.page?.length!==1||b.schematic.page[0].uuid!==doc)
  throw Error("原理图与 PCB 未唯一关联");
const tab=await eda.dmt_EditorControl.openDocument(id);
if(!tab||!await eda.dmt_EditorControl.waitForDocumentReady(tab,20000))throw Error("PCB 未就绪");
return id;
"""

BOARD = COMMON + r"""
const pcb=await eda.dmt_Pcb.getCurrentPcbInfo();
if(!input.pcb||pcb?.uuid!==input.pcb||pcb.parentProjectUuid!==a.projectId)
  throw Error("当前 PCB 不属于本次新工程");
"""

IMPORT = BOARD + r"""
if((await eda.pcb_PrimitiveComponent.getAll()).length||
   (await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length)
  throw Error("目标 PCB 不是空板");
return await eda.pcb_Document.importChanges(undefined,true);
"""

READ = BOARD + r"""
const cs=await eda.pcb_PrimitiveComponent.getAll(),all=[];
for(const c of cs){
 const pads=await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(c.getState_PrimitiveId());
 all.push({
  ref:c.getState_Designator(),id:c.getState_PrimitiveId(),x:c.getState_X(),y:c.getState_Y(),
  rotation:c.getState_Rotation(),layer:c.getState_Layer(),code:c.getState_SupplierId(),mpn:c.getState_ManufacturerId(),
  foot:c.getState_Footprint(),locked:c.getState_PrimitiveLock(),
  pads:pads.map(p=>({number:p.getState_PadNumber(),x:p.getState_X(),y:p.getState_Y(),
    net:p.getState_Net(),shape:p.getState_Pad(),angle:p.getState_Rotation()}))});
}
return all;
"""

GEOMETRY = BOARD + r"""
const result={};
for(const id of input.ids){
  const g=await eda.lib_Footprint.getGeometry(id,'project');
  if(!g||g.uuid!==id)throw Error("工程库缺封装几何 "+id);
  result[id]={uuid:id,fullBBox:g.fullBBox,courtyardBBox:g.courtyardBBox,bodyBBox:g.bodyBBox};
}
return result;
"""

PLACE = BOARD + r"""
const cs=await eda.pcb_PrimitiveComponent.getAll();
const {w,h,plan}=input;
if((await eda.pcb_PrimitivePolyline.getAll(undefined,11)).length!==0)throw Error('existing outline');
const polygon=await eda.pcb_MathPolygon.createPolygon([0,0,'L',w,0,w,h,0,h,0,0]);
if(!polygon)throw Error('polygon');
const outline=await eda.pcb_PrimitivePolyline.create('',11,polygon,4,false);
if(!outline)throw Error('outline');
for(const p of plan){
 const c=cs.find(v=>v.getState_Designator()===p.ref);
 if(!c||c.getState_PrimitiveLock()||c.getState_PrimitiveId()!==p.id)throw Error('changed '+p.ref);
 const result=await eda.pcb_PrimitiveComponent.modify(c.getState_PrimitiveId(),{x:p.x,y:p.y,rotation:p.rotation});
 if(!result)throw Error(p.ref);
}
return await eda.pcb_Document.save();
"""

CHECK = BOARD + r"""
const edges=await eda.pcb_PrimitivePolyline.getAll(undefined,11);
const ratlines=await eda.pcb_Document.getRatlines({limit:1});
return {outlines:edges.map(p=>p.getState_Polygon().getSource()),ratlines:ratlines.total};
"""

DRC = BOARD + "return await eda.pcb_Drc.checkDetailed({includeGroups:true});"
