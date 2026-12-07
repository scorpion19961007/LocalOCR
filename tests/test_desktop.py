"""Interactive Windows/Qt smoke test; no Paddle imports or mock recognition."""
from pathlib import Path
import sys
import tempfile
import time

from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QSystemTrayIcon

from app.settings import Settings
from app.system import Instance
from app.ui.window import MainWindow, app_icon
from app.workers.tasks import State, Tasks


def until(app, ok, message, seconds=5):
    end = time.monotonic() + seconds
    while not ok() and time.monotonic() < end:
        app.processEvents()
        QTest.qWait(10)
    assert ok(), message


def main():
    root = Path(__file__).resolve().parents[1]
    app = QApplication(["test_desktop"])
    app.setApplicationName("LocalOCR")
    app.setQuitOnLastWindowClosed(False)
    captured = []
    with tempfile.TemporaryDirectory(dir=root / "work") as scratch:
        p = Path(scratch) / "settings.json"
        config = Settings(p)
        config.save(theme="light")
        assert Settings(p).value.theme == "light"
        try:
            config.save(no_such_key=True)
        except TypeError:
            pass
        else:
            raise AssertionError("unknown settings key was accepted")
        corrupt = Path(scratch) / "corrupt.json"
        corrupt.write_text("broken", encoding="utf-8")
        invalid = Settings(corrupt)
        assert invalid.error and corrupt.read_text(encoding="utf-8") == "broken"
        corrupt.write_text('{"theme":[]}', encoding="utf-8")
        assert Settings(corrupt).error
        try:
            config.save(theme="invalid")
        except ValueError:
            pass
        else:
            raise AssertionError("invalid theme was accepted")
        print("PASS settings atomic storage and corrupt-file preservation")

        icon = app_icon()
        win = MainWindow(config, icon)
        win.show()
        until(app, win.isVisible, "window hidden")
        assert QTest.qWaitForWindowExposed(win, 3000)
        assert not win.source.isReadOnly() and win.translation.isReadOnly()
        assert win.splitter.count() == 2 and min(win.splitter.sizes()) > 0
        fixed = win.splitter.sizes()
        win.splitter.moveSplitter(fixed[0] - 50, 1)
        assert win.splitter.sizes()[0] < fixed[0] and win.splitter.handleWidth() == 12
        win.splitter.setSizes(fixed)
        win.source.setFocus()
        QTest.keyClicks(win.source, "document")
        assert win.source.toPlainText() == "document" and win.count_label.text() == "8 字符"
        win.source.undo()
        assert not win.source.toPlainText()
        win.model.setCurrentIndex(win.model.findData("structure"))
        assert Settings(p).value.model == "structure"
        win.model.setCurrentIndex(win.model.findData("vl"))
        assert Settings(p).value.model == "vl"
        win.model.setCurrentIndex(win.model.findData("ocr"))
        assert Settings(p).value.model == "ocr"
        print("PASS native split panes, editing/undo, read-only translation and 3 model preferences")

        def snap(name):
            app.processEvents()
            target = root / "outputs" / name
            assert win.grab().save(str(target))
            captured.append(target.name)
        if "--screenshots" in sys.argv:
            win.state_label.setText("就绪 · 当前界面不会加载 OCR 模型")
            snap("LocalOCR-日间.png")

        def change_dialog():
            dialog = QApplication.activeModalWidget()
            assert isinstance(dialog, QDialog)
            combo = dialog.findChild(QComboBox)
            combo.setCurrentIndex(combo.findData("dark"))
            dialog.findChild(QCheckBox).setChecked(True)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
        QTimer.singleShot(40, change_dialog)
        win.open_settings()
        assert Settings(p).value.theme == "dark"
        assert Settings(p).value.start_minimized
        assert app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        assert "#171c21" in win.centralWidget().styleSheet()
        if "--screenshots" in sys.argv:
            snap("LocalOCR-夜间.png")
        win.apply_theme("system")
        system_scheme = app.styleHints().colorScheme()
        win.apply_theme("light")
        assert app.styleHints().colorScheme() == Qt.ColorScheme.Light
        win.apply_theme("system")
        assert app.styleHints().colorScheme() == system_scheme
        print("PASS live day/night/system theme and real Settings dialog persistence")

        if QSystemTrayIcon.isSystemTrayAvailable():
            assert win.tray is not None and win.tray.isVisible()
            win.close()
            assert not win.isVisible() and win.tray.isVisible()
            action = win.tray.contextMenu().actions()[0]
            action.trigger()
            assert win.isVisible()
            print("PASS Windows tray registration, hide-on-close and tray reveal action")
        else:
            raise AssertionError("Windows tray was not available in this desktop session")

        server = Instance(p)
        assert server.start()
        secondary = QProcess()
        events = []
        server.activate.connect(lambda: events.append("activate"))
        secondary.start(sys.executable, [str(root / "main.py"), "--settings", str(p)])
        until(
            app, lambda: secondary.state() == QProcess.ProcessState.NotRunning and events,
            "second launch did not activate first instance",
        )
        assert secondary.exitCode() == 0 and len(events) == 1
        server.close()
        assert server.start()
        server.close()
        print("PASS independent process singleton notification and lock release")

        tasks = Tasks()
        completions = []
        errors = []
        heartbeats = []
        timer = QTimer()
        timer.timeout.connect(lambda: heartbeats.append(time.monotonic()))
        timer.start(10)
        tasks.succeeded.connect(lambda job, out: completions.append((job, out)))
        tasks.failed.connect(lambda job, err: errors.append((job, err)))
        job = tasks.start(sys.executable, ["-c", "import time,sys; time.sleep(.2); print(sys.version_info.minor)"])
        until(app, lambda: len(completions) == 1, "real subprocess did not complete")
        assert tasks.state == State.SUCCEEDED and tasks.is_current(job)
        assert int(completions[0][1].strip()) == sys.version_info.minor and len(heartbeats) >= 3
        exit_job = tasks.start(sys.executable, ["-c", "raise SystemExit(37)"])
        until(app, lambda: len(errors) == 1, "nonzero exit not reported")
        assert errors[0][0] == exit_job and "37" in errors[0][1]
        timeout_job = tasks.start(sys.executable, ["-c", "import time; time.sleep(10)"], timeout_ms=50)
        until(app, lambda: len(errors) == 2 and tasks._process is None, "timeout did not retire subprocess")
        assert errors[1][0] == timeout_job and not tasks.is_current(timeout_job)
        cancelled = tasks.start(sys.executable, ["-c", "import time; time.sleep(10)"])
        tasks.cancel()
        assert tasks.state == State.CANCELLED and not tasks.is_current(cancelled)
        until(app, lambda: tasks._process is None, "cancelled subprocess still active")
        absent = tasks.start(str(Path(scratch) / "not-a-program.exe"))
        until(app, lambda: len(errors) == 3, "missing program not reported")
        assert errors[2][0] == absent and len(completions) == 1
        alive = tasks.start(sys.executable, ["-c", "import time; time.sleep(10)"])
        tasks.shutdown()
        assert not tasks.is_current(alive) and tasks._process is None
        timer.stop()
        print("PASS async real process: UI heartbeats, success, nonzero exit, timeout, cancel, startup error and shutdown")
        assert not any(name.startswith(("paddle.", "paddlex.", "paddleocr.")) for name in sys.modules)
        win.quit()
    if captured:
        print("Saved:", ", ".join(captured))


if __name__ == "__main__":
    main()
