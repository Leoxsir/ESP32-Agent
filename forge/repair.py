"""Conservative source changes from reviewed nets, independent of model output."""
import difflib
import hashlib
import json
import re

from .chips import series
from .diagnostics import pin_checks
from .idf import fingerprint

# A simple literal only. Leave build variants, expressions and comments untouched.
LITERAL = re.compile(
    r'[ \t]*#[ \t]*define[ \t]+(\w+)[ \t]+(\()?[ \t]*(?:GPIO_NUM_)?'
    r'(0|[1-9][0-9]{0,2})[ \t]*(?(2)\))[ \t]*(?://[^\r\n]*)?(?:\r?\n)?'
)


def preview(source, design, snapshot, run_id):
    code=source["code"]
    bench=snapshot["bench"]
    if (not run_id or design.get("run_id")!=run_id or not design.get("approved")
            or not design.get("components") or not snapshot["connected"]
            or bench.get("product") or (bench.get("test") or {}).get("status")=="running"):
        return None
    target=series(design["chip"]).lower().replace("-","")
    if not re.fullmatch("esp32(?:[a-z][0-9]+)?",target):
        return None
    sample=bench.get("sample")
    if sample:  # Built-in self-test and probe programs are separate from project firmware.
        return None
    if (not source["path"].lower().endswith((".c",".cpp",".ino",".h",".hpp"))
            or re.search(r'(?m)^\s*#\s*(?:if|else|elif|endif|undef)|\\\r?\n|R"',code)):
        return None
    rows,_=pin_checks(design,code)
    changes=[r for r in rows if r["mismatch"]]
    if not changes or len({r["expected"] for r in rows})!=len(rows):
        return None
    lines=code.splitlines(keepends=True)
    for row in changes:
        name=row["macro"]
        if not re.search(r"(?:^|_)(?:GPIO|PIN|IO|SDA|SCL|MOSI|MISO|SCLK|TXD?|RXD?|CS)$",name,re.I):
            return None
        if (not row["refs"] or len(re.findall(r"(?m)^\s*#\s*define\s+"+re.escape(name)+r"\b",code))!=1
                or not 0<=row["expected"]<=99):
            return None
        idx=row["line"]-1
        line=lines[idx]
        match=LITERAL.fullmatch(line)
        if not match or match[1]!=name or int(match[3])!=row["actual"]:
            return None
        lines[idx]=line[:match.start(3)]+str(row["expected"])+line[match.end(3):]
    fixed="".join(lines)
    checked,_=pin_checks(design,fixed)
    if len(checked)!=len(rows) or any(r["mismatch"] for r in checked):
        return None
    diff="\n".join(difflib.unified_diff(code.splitlines(),fixed.splitlines(),
                                        source["path"],source["path"],n=0,lineterm=""))
    test=bench.get("test") or {}
    basis=[run_id,design.get("revision"),source["sha256"],snapshot["connection"],changes,
           target,diff,test.get("seq"),test.get("status")]
    token=hashlib.sha256(json.dumps(basis,sort_keys=True).encode()).hexdigest()
    return dict(code=fixed,diff=diff,token=token,target=target,changes=changes)


def apply(editor,serials,project,session,source,design,request):
    with serials.guard:
        snapshot=serials.evidence(project,session,request.get("connection"))
        _,record=editor.projects.conversation(project,session)
        plan=preview(source,design,snapshot,record.get("run_id"))
        if not plan or request.get("confirm")!=plan["token"]:
            raise ValueError("源码、设计或串口验证已变化，请重新诊断并确认差异")
        firmware=editor.projects.inside(project,"firmware")
        fingerprint(firmware)
        saved=editor.save(project,session,source["path"],plan["code"],source["sha256"])
        test=snapshot["bench"].get("test") or {}
        baseline=test.get("status") if test.get("mode")=="match" else None
        record=dict(path=source["path"],before=source["sha256"],after=saved["sha256"],
                    source_sha256=fingerprint(firmware),target=plan["target"],design=design["run_id"],
                    revision=design.get("revision"),changes=plan["changes"],baseline=baseline,
                    events=snapshot["bench"]["events"])
        serials.repairs[project,session]=dict(record=record,port=snapshot["port"],baud=snapshot["baud"],
                                             probe=(test.get("command"),test.get("expected")))
        report=editor.projects.archive(project,session,"outputs","repair.md",
            "# GPIO 修正 · 待编译与复测\n\n"+source["path"]+" · "+plan["target"]+"\n\n```diff\n"+
            plan["diff"]+"\n```\n\n```json\n"+json.dumps(record,ensure_ascii=False,indent=2)+"\n```\n")
        return dict(saved=saved,file=report.name,target=plan["target"])


def regression(repair,flash,port,baud,test,events):
    if not repair or not flash or test["mode"]!="match":
        return
    record=repair["record"]
    if (flash.get("kind")!="firmware" or not flash.get("ok") or flash.get("action")!="flash"
            or flash.get("source_sha256")!=record["source_sha256"] or flash.get("target")!=record["target"]
            or port!=repair["port"] or baud!=repair["baud"] or port!=flash.get("port")):
        return
    same=bool(record["baseline"]) and repair["probe"]==(test["command"],test["expected"])
    result=dict(record,build=flash["id"],same_test=same,status=test["status"],
                elapsed_ms=test["elapsed_ms"],post_events=events.copy())
    if not same:
        result["verdict"]="复测条件不同或无基线，无法比较"
    elif test["status"]!="passed":
        result["verdict"]="回归失败"
    elif events:
        result["verdict"]="命令通过，本次连接仍有异常记录"
    elif record["baseline"]=="failed":
        result["verdict"]="同一命令由失败转为通过"
    else:
        result["verdict"]="同一命令两次均通过"
    return result
