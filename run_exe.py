"""PyInstaller 打包入口

--onefile 模式下运行时会把依赖解包到临时目录, 资源路径需要特殊处理。
这个文件做两件事:
  1. 计算 templates / data 目录的真实位置(开发态 / 打包态)
  2. 启动 HTTP 服务并自动打开浏览器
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

# 注入给 app 模块 (必须在 import 之前设置好路径约定)
os.environ["NODE_TOOL_RES"] = RES_BASE
os.environ["NODE_TOOL_DATA"] = DATA_DIR

import app  # noqa: E402
app.BASE = RES_BASE
app.DATA = DATA_DIR

if __name__ == "__main__":
    threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:8765")).start()
    app.main()

