"""Native window hosts the local workbench; all processing stays in the shared core."""
import os
import sys
import threading
from .runtime import prepare_workspace, user_workspace, VERSION
from .settings import hydrate_credentials
from .server import create_server


def launch(root=None):
    root = prepare_workspace(root or user_workspace())
    hydrate_credentials(root)
    if getattr(sys, "frozen", False):
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    try:
        import webview
    except ImportError:
        raise RuntimeError("桌面依赖未安装：python3 -m pip install -e '.[desktop]'") from None
    server = create_server(root, port=0)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    window = webview.create_window("Hardware Agent Forge " + VERSION,
                                   "http://127.0.0.1:%d" % server.server_port,
                                   width=1440, height=900, min_size=(1050, 700))

    def closing():
        if server.has_active_jobs():
            window.evaluate_js("alert('当前任务正在执行，请等待完成或暂停审核后再关闭。')")
            return False
        return True

    window.events.closing += closing
    try:
        webview.start(gui="edgechromium" if sys.platform == "win32" else "cocoa", debug=False)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)


def main():
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1] == "--task-script":
        from .runtime import run_task_script
        run_task_script(sys.argv[2:])
        return
    # Allows the frozen executable to be smoke-tested without opening a window.
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        from .selftest import self_test
        self_test()
        return
    launch()


if __name__ == "__main__":
    main()
