"""系统托盘图标 (pystray)"""
import os
import sys
import webbrowser


class TrayIcon:
    def __init__(self, tooltip="节点测速工具", on_open=None, on_exit=None):
        self.tooltip = tooltip
        self.on_open = on_open or (lambda: webbrowser.open("http://127.0.0.1:8765"))
        self.on_exit = on_exit or (lambda: os._exit(0))
        self._icon = None

    def _image(self):
        from PIL import Image, ImageDraw
        # 优先用打包的 icon.ico
        candidates = []
        if getattr(sys, "frozen", False):
            candidates.append(os.path.join(sys._MEIPASS, "assets", "icon.ico"))
        candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "icon.ico"))
        for p in candidates:
            if os.path.exists(p):
                try:
                    return Image.open(p)
                except Exception:
                    pass
        img = Image.new("RGB", (64, 64), (30, 100, 240))
        d = ImageDraw.Draw(img)
        d.polygon([(36, 6), (18, 36), (30, 36), (26, 58), (48, 28), (35, 28)], fill=(255, 255, 255))
        return img

    def start(self):
        import pystray
        def _open(icon, item):
            self.on_open()
        def _exit(icon, item):
            icon.stop()
            self.on_exit()
        menu = pystray.Menu(
            pystray.MenuItem("打开页面", _open, default=True),
            pystray.MenuItem("退出", _exit),
        )
        self._icon = pystray.Icon("node-tool", self._image(), self.tooltip, menu)
        self._icon.run_detached()

    def stop(self):
        if self._icon:
            self._icon.stop()
