"""PyInstaller 打包入口

托盘模式: 右下角图标, 右键菜单(打开页面/退出)。
启动时自动打开一次浏览器。
"""
import os
import sys
import webbrowser
import threading

# 打包态: 资源在 sys._MEIPASS (解包临时目录); data 放在 exe 同级目录(可写)
if getattr(sys, "frozen", False):
    RES_BASE = sys._MEIPASS
    DATA_DIR = os.path.join(os.path.dirname(sys.executable), "data")
else:
    RES_BASE = os.path.dirname(os.path.abspath(__file__))
    DATA_DIR = os.path.join(RES_BASE, "data")
os.makedirs(DATA_DIR, exist_ok=True)

os.environ["NODE_TOOL_RES"] = RES_BASE
os.environ["NODE_TOOL_DATA"] = DATA_DIR

import app  # noqa: E402
app.BASE = RES_BASE
app.DATA = DATA_DIR


def main():
    # HTTP 服务放后台线程
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 8765, ), app.Handler)
    srv.daemon_threads = True
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    # 延迟打开浏览器
    threading.Timer(1.2, lambda: webbrowser.open("http://127.0.0.1:8765")).start()

    # 托盘图标 (主线程消息循环, 关闭托盘=退出程序)
    try:
        import tray
        t = tray.TrayIcon(
            tooltip="节点测速工具 v1.10 - http://127.0.0.1:8765",
            on_open=lambda: webbrowser.open("http://127.0.0.1:8765"),
            on_exit=lambda: os._exit(0),
        )
        t.start()
        # 主线程等待 (托盘线程是 daemon, 主线程不能退出)
        while True:
            threading.Event().wait(3600)
    except ImportError:
        # 非 Windows 或托盘加载失败: 退化为纯服务模式
        print("托盘不可用, 以服务模式运行 (Ctrl+C 退出)")
        try:
            while True:
                threading.Event().wait(3600)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
