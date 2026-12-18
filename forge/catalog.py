"""Live LCSC lookup and indexed manufacturer evidence. No stock or pricing inference."""
import hashlib
import io
import json
import re
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from . import eda, chips
from .drawing import editor
from .locking import workspace_lock
from .projects import Projects, now, write_json

MANUALS = {
    **chips.PDFS,
    "BME280": "https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf",
}
LOOKUP = r"""
const exact=/^C[1-9][0-9]*$/i.test(input.query);
const candidates=exact ? [{supplierId:input.query.toUpperCase()}] :
  await eda.lib_Device.search(input.query,undefined,undefined,undefined,5,input.page);
const items=[],seen=new Set(),skipped=[];
for(const hit of candidates){
  const code=hit.supplierId;
  if(!/^C[1-9][0-9]*$/.test(code)||seen.has(code))continue;
  seen.add(code);
  let d;
  try {d=await eda.lib_Device.getByLcscIds(code);}
  catch(e){if(exact)throw e;skipped.push(code);continue;}
  const p=d?.otherProperty;
  if(!p||p["Supplier Part"]!==code||!p["Manufacturer Part"]||
     (!exact&&hit.name!==d.name)){skipped.push(code);continue;}
  let pins=[];
  if(exact && d.symbol?.uuid){
    try{
      const g=await eda.lib_Symbol.getGeometry(d.symbol.uuid,d.symbol.libraryUuid);
      pins=(g.pins||[]).map(p=>({number:String(p.pinNumber),name:p.pinName}));
    }catch(e){pins=[];}
  }
  items.push({pins,lcsc:code,mpn:p["Manufacturer Part"],maker:p.Manufacturer||"",
    footprint:p["Supplier Footprint"]||"",url:p.Datasheet||"",description:d.description||"",
    symbol:!!d.symbol?.uuid,land:!!d.footprint?.uuid});
}
return {items,skipped,more:!exact&&candidates.length===5};
"""


def register(root, kind, title, url, raw, chunks, *, publisher_page=False):
    """Keep original bytes and searchable excerpts together, de-duplicated by source and content."""
    root = Path(root).resolve()
    workspace = root.parent.parent
    folder = Projects(workspace).inside(root.name, "sources/index.json").parent
    if folder != root/"sources":
        raise ValueError("资料目录异常")
    digest = hashlib.sha256(raw).hexdigest()
    key = hashlib.sha256((url + digest).encode()).hexdigest()
    with workspace_lock(workspace/".forge/source-import.lock"):
        folder.mkdir(exist_ok=True)
        index = folder/"index.json"
        records = json.loads(index.read_text(encoding="utf-8")) if index.exists() else []
        previous = [r for r in records if r.get("source_key") == key]
        filename = key + (".pdf" if kind == "manufacturer" else ".json")
        if publisher_page:
            if kind != "manufacturer":
                raise ValueError("网页摘录需要厂商来源")
            filename = key + ".html"
        original = folder/filename
        if not previous and not original.exists():
            with original.open("xb") as stream:
                stream.write(raw)
        if original.is_symlink() or not original.is_file() or hashlib.sha256(original.read_bytes()).hexdigest() != digest:
            raise ValueError("已登记原始资料发生变化")
        if previous:
            if len(previous) != len(chunks):
                raise ValueError("资料分段数量不一致，请核对索引")
            for n, record in enumerate(previous):
                file = folder / (kind + "-" + key[:16] + "-" + str(n) + ".txt")
                if (record.get("path") != "sources/" + file.name or record.get("url") != url
                        or record.get("original_sha256") != digest or file.is_symlink() or not file.is_file()
                        or hashlib.sha256(file.read_bytes()).hexdigest() != record.get("sha256")):
                    raise ValueError("已登记摘录发生变化，请检查项目资料")
            return previous
        added = []
        for n, (locator, text) in enumerate(chunks):
            ident = kind + "-" + key[:16] + "-" + str(n)
            target = folder/(ident + ".txt")
            data = text.encode("utf-8")
            if not target.exists():
                with target.open("xb") as f:
                    f.write(data)
            if target.is_symlink() or target.read_bytes() != data:
                raise ValueError("摘录与现有文件不匹配")
            added.append(dict(id=ident, title=title, url=url, kind=kind, locator=locator,
                              path="sources/"+target.name, sha256=hashlib.sha256(data).hexdigest(),
                              retrieved_at=now(), source_key=key, original="sources/"+filename,
                              original_sha256=digest, provenance="publisher_html" if publisher_page else (
                                  "eda_catalog" if kind == "lcsc" else "publisher_pdf")))
        if not added:
            raise ValueError("没有可索引的资料")
        write_json(index, records+added)
        return added


def search(root, query, page=1):
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 100 or type(page) is not int or not 1 <= page <= 100:
        raise ValueError("请输入 1–100 字符的型号、参数或 C 编号，页码 1–100")
    query = query.strip()
    cli = eda.executable()
    if eda.doctor(cli)["mode"] == "OFFLINE":
        raise ValueError("系统库查询需要在线或半离线模式")
    with workspace_lock(Path(root)/".eda.lock"), editor(cli) as invoke:
        result = invoke(LOOKUP, dict(query=query, page=page))
    for item in result["items"]:
        code, mpn = item["lcsc"], item["mpn"]
        if not re.fullmatch(r"C[1-9]\d*", code) or not mpn:
            raise ValueError("系统库未返回有效编号和型号")
        if re.fullmatch(r"C[1-9][0-9]*", query.upper()) and code != query.upper():
            raise ValueError("回查编号不一致")
        url = item["url"]
        if urlparse(url).scheme == "https" and urlparse(url).hostname in ("item.szlcsc.com","www.lcsc.com"):
            raw = json.dumps(item, sort_keys=True, ensure_ascii=False).encode()
            line = "\t".join((code, mpn, item["footprint"], item["maker"]))
            if item.get("pins"):
                line += "\n" + "\n".join(f"Pad {p['number']}  {p.get('name') or '—'}" for p in item["pins"])
            item["source"] = register(root, "lcsc", mpn+" "+code, url, raw, [(code, line)])[0]
        item["exact"] = query.upper() in (code,mpn.upper())
        item["manual"] = mpn.upper() if chips.document_key(mpn) in MANUALS else None
    result["items"].sort(key=lambda i: (not i["exact"], not (i["symbol"] and i["land"])))
    result["page"] = page
    return result


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError("厂商资料地址已变更，请核对来源后手动导入")


def download(url):
    limit = 15*1024*1024
    with urllib.request.build_opener(NoRedirect).open(url, timeout=30) as response:
        data = response.read(limit+1)
    if len(data) > limit or not data.startswith(b"%PDF-"):
        raise ValueError("厂商响应不是有效 PDF 或超过 15 MiB")
    return data


def datasheet(root, model):
    name = chips.document_key(model)
    if name not in MANUALS:
        raise ValueError("未核实该型号的下载地址，请导入对应厂商手册。用 /chips 查看目录")
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ValueError("下载手册需要 pypdf，请安装桌面依赖") from None
    url = MANUALS[name]
    raw = download(url)
    chunks = []
    try:
        reader = PdfReader(io.BytesIO(raw))
        if len(reader.pages) > 200:
            raise ValueError("手册超过 200 页")
        total = 0
        for n, page in enumerate(reader.pages, 1):
            text = (page.extract_text() or "").strip()
            if n == 1 and not chips.matches_title(text, name):
                raise ValueError("首页型号不匹配")
            total += len(text)
            if total > 2_000_000:
                raise ValueError("手册过长")
            for pos in range(0, len(text), 15000):
                chunks.append((f"PDF 第 {n} 页 · 段 {1+pos//15000}", text[pos:pos+15000]))
    except Exception as e:
        raise ValueError("厂商 PDF 提取失败，请检查首页型号、200 页和 200 万字符上限及桌面依赖") from e
    if not chunks:
        raise ValueError("未在手册首页确认型号，未登记")
    added = register(root, "manufacturer", name+" Datasheet", url, raw, chunks)
    return dict(model=name, url=url, sections=len(added), first=added[0], search="sources.search")
