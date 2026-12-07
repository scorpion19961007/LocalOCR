"""Native display coordinates and an isolated HWND-to-BMP command."""
import ctypes as C
from ctypes import wintypes as W
import os
import struct
import sys

USER = C.WinDLL("user32", use_last_error=True)
GDI = C.WinDLL("gdi32", use_last_error=True)
MAX_PIXELS = 32_000_000
MONITOR_PROC = C.WINFUNCTYPE(W.BOOL, W.HANDLE, W.HDC, C.POINTER(W.RECT), W.LPARAM)
WINDOW_PROC = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)


def typed(dll, name, output, *args):
    fn = getattr(dll, name)
    fn.restype, fn.argtypes = output, list(args)
    return fn


def monitor_rects():
    class Info(C.Structure):
        _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("work", W.RECT),
                    ("flags", W.DWORD), ("name", W.WCHAR * 32)]

    info = typed(USER, "GetMonitorInfoW", W.BOOL, W.HANDLE, C.POINTER(Info))
    items = {}

    @MONITOR_PROC
    def visit(handle, _dc, _box, _data):
        entry = Info()
        entry.size = C.sizeof(entry)
        if info(handle, C.byref(entry)):
            a = entry.monitor
            items[entry.name.casefold()] = (a.left, a.top, a.right - a.left, a.bottom - a.top)
        return True

    if not typed(USER, "EnumDisplayMonitors", W.BOOL, W.HDC, C.POINTER(W.RECT), MONITOR_PROC, W.LPARAM)(
            None, None, visit, 0):
        raise OSError("无法枚举 Windows 显示器。")
    return items


def pointer():
    point = W.POINT()
    if not USER.GetPhysicalCursorPos(C.byref(point)):
        raise OSError("无法获取鼠标物理坐标。")
    return point.x, point.y


def window_pid(hwnd):
    pid = W.DWORD()
    typed(USER, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))(hwnd, C.byref(pid))
    return pid.value


def windows():
    visible = typed(USER, "IsWindowVisible", W.BOOL, W.HWND)
    title = typed(USER, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
    iconic = typed(USER, "IsIconic", W.BOOL, W.HWND)
    entries = []

    @WINDOW_PROC
    def visit(hwnd, _):
        if visible(hwnd):
            buf = C.create_unicode_buffer(512)
            if title(hwnd, buf, len(buf)):
                pid = window_pid(hwnd)
                if pid and pid != os.getpid():
                    entries.append((int(hwnd), pid, buf.value, bool(iconic(hwnd))))
        return True

    typed(USER, "EnumWindows", W.BOOL, WINDOW_PROC, W.LPARAM)(visit, 0)
    return entries


def snapshot_window(hwnd, pid):
    if not typed(USER, "IsWindow", W.BOOL, W.HWND)(hwnd) or window_pid(hwnd) != pid:
        raise OSError("选定窗口已关闭或变更。")
    if typed(USER, "IsIconic", W.BOOL, W.HWND)(hwnd) or not typed(USER, "IsWindowVisible", W.BOOL, W.HWND)(hwnd):
        raise OSError("请先恢复最小化或隐藏的窗口。")
    affinity = W.DWORD()
    if typed(USER, "GetWindowDisplayAffinity", W.BOOL, W.HWND, C.POINTER(W.DWORD))(hwnd, C.byref(affinity)) and affinity.value:
        raise OSError("该窗口启用了捕获保护。")
    box = W.RECT()
    if not typed(USER, "GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT))(hwnd, C.byref(box)):
        raise OSError("读取窗口大小失败。")
    width, height = box.right - box.left, box.bottom - box.top
    if width < 1 or height < 1 or width * height > MAX_PIXELS:
        raise OSError("窗口尺寸无效或超过 3200 万像素。")

    dc = typed(GDI, "CreateCompatibleDC", W.HDC, W.HDC)(None)
    if not dc:
        raise OSError("创建窗口截图缓冲失败。")
    image_bytes = width * height * 4
    info_bytes = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, image_bytes, 0, 0, 0, 0)
    info = C.create_string_buffer(info_bytes)
    bits = C.c_void_p()
    select = typed(GDI, "SelectObject", W.HANDLE, W.HDC, W.HANDLE)
    bitmap = old = None
    try:
        bitmap = typed(GDI, "CreateDIBSection", W.HBITMAP, W.HDC, C.c_void_p, W.UINT,
                       C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)(dc, info, 0, C.byref(bits), None, 0)
        if not bitmap:
            raise OSError("创建目标位图失败。")
        old = select(dc, bitmap)
        if not old:
            raise OSError("绑定目标位图失败。")
        render = typed(USER, "PrintWindow", W.BOOL, W.HWND, W.HDC, W.UINT)
        # Composited windows first; the documented full-window flag is the fallback.
        C.memset(bits, 0, image_bytes)
        ok = render(hwnd, dc, 2)
        if not ok:
            C.memset(bits, 0, image_bytes)
            ok = render(hwnd, dc, 0)
        if not ok:
            raise OSError("该窗口不支持原生窗口抓取。")
        pixels = C.string_at(bits, image_bytes)
        if all(pixels[i::4].count(0) == width * height for i in range(3)):
            raise OSError("窗口只返回了黑帧，未接收该图。")
        header = struct.pack("<2sIHHI", b"BM", 54 + image_bytes, 0, 0, 54)
        return header + info_bytes + pixels
    finally:
        if old:
            select(dc, old)
        if bitmap:
            typed(GDI, "DeleteObject", W.BOOL, W.HANDLE)(bitmap)
        typed(GDI, "DeleteDC", W.BOOL, W.HDC)(dc)


if __name__ == "__main__":
    try:
        typed(USER, "SetProcessDpiAwarenessContext", W.BOOL, C.c_void_p)(C.c_void_p(-4))
        sys.stdout.buffer.write(snapshot_window(int(sys.argv[1]), int(sys.argv[2])))
    except (OSError, ValueError, IndexError) as exc:
        sys.stderr.buffer.write(str(exc).encode("utf-8"))
        raise SystemExit(1)
