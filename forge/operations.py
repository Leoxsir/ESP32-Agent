"""Local policies and the serial queue of workflow steps."""
from graphlib import TopologicalSorter, CycleError
import hashlib
import json
from contextlib import closing

from .store import Store


def schedule(steps):
    if not any("needs" in step for step in steps):
        return steps
    nodes = {s["id"]:s for s in steps}
    graph = TopologicalSorter()
    for step in steps:
        needs = step.get("needs")
        if (not isinstance(needs, list) or any(not isinstance(k, str) or k not in nodes for k in needs)
                or len(set(needs)) != len(needs)):
            raise ValueError("依赖模式要求每一步明确列出 needs，且引用有效、不重复")
        graph.add(step["id"], *needs)
    try:
        graph.prepare()
    except CycleError:
        raise ValueError("工作流存在循环依赖") from None
    queue = []
    while graph.is_active():
        ready = set(graph.get_ready())
        queue.extend(step for step in steps if step["id"] in ready)
        graph.done(*ready)
    return queue


def policy(config, tools, routing):
    disabled = config.get("disabled_tools", [])
    limit = config.get("design_call_limit", 60)
    if type(limit) is not int or not 0<=limit<=1000:
        raise ValueError("design_call_limit 应为 0 至 1000 的整数")
    if not isinstance(disabled, list) or any(not isinstance(t, str) or t not in tools.registry for t in disabled):
        raise ValueError("disabled_tools 只能列出已注册的工具")
    for role in routing.values():
        role["tools"] = [t for t in role["tools"] if t not in disabled]
    return limit


def port_event(root, project, action, port):
    key = hashlib.sha256(port.encode()).hexdigest()[:12]
    Store(root/".forge/state.sqlite").event("ports/"+project, action, {"port_id":key})


def port_history(store, project):
    with closing(store.connect()) as db:
        rows = db.execute("SELECT time,kind,body FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 20",
                          ("ports/"+project,)).fetchall()
    return [dict(time=t, action=k, port_id=json.loads(b)["port_id"]) for t,k,b in rows]
