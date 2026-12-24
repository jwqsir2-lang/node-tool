"""系统托盘图标 (Windows, 纯 ctypes, 零依赖)

右下角小图标 + 右键菜单:
  - 打开页面
  - 退出
"""
import ctypes
import os
import sys
import threading
import webbrowser

from ctypes import wintypes
import subprocess

# ---- Windows API 常量 ----
NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_ICON = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_COMMAND = 0x0111
WM_QUIT = 0x0012
IDM_OPEN = 1001
IDM_EXIT = 1002
SW_ALLOW = 0
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


def _create_hidden_window():
    """创建一个只用来接收托盘消息的隐藏窗口"""
    user32 = ctypes.windll.user32
    # 注册窗口类
    wc = wintypes.WNDCLASS()
    wc.lpfnWndProc = None  # 由 Subclass 设置
    wc.lpszClassName = u"NodeToolTray"
    wc.hInstance = ctypes.windll.kernel32.GetModuleHandleW(None)
    # 简单做法: 用 CreateWindowEx + 消息循环, 回调用窗过程
    return wc.hInstance


class TrayIcon:
    """系统托盘: 后台线程跑消息循环, 主线程不受影响"""

    def __init__(self, tooltip="节点测速工具", on_open=None, on_exit=None):
        self.tooltip = tooltip
        self.on_open = on_open or (lambda: webbrowser.open("http://127.0.0.1:8765"))
        self.on_exit = on_exit or sys.exit
        self._alive = True
        self._thread = None

    def _run(self):
        user32 = ctypes.windll.user32
        shell32 = ctypes.windll.shell32
        kernel32 = ctypes.windll.kernel32
        hinst = kernel32.GetModuleHandleW(None)

        # ---- 窗口过程 (处理托盘消息) ----
        WM_LBUTTONUP = 0x0202
        WM_RBUTTONUP = 0x0205
        WM_LBUTTONDBLCLK = 0x0203

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                mouse = lparam & 0xFFFF
                if mouse in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self.on_open()
                elif mouse == WM_RBUTTONUP:
                    self._popup_menu(hwnd)
            elif msg == WM_COMMAND:
                cmd = wparam & 0xFFFF
                if cmd == IDM_OPEN:
                    self.on_open()
                elif cmd == IDM_EXIT:
                    user32.DestroyWindow(hwnd)
            elif msg == 2:  # WM_DESTROY
                nid = NOTIFYICONDATAW()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
                nid.hWnd = hwnd
                nid.uID = 1
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                user32.PostQuitMessage(0)
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        # 注册窗口类
        WNDPROC = ctypes.CFUNCTYPE(
            ctypes.c_long, wintypes.HWND, wintypes.UINT,
            wintypes.WPARAM, wintypes.LPARAM)
        self._proc = WNDPROC(wnd_proc)  # 保持引用, 防止 GC

        wc = wintypes.WNDCLASS()
        wc.lpfnWndProc = self._proc
        wc.lpszClassName = u"NodeToolTrayWnd"
        wc.hInstance = hinst
        atom = user32.RegisterClassW(ctypes.byref(wc))
        if not atom:
            # 类已注册过, 直接用
            pass

        hwnd = user32.CreateWindowExW(
            0, u"NodeToolTrayWnd", u"NodeTool", 0,
            0, 0, 0, 0, 0, 0, hinst, 0)
        if not hwnd:
            return  # 创建失败, 无托盘也能跑

        # ---- 加载图标 ----
        # 临时生成一个 .ico (用系统自带图标也行, 这里用内嵌生成)
        ico_path = self._make_icon()
        hicon = None
        if ico_path and os.path.exists(ico_path):
            hicon = user32.LoadImageW(
                0, ico_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if not hicon:
            # 用系统默认应用图标
            hicon = user32.LoadIconW(0, 32513)  # IDI_APPLICATION

        # ---- 添加托盘图标 ----
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = self.tooltip[:127]
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        # ---- 右键菜单 ----
        self._menu = user32.CreatePopupMenu()
        user32.AppendMenuW(self._menu, 0, IDM_OPEN, "打开页面")
        user32.AppendMenuW(self._menu, 0, IDM_EXIT, "退出")

        # ---- 消息循环 ----
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _popup_menu(self, hwnd):
        user32 = ctypes.windll.user32
        # 必须在前台才能正确弹出 (SetForegroundWindow 的 quirks)
        user32.SetForegroundWindow(hwnd)
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        user32.TrackPopupMenu(
            self._menu, 0, point.x, point.y, 0, hwnd, None)

    def _make_icon(self):
        """生成一个简单的 .ico (蓝底白色闪电)"""
        try:
            ico = os.path.join(os.environ.get("TEMP") or ".",
                               "node_tool_tray.ico")
            # 最小可用 ICO: 16x16 32bpp
            # 头: 6 字节, 目录: 16 字节, 位图信息头 40 + 像素 16*16*4
            W = H = 16
            pixels = []
            for y in range(H):
                row = []
                for x in range(W):
                    # 蓝底
                    b, g, r, a = 30, 100, 240, 255
                    # 闪电形状 (简单的 N 字形)
                    cx, cy = x - 8, y - 8
                    if -3 <= cx <= 3 and -6 <= cy <= 6:
                        # 闪电: 上窄下宽的折线
                        if cy <= -3 and cx >= -1:
                            b, g, r, a = 255, 255, 255, 255
                        elif -3 < cy <= 2 and -2 <= cx <= 2:
                            b, g, r, a = 255, 255, 255, 255
                        elif cy > 2 and cx <= 1:
                            b, g, r, a = 255, 255, 255, 255
                    row.append((b, g, r, a))
                pixels.append(row)
            # BMP 像素自下而上
            data = bytearray()
            data += b"\x00\x00"  # 保留
            data += b"\x01\x00"  # 类型 ICO
            data += b"\x01\x00"  # 数量 1
            data += bytes([W, H, 0, 0, 1, 0, 32, 0])
            data += (40 + W * H * 4).to_bytes(4, "little")
            data += (16).to_bytes(2, "little")
            data += (1).to_bytes(2, "little")
            data += (0).to_bytes(4, "little")  # 颜色数
            data += (0).to_bytes(4, "little")
            # BITMAPINFOHEADER
            data += (40).to_bytes(4, "little")
            data += W.to_bytes(4, "little")
            data += (H * 2).to_bytes(4, "little")  # 高度翻倍 (AND 掩码)
            data += (1).to_bytes(2, "little")
            data += (32).to_bytes(2, "little")
            data += (0).to_bytes(4, "little") * 6
            for y in range(H - 1, -1, -1):
                for x in range(W):
                    b, g, r, a = pixels[y][x]
                    data += bytes((b, g, r, a))
            with open(ico, "wb") as f:
                f.write(bytes(data))
            return ico
        except Exception:
            return None

    def start(self):
        """后台线程启动托盘"""
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._alive = False
