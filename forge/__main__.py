import argparse
import json
from pathlib import Path
from .engine import Engine, public_run
from .runtime import default_workspace, prepare_workspace, run_task_script
from .settings import hydrate_credentials


def main():
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "--task-script":
        run_task_script(sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description="Hardware Agent Forge 本地研发工作流")
    parser.add_argument("--root", type=Path, default=None)
    sub = parser.add_subparsers(dest="command")
    server = sub.add_parser("serve", help="启动本地工作台")
    server.add_argument("--port", type=int, default=8765)
    chat = sub.add_parser("chat", help="终端对话模式")
    chat.add_argument("--provider", default="mock")
    chat.add_argument("--project", default="demo")
    eda = sub.add_parser("eda", help="嘉立创专业版连接与工程检查")
    eda.add_argument("action", choices=["doctor", "list", "inspect", "draw", "pcb", "route", "optimize"])
    eda.add_argument("path", nargs="?", help="inspect 使用相对路径，draw / pcb / route / optimize 使用运行 ID")
    eda.add_argument("--revision", type=int, help="draw / pcb / route / optimize 必填，指定已审核的版本号")
    eda.add_argument("--board", help="pcb / route / optimize 必填，板框与初排约束 JSON")
    eda.add_argument("--project", default="demo")
    compare = sub.add_parser("compare", help="离线复核本轮 PCB 候选与评分")
    compare.add_argument("directory",type=Path)
    review = sub.add_parser("preflight", help="离线复核布线存档及 PCB 文件，不生成生产资料")
    review.add_argument("evidence",type=Path)
    review.add_argument("pcb",type=Path)
    sub.add_parser("desktop", help="启动独立桌面窗口")
    config = sub.add_parser("configure", help="交互配置模型与 API Key")
    config.add_argument("provider")
    run = sub.add_parser("run", help="新建并执行，遇审核关卡暂停")
    run.add_argument("goal")
    run.add_argument("--project", default="demo")
    run.add_argument("--provider", default="mock")
    run.add_argument("--workflow", default="full-stack")
    sub.add_parser("list")
    for name in ("status", "events", "approve", "reject", "resume"):
        sub.add_parser(name).add_argument("id")
    revise = sub.add_parser("revise", help="修改当前设计或回退上游阶段并使下游批准失效")
    revise.add_argument("id")
    revise.add_argument("feedback")
    revise.add_argument("--step")
    revise.add_argument("--provider")
    args = parser.parse_args()
    if args.command=="compare":
        from .optimize import compare, markdown
        try:
            result = compare(args.directory)
        except (OSError,ValueError) as exc:
            parser.exit(1,str(exc)+"\n")
        print(markdown(result))
        if not result["winner"]:
            raise SystemExit(1)
        return
    if args.command=="preflight":
        from .preflight import recheck
        try:
            result = recheck(args.evidence,args.pcb)
        except (ValueError,TypeError,KeyError,OSError,IndexError) as exc:
            parser.exit(1,str(exc)+"\n")
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if result["blockers"]:
            raise SystemExit(1)
        return
    args.root = prepare_workspace(args.root or default_workspace())
    if args.command == "eda":
        from . import eda as client
        from .projects import Projects
        from .drawing import draw
        from .pcb import create
        if args.action in ("pcb", "route", "optimize") and not args.board:
            parser.error("请用 --board 指定板框与约束")
        if (args.action in ("inspect", "draw", "pcb", "route", "optimize")) != bool(args.path):
            parser.error("inspect 需要工程相对路径，draw / pcb / route / optimize 需要运行 ID")
        if args.action in ("draw", "pcb", "route", "optimize") and args.revision is None:
            parser.error("请用 --revision 指定审核版本号")
        try:
            project = Projects(args.root).path(args.project)
            def board():
                return create(Engine(args.root), args.project, args.path, args.revision,
                              json.loads(args.board), route=args.action=="route",optimize=args.action=="optimize")
            result = {"optimize": board, "pcb": board, "route": board,
                      "draw": lambda: draw(Engine(args.root), args.project, args.path, args.revision),
                      "doctor": client.doctor, "list": lambda: client.projects(project),
                      "inspect": lambda: client.inspect(project, args.path)}[args.action]()
        except (ValueError, OSError, RuntimeError) as exc:
            parser.exit(1, str(exc) + "\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.action == "optimize":
            if not result["winner"]:
                raise SystemExit(1)
            return
        if args.action in ("pcb", "route") and (not result["format_ok"] or result["drc"] != "passed" or result["violations"] != 0):
            raise SystemExit(1)
        if args.action == "route" and (not result["routed"] or not result.get("preflight") or result["preflight"]["blockers"]):
            raise SystemExit(1)
        if args.action == "draw":
            overlap = result.get("overlap", {})
            if (not result["matched"] or result.get("drc", {}).get("status") != "clean"
                    or overlap.get("checked") != result.get("components")
                    or overlap.get("collisions") or overlap.get("unchecked")):
                raise SystemExit(1)
        return
    hydrate_credentials(args.root)
    if args.command in (None, "chat"):
        from .chat import terminal_chat
        terminal_chat(args.root, getattr(args, "provider", "mock"), getattr(args, "project", "demo"))
        return
    if args.command == "desktop":
        from .desktop import launch
        launch(args.root)
        return
    if args.command == "configure":
        from getpass import getpass
        from .settings import update_provider
        model = input("账户可用的模型 ID: ").strip()
        address = input("API base_url（留空保留）: ").strip()
        key = getpass("API Key（留空保留；默认仅当前进程）: ")
        remember = input("保存到系统凭据库？[y/N]: ").lower() == "y"
        update_provider(args.root, args.provider, model, address or None, key or None, remember)
        print("模型配置已保存。")
        if key and not remember:
            print("API Key 仅在本次终端对话有效；下次请用环境变量或系统凭据库。")
            from .chat import terminal_chat
            terminal_chat(args.root, args.provider)
        return
    if args.command == "serve":
        from .server import serve
        serve(args.root, args.port)
        return
    engine = Engine(args.root)
    if args.command == "run":
        result = engine.advance(engine.create(args.goal, args.project, args.provider, args.workflow)["id"])
    elif args.command == "list":
        result = [public_run(r) for r in engine.store.list()]
    elif args.command == "events":
        result = engine.store.events(args.id)
    elif args.command == "approve":
        engine.approve(args.id)
        result = engine.advance(args.id)
    elif args.command == "revise":
        engine.revise(args.id, args.feedback, args.step, args.provider)
        result = engine.advance(args.id)
    elif args.command == "reject":
        result = engine.reject(args.id)
    elif args.command == "resume":
        result = engine.advance(args.id, retry_model=True)
    else:
        result = engine.store.get(args.id)
    if isinstance(result, dict) and "steps" in result:
        result = public_run(result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if isinstance(result, dict) and result.get("status") == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
