"""Frameless, transparent, click-through Windows desktop widget + System Tray for VibeDisc."""

from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import urllib.request

import pystray
import webview
import win32api
import win32con
import win32gui
from pathlib import Path
from PIL import Image, ImageDraw

from widget_server import INTERNAL_TOKEN, PORT, STOP_EVENT, start_background_threads

BASE_DIR = Path(__file__).resolve().parent
LOGO_PNG_PATH = BASE_DIR / "assets" / "logo.png"

WINDOW_TITLE = "VibeDiscWidget"
MUTEX_NAME = "Local\\VibeDiscDesktopWidgetMutex"
ERROR_ALREADY_EXISTS = 183

IS_VISIBLE = True
CURRENT_MONITOR_IDX = 0
CURRENT_SCALE = 1.0
WIDGET_HWND = 0
_MUTEX_HANDLE = None


def acquire_single_instance_mutex() -> bool:
    """Acquire a fast (~1ms) Windows named mutex so duplicate instances exit immediately."""
    global _MUTEX_HANDLE
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        return True
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def create_tray_icon_image() -> Image.Image:
    if LOGO_PNG_PATH.exists():
        try:
            return Image.open(LOGO_PNG_PATH).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
        except Exception:
            pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=(15, 23, 42, 240), outline=(251, 191, 36, 255), width=4)
    draw.ellipse((22, 22, 42, 42), fill=(251, 191, 36, 255))
    return img


def get_all_monitors() -> list[tuple[int, int, int, int]]:
    """Enumerate all connected Windows monitors and return each monitor's (x, y, w, h) work area."""
    monitors: list[tuple[int, int, int, int]] = []
    try:
        for hmon, _, _ in win32api.EnumDisplayMonitors():
            info = win32api.GetMonitorInfo(hmon)
            left, top, right, bottom = info["Work"]
            monitors.append((left, top, right - left, bottom - top))
    except Exception:
        pass
    if not monitors:
        info = win32api.GetMonitorInfo(win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY))
        left, top, right, bottom = info["Work"]
        monitors.append((left, top, right - left, bottom - top))
    return monitors


def get_work_area(monitor_idx: int = 0) -> tuple[int, int, int, int]:
    monitors = get_all_monitors()
    return monitors[monitor_idx % len(monitors)]


def find_workerw() -> int:
    """Find the Windows desktop WorkerW layer behind desktop icons (Windows 10, 11 23H2, and 11 24H2+)."""
    progman = win32gui.FindWindow("Progman", None)
    if progman:
        win32gui.SendMessageTimeout(progman, 0x052C, 0, 0, win32con.SMTO_NORMAL, 1000)

    workerw = 0

    def enum_cb(hwnd: int, _: object) -> bool:
        nonlocal workerw
        if win32gui.FindWindowEx(hwnd, 0, "SHELLDLL_DefView", None):
            w = win32gui.FindWindowEx(0, hwnd, "WorkerW", None)
            if w:
                workerw = w
        return True

    win32gui.EnumWindows(enum_cb, None)

    # Windows 11 24H2+ fallback: WorkerW is created as a direct child of Progman
    if not workerw and progman:
        child_workerw = win32gui.FindWindowEx(progman, 0, "WorkerW", None)
        if child_workerw:
            workerw = child_workerw

    return workerw


def _locate_widget_hwnd(workerw: int = 0) -> int:
    """Find widget HWND whether it is still top-level or already parented under WorkerW."""
    global WIDGET_HWND
    if WIDGET_HWND and win32gui.IsWindow(WIDGET_HWND):
        return WIDGET_HWND
    hwnd = win32gui.FindWindow(None, WINDOW_TITLE)
    if not hwnd and workerw:
        hwnd = win32gui.FindWindowEx(workerw, 0, None, WINDOW_TITLE)
    if hwnd:
        WIDGET_HWND = hwnd
    return hwnd


def pin_to_desktop_layer(monitor_idx: int | None = None) -> None:
    """Attach widget to desktop layer, position on selected monitor, and enable 100% click-through."""
    idx = CURRENT_MONITOR_IDX if monitor_idx is None else monitor_idx
    x, y, w, h = get_work_area(idx)
    ws_ex_noactivate = getattr(win32con, "WS_EX_NOACTIVATE", 0x08000000)
    workerw = find_workerw()

    for _ in range(30):
        hwnd = _locate_widget_hwnd(workerw)
        if hwnd:
            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            ex_style = (
                ex_style
                | win32con.WS_EX_TOOLWINDOW
                | win32con.WS_EX_LAYERED
                | win32con.WS_EX_TRANSPARENT
                | ws_ex_noactivate
            ) & ~win32con.WS_EX_APPWINDOW
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, ex_style)

            if workerw:
                if win32gui.GetParent(hwnd) != workerw:
                    win32gui.SetParent(hwnd, workerw)
                # Child coords inside WorkerW are relative to virtual desktop origin (handles negative left monitors)
                vx = win32api.GetSystemMetrics(win32con.SM_XVIRTUALSCREEN)
                vy = win32api.GetSystemMetrics(win32con.SM_YVIRTUALSCREEN)
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_TOP,
                    x - vx,
                    y - vy,
                    w,
                    h,
                    win32con.SWP_NOACTIVATE | win32con.SWP_FRAMECHANGED | win32con.SWP_SHOWWINDOW,
                )
            else:
                win32gui.SetWindowPos(
                    hwnd,
                    win32con.HWND_BOTTOM,
                    x,
                    y,
                    w,
                    h,
                    win32con.SWP_NOACTIVATE | win32con.SWP_FRAMECHANGED | win32con.SWP_SHOWWINDOW,
                )
            return
        time.sleep(0.2)


def _post_internal(endpoint: str, payload: dict) -> None:
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{PORT}{endpoint}",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-VibeDisc-Token": INTERNAL_TOKEN,
            },
            method="POST",
        )
        urllib.request.urlopen(req, timeout=1)
    except Exception:
        pass


def main() -> None:
    if not acquire_single_instance_mutex():
        sys.exit(0)

    start_background_threads()
    x, y, w, h = get_work_area(CURRENT_MONITOR_IDX)

    window = webview.create_window(
        WINDOW_TITLE,
        f"http://127.0.0.1:{PORT}/index.html",
        x=x,
        y=y,
        width=w,
        height=h,
        frameless=True,
        transparent=True,
        on_top=False,
        easy_drag=False,
        background_color="#000000",
    )

    def toggle_widget(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        global IS_VISIBLE
        if IS_VISIBLE:
            window.hide()
            IS_VISIBLE = False
        else:
            window.show()
            IS_VISIBLE = True
            threading.Thread(target=pin_to_desktop_layer, daemon=True).start()

    def switch_monitor(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        global CURRENT_MONITOR_IDX
        monitors = get_all_monitors()
        if len(monitors) <= 1:
            return
        CURRENT_MONITOR_IDX = (CURRENT_MONITOR_IDX + 1) % len(monitors)
        threading.Thread(target=pin_to_desktop_layer, args=(CURRENT_MONITOR_IDX,), daemon=True).start()

    def set_scale(scale: float) -> None:
        global CURRENT_SCALE
        CURRENT_SCALE = scale
        _post_internal("/api/ui", {"ui_scale": scale})

    def toggle_layout(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        _post_internal("/api/ui", {"toggle_layout": True})

    def send_to_desktop(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        threading.Thread(target=pin_to_desktop_layer, daemon=True).start()

    def quit_app(icon: pystray.Icon, item: pystray.MenuItem) -> None:
        STOP_EVENT.set()
        icon.stop()
        try:
            window.destroy()
        except Exception:
            pass
        os._exit(0)

    def adjust_offset(delta: float, reset: bool = False) -> None:
        payload = {"reset": True} if reset else {"delta": delta}
        _post_internal("/api/offset", payload)

    size_menu = pystray.Menu(
        pystray.MenuItem("Küçük", lambda i, m: set_scale(0.82), checked=lambda item: CURRENT_SCALE == 0.82, radio=True),
        pystray.MenuItem("Normal", lambda i, m: set_scale(1.0), checked=lambda item: CURRENT_SCALE == 1.0, radio=True),
        pystray.MenuItem("Büyük", lambda i, m: set_scale(1.12), checked=lambda item: CURRENT_SCALE == 1.12, radio=True),
    )

    tray = pystray.Icon(
        "VibeDisc",
        create_tray_icon_image(),
        "VibeDisc",
        menu=pystray.Menu(
            pystray.MenuItem("Aç / Kapat (Göster / Gizle)", toggle_widget, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Boyut", size_menu),
            pystray.MenuItem("Sözler ↔ Plak Yer Değiştir", toggle_layout),
            pystray.MenuItem(
                "Monitör Değiştir",
                switch_monitor,
                visible=lambda item: len(get_all_monitors()) > 1,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Sözleri Erken Al (+0.3 sn)", lambda i, m: adjust_offset(0.3)),
            pystray.MenuItem("Sözleri Geciktir (-0.3 sn)", lambda i, m: adjust_offset(-0.3)),
            pystray.MenuItem("Senkronu Sıfırla", lambda i, m: adjust_offset(0.0, reset=True)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Masaüstüne Sabitle", send_to_desktop),
            pystray.MenuItem("Çıkış", quit_app),
        ),
    )

    def on_shown() -> None:
        threading.Thread(target=pin_to_desktop_layer, daemon=True).start()

    window.events.shown += on_shown
    threading.Thread(target=tray.run, daemon=True).start()
    webview.start()


if __name__ == "__main__":
    main()
