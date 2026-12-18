"""Derived documentation only: never invent a pin absent from the approved report."""
from .projects import Projects, now, stamp


def cell(value):
    if value is None:
        return 'NC / 未连接'
    if isinstance(value,(dict,list)):
        import json
        value=json.dumps(value,ensure_ascii=False)
    return str(value).replace('|','\\|').replace('\n','<br>')


def write_pin_document(root,run):
    data=run['results']['mcu_pins']['deliverable']
    mcu=data['mcu']
    lines=['# ESP32 引脚功能说明','',
           '- 状态：芯片和引脚方案已由用户确认（结构校验不代表电气验证）',
           '- 芯片：'+cell(mcu['mpn'])+'；封装：'+cell(mcu['package']),
           '- 必需电路块：'+', '.join(mcu.get('required_blocks', [])),
           '- 运行：'+run['id']+'；版本：'+str(run.get('revision',0)),
           '- 生成时间：'+now(),'',
           '| 物理引脚 | 官方引脚名 | 电气角色 | GPIO | 分配功能 | 网络名 | 限制/说明 | 来源 |',
           '| --- | --- | --- | --- | --- | --- | --- | --- |']
    for pin in data['pins']:
        lines.append('| '+' | '.join(cell(value) for value in (pin['package_pin'],pin['pin_name'],pin.get('role','未记录'),pin.get('gpio','见官方引脚名'),pin['function'],pin.get('net'),pin.get('constraints',pin.get('constraint','以所引资料为准')),', '.join(pin.get('source_ids',[]))))+' |')
    lines+=['','## 外设信号对应','', '| 外设 | 信号 | MCU 物理引脚 | 网络 |','| --- | --- | --- | --- |']
    for link in data.get('peripheral_links',[]):
        lines.append('| '+' | '.join(cell(link.get(k)) for k in ('peripheral_id','signal','package_pin','net'))+' |')
    lines+=['','## 资料依据','']
    for source in data.get('sources',[]):
        lines.append('- **'+cell(source['id'])+'**：'+cell(source['title'])+' — '+source['url']+'；'+cell(source['locator']))
    content='\n'.join(lines)+'\n'
    projects=Projects(root);directory=projects.path(run['project'])/'docs';directory.mkdir(exist_ok=True)
    target=directory/'esp32-pin-functions.md';target.write_text(content,encoding='utf-8')
    if run.get('conversation_id'):
        archive=projects.archive(run['project'],run['conversation_id'],'outputs','esp32-pin-functions.md',content)
    else:
        archive=projects.path(run['project'])/'outputs'/(stamp()+'_esp32-pin-functions.md');archive.parent.mkdir(exist_ok=True);archive.write_text(content,encoding='utf-8')
    return str(target.relative_to(projects.path(run['project'])))


def invalidate_pin_document(root,run):
    path=Projects(root).path(run['project'])/'docs/esp32-pin-functions.md'
    if path.exists():
        text=path.read_text(encoding='utf-8')
        if run['id'] in text and not text.startswith('> 本引脚说明已失效'):
            path.write_text('> 本引脚说明已失效：需求或引脚方案已回退修改，请等待重新审核后再使用。\n\n'+text,encoding='utf-8')
