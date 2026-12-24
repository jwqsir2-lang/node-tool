"""PyInstaller 打包入口

--onefile 模式下运行时会把依赖解包到临时目录, 资源路径需要特殊处理。
这个文件做两件事:
  1. 计算 templates 目录的真实位置(开发态 / 打包态)
  2. 启动 HTTP 服务并自动打开浏览器
"""
import os
import sys
import webbrowser
import threading

# 让 app.py 能找到 templates (打包后 sys._MEIPASS 是解包目录)
if getattr(sys, "frozen", False):
    BASE = sys._MEIPASS
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
os.environ["NODE_TOOL_BASE"] = BASE

import app  # noqa: E402

# app 模块内部用 BASE 定位 templates, 打包态需要覆盖
app.BASE = BASE
app.DATA = os.path.join(os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
                        else BASE, "data")
os.makedirs(app.DATA, exist_ok=True)

if __name__ == "__main__":
    # 延迟 1.5 秒打开浏览器, 等服务起来
    threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:8765")).start()
    app.main()
