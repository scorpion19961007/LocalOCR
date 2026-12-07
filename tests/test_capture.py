"""Windows single-screen real-frame, UI and native global hotkey integration checks."""
import ctypes as C
import math
from pathlib import Path
import sys
import tempfile
import time
from uuid import uuid4

from PySide6.QtCore import QMimeData, QPoint, QProcess, QRect, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QCursor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app.capture import windows
from app.capture.region import Frame, all_screens, between, compose
from app.hotkeys import REGISTER, UNREGISTER, chord, normalize
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until

ROOT = Path(__file__).resolve().parents[1]
GREEN = QColor("#38a16a")


def fixture_widget(title, *, topmost=False):
    widget = QWidget()
    if topmost:
        widget.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
    widget.setWindowTitle(title)
    widget.setStyleSheet("background: #38a16a")
    widget.setGeometry(100, 120, 420, 300)
    widget.show()
    widget.raise_()
    return widget


def machine_hotkey(value):
    modifiers, key = value
    keys = [code for bit, code in ((2, 0x11), (1, 0x12), (4, 0x10)) if modifiers & bit] + [key]
    if any(windows.USER.GetAsyncKeyState(code) & 0x8000 for code in keys):
        raise RuntimeError("Release keyboard modifiers before the native hotkey test")
    extended = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E}
    for code in keys:
        windows.USER.keybd_event(code, 0, int(code in extended), 0)
    for code in reversed(keys):
        windows.USER.keybd_event(code, 0, 2 | int(code in extended), 0)


def fixture(title):
    app = QApplication(["window-fixture"])
    widget = fixture_widget(title)
    if "--protected" in sys.argv:
        affinity = windows.typed(windows.USER, "SetWindowDisplayAffinity", C.c_int, C.c_void_p, C.c_ulong)
        if not affinity(int(widget.winId()), 0x11):
            return 2
    QTimer.singleShot(45000, app.quit)
    return app.exec()


def desktop(app, win):
    here = QPoint(180, 200)
    QCursor.setPos(here)
    frames = all_screens()
    assert len(frames) >= 1
    local = frames[0].screen
    print(f"DISPLAY {local.name()}: physical={frames[0].box.getRect()} Qt={local.geometry().getRect()} DPR={local.devicePixelRatio()}")
    board = fixture_widget("阶段2截图像素真值", topmost=True)
    assert QTest.qWaitForWindowExposed(board, 3000)
    until(app, lambda: all_screens()[0].image.pixelColor(*windows.pointer()) == GREEN, "test color not visible on real desktop")
    clipboard_seq = windows.USER.GetClipboardSequenceNumber()
    win.source.setPlainText("unchanged")
    win.inputs.screen()
    until(app, lambda: win.inputs.region is not None, "region overlay did not open")
    overlay = win.inputs.region.views[0]
    assert QTest.qWaitForWindowExposed(overlay, 3000)
    assert overlay.size() == local.geometry().size()

    def step(kind, point):
        QCursor.setPos(overlay.mapToGlobal(point))
        real = QPoint(*windows.pointer())
        if kind == "move":
            QTest.mouseMove(overlay, point)
        else:
            click = QTest.mousePress if kind == "down" else QTest.mouseRelease
            click(overlay, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        return real

    start = step("down", QPoint(165, 185))
    step("move", QPoint(247, 244))
    end = step("up", QPoint(247, 244))
    session = win.inputs.region
    assert session.box == between(start, end)
    assert session.cursor == end, "loupe cursor was not tracked"
    corner = session.box.bottomRight()
    step("down", QPoint(247, 244))
    step("move", QPoint(260, 255))
    expected_end = step("up", QPoint(260, 255))
    assert session.box == between(start, expected_end) and corner != expected_end
    grab_mid = step("down", QPoint(205, 220))
    step("move", QPoint(211, 226))
    drop_mid = step("up", QPoint(211, 226))
    delta = drop_mid - grab_mid
    assert session.box == between(start, expected_end).translated(delta)
    QTest.keyClick(overlay, Qt.Key.Key_Return)
    until(app, lambda: len(win.inputs.images) == 1 and win.inputs.region is None, "Enter did not submit")
    image = win.inputs.images[0][1]
    assert image.size() == between(start, expected_end).size()
    assert all(image.pixelColor(x, y) == GREEN for x,y in ((0, 0), (2, 1), (image.width()-1, image.height()-1)))
    assert win.source.toPlainText() == "unchanged"
    print(f"PASS real selected/edge-resized 150% DPI screenshot pixels: {image.width()}×{image.height()}")

    open_ms, esc_ms = [], []
    for _ in range(30):
        t = time.perf_counter()
        win.inputs.screen()
        until(app, lambda: win.inputs.region is not None, "overlay not ready")
        overlay = win.inputs.region.views[0]
        assert QTest.qWaitForWindowExposed(overlay, 3000)
        open_ms.append(1000*(time.perf_counter()-t))
        t = time.perf_counter()
        QTest.keyClick(overlay, Qt.Key.Key_Escape)
        assert not overlay.isVisible() and win.inputs.region is None
        esc_ms.append(1000*(time.perf_counter()-t))
    assert len(win.inputs.images) == 1 and windows.USER.GetClipboardSequenceNumber() == clipboard_seq
    def p95(vals):
        return sorted(vals)[math.ceil(len(vals)*.95)-1]
    print(f"PASS Esc without image/clipboard side effects; n=30, open p95={p95(open_ms):.1f} ms, Esc p95={p95(esc_ms):.1f} ms")

    QCursor.setPos(here)
    board.raise_()
    board.activateWindow()
    app.processEvents()
    win.inputs.screen(False)
    until(app, lambda: len(win.inputs.images) == 1 and win.inputs.images[0][0] == "全屏截图",
          "fullscreen did not replace previous input")
    full = win.inputs.images[0][1]
    assert full.size() == frames[0].box.size()
    assert full.pixelColor(*windows.pointer()) == GREEN
    board.close()
    print("PASS physical full-screen capture replaces previous input")


def window_test(app, win):
    for protected in (False, True):
        title = "Local OCR fixture " + uuid4().hex
        worker = QProcess()
        worker.setWorkingDirectory(str(ROOT))
        args = ["-m", "tests.test_capture", "--fixture", title] + (["--protected"] if protected else [])
        worker.start(sys.executable, args)
        try:
            def found():
                return next((e for e in windows.windows() if e[2] == title), None)
            until(app, found, "test window not enumerated")
            hwnd, pid, _, _ = found()
            errors = []
            win.inputs.notice.connect(errors.append)
            try:
                win.inputs.capture_window(hwnd, pid)
                until(app, lambda: win.inputs.worker._process is None and len(errors) >= 2,
                      "native capture did not complete", 8)
                if protected:
                    assert "捕获保护" in errors[-1] or "黑帧" in errors[-1], errors
                    print("PASS protected-window refusal")
                    continue
                assert win.inputs.images[0][0] == "窗口截图", errors
                frame = win.inputs.images[0][1]
                assert frame.pixelColor(frame.width()//2, frame.height()//2) == GREEN, frame.size()
                windows.typed(windows.USER,"ShowWindow", C.c_int,C.c_void_p,C.c_int)(hwnd, 6)
                until(app,lambda: found() and found()[3], "fixture not minimized")
                win.inputs.capture_window(hwnd, pid)
                until(app, lambda: win.inputs.worker._process is None and len(errors) >= 4,
                      "minimized case did not complete", 8)
                assert "最小化" in errors[-1] and win.inputs.images[0][1] == frame
                print(f"PASS selected HWND uses native window pixels; minimized window leaves last input intact ({frame.width()}×{frame.height()})")
            finally:
                win.inputs.notice.disconnect(errors.append)
        finally:
            worker.kill()
            worker.waitForFinished(3000)


def remaining(app, win, settings, scratch):
    path = ROOT / "work" / "samples" / "general_ocr_002.png"
    before = windows.USER.GetClipboardSequenceNumber()
    win.inputs.files([str(path)])
    assert win.inputs.images[0][1].size().width() == 896
    invalid = Path(scratch) / "broken.png"
    invalid.write_bytes(b"not a png")
    win.inputs.files([str(path), str(invalid)])
    assert len(win.inputs.images) == 1 and "无效" in win.state_label.text()
    urls = QMimeData()
    urls.setUrls([QUrl.fromLocalFile(str(path))])
    win.source.insertFromMimeData(urls)
    assert win.inputs.images[0][0] == path.name
    mime = QMimeData()
    mime.setImageData(QImage(str(path)))
    win.source.insertFromMimeData(mime)
    assert win.inputs.images[0][0] == "粘贴图片"
    native = app.clipboard().image()
    win.inputs.clipboard()
    if native.isNull():
        assert "没有图片" in win.state_label.text()
        print("PASS import, local file drop, image MIME paste and native clipboard no-image path")
    else:
        assert win.inputs.images[0][0] == "剪贴板图片" and win.inputs.images[0][1].size() == native.size()
        print("PASS import, local file drop, image MIME paste and native clipboard image read")
    assert windows.USER.GetClipboardSequenceNumber() == before

    hotkeys = win.hotkeys
    original = settings.value.hotkeys.copy()
    proposed = original | {"show": "Ctrl+Alt+Shift+F6", "region": "Ctrl+Alt+Shift+F7"}
    hotkeys.replace(proposed, lambda change: settings.save(hotkeys=change))
    assert Settings(settings.path).value.hotkeys == normalize(proposed)
    reserved = chord("Ctrl+Alt+Shift+F8")
    assert REGISTER(None, 0xBFFE, reserved[0], reserved[1]), "test reservation unavailable"
    try:
        try:
            hotkeys.replace(proposed | {"screen": "Ctrl+Alt+Shift+F8"},
                            lambda change: settings.save(hotkeys=change))
        except OSError:
            assert Settings(settings.path).value.hotkeys == normalize(proposed)
        else:
            raise AssertionError("expected actual Win32 conflict")
        win.hide()
        machine_hotkey(chord(proposed["show"]))
        until(app, win.isVisible, "real WM_HOTKEY did not restore main window")
        first = len(win.inputs.images)
        machine_hotkey(chord(proposed["region"]))
        until(app, lambda: win.inputs.region is not None, "real hotkey did not open region mode")
        assert QTest.qWaitForWindowExposed(win.inputs.region.views[0], 3000)
        machine_hotkey((0, 0x1B))
        until(app, lambda: win.inputs.region is None, "actual Escape did not close foreground overlay")
        assert len(win.inputs.images) == first
    finally:
        UNREGISTER(None, 0xBFFE)
    try:
        hotkeys.replace(original, lambda change: settings.save(hotkeys=change))
    except OSError as exc:
        assert Settings(settings.path).value.hotkeys == normalize(proposed)
        assert chord(proposed["show"]) in hotkeys.bindings
        print("PASS busy system default is reported on restore; previous binding kept:", exc)
    else:
        assert Settings(settings.path).value.hotkeys == original
        print("PASS default restore")
    print("PASS real native WM_HOTKEY, foreground Escape, persistence and conflict rollback")


def coordinate_only():
    a, b = QImage(4, 4, QImage.Format.Format_RGB32), QImage(6, 6, QImage.Format.Format_RGB32)
    a.fill(Qt.GlobalColor.red)
    b.fill(Qt.GlobalColor.blue)
    frame = compose([Frame(None, QRect(-4, -1, 4, 4), a), Frame(None, QRect(0, 0, 6, 6), b)], QRect(-2, -1, 5, 4))
    assert frame.pixelColor(0, 0) == QColor(Qt.GlobalColor.red)
    assert frame.pixelColor(4, 0) == QColor(Qt.GlobalColor.white)
    assert frame.pixelColor(4, 1) == QColor(Qt.GlobalColor.blue)
    print("PASS coordinate unit check: negative origin and uncovered gap (not monitor hardware verification)")


def main():
    if "--fixture" in sys.argv:
        return fixture(sys.argv[sys.argv.index("--fixture") + 1])
    app = QApplication(["test_capture"])
    app.setApplicationName("LocalOCR")
    app.setQuitOnLastWindowClosed(False)
    original_mouse = QCursor.pos()
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as scratch:
        settings = Settings(Path(scratch) / "settings.json")
        settings.save(auto_ocr=False, auto_copy=False, confirm_region=True)
        win = MainWindow(settings, app_icon())
        print("Default hotkeys busy on this machine:", win.hotkeys.inactive())
        win.show()
        try:
            coordinate_only()
            desktop(app, win)
            window_test(app, win)
            remaining(app, win, settings, scratch)
            win.inputs.clear()
            win.source.clear()
            win.reveal()
            if "--screenshot" in sys.argv:
                app.processEvents()
                assert win.grab().save(str(ROOT / "outputs" / "LocalOCR-截图阶段.png"))
        finally:
            QCursor.setPos(original_mouse)
            win.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
