"""Literal document editing helpers; use Qt's undo stack."""
import ctypes as C
from ctypes import wintypes as W
import re

from PySide6.QtGui import QTextCursor, QTextDocument
from PySide6.QtWidgets import QDialog, QFormLayout, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton

MAP = C.WinDLL("kernel32", use_last_error=True).LCMapStringEx
MAP.argtypes = (W.LPCWSTR, W.DWORD, W.LPCWSTR, C.c_int, W.LPWSTR, C.c_int,
                C.c_void_p, C.c_void_p, C.c_ssize_t)


def map_chinese(text, traditional):
    flag = 0x04000000 if traditional else 0x02000000
    if not text:
        return text
    size = MAP("zh-TW" if traditional else "zh-CN", flag, text, -1, None, 0, None, None, 0)
    if size < 1:
        raise OSError("Windows 简繁映射失败。")
    result = C.create_unicode_buffer(size)
    if not MAP("zh-TW" if traditional else "zh-CN", flag, text, -1, result, size, None, None, 0):
        raise OSError("Windows 简繁映射失败。")
    return result.value


TO_FULL = {i: i + 0xFEE0 for i in range(0x21, 0x7F)} | {32: 0x3000}
TO_HALF = {v: k for k, v in TO_FULL.items()}


def edit(editor, change, *, whole=False):
    cursor = editor.textCursor()
    if whole or not cursor.hasSelection():
        cursor.select(QTextCursor.SelectionType.Document)
    text = cursor.selectedText().replace("\u2029", "\n")
    new = change(text)
    if new != text:
        cursor.beginEditBlock()
        cursor.insertText(new)
        cursor.endEditBlock()
        editor.setTextCursor(cursor)


def find_dialog(editor):
    dialog = QDialog(editor.window())
    dialog.setWindowTitle("查找 / 替换原文")
    layout = QFormLayout(dialog)
    needle, replacement = QLineEdit(), QLineEdit()
    note = QLabel("按文字匹配，不使用正则表达式。")
    layout.addRow("查找", needle)
    layout.addRow("替换为", replacement)
    layout.addRow(note)

    def find():
        value = needle.text()
        if not value:
            return
        flags = QTextDocument.FindFlag.FindCaseSensitively
        if not editor.find(value, flags):
            prior = editor.textCursor()
            editor.moveCursor(QTextCursor.MoveOperation.Start)
            if not editor.find(value, flags):
                editor.setTextCursor(prior)
                note.setText("未找到。")
                return
        note.setText("已定位。")

    def replace_all():
        value = needle.text()
        if value:
            count = editor.toPlainText().count(value)
            if count:
                edit(editor, lambda text: text.replace(value, replacement.text()), whole=True)
            note.setText(f"替换了 {count} 处。")

    for label, fn in (("查找下一处", find), ("替换全部", replace_all), ("关闭", dialog.accept)):
        button = QPushButton(label)
        button.clicked.connect(fn)
        layout.addRow(button)
    dialog.exec()


def menu(editor):
    result = QMenu(editor)

    def run(fn):
        try:
            edit(editor, fn)
        except OSError as exc:
            QMessageBox.warning(editor, "文本工具", str(exc))

    result.addAction("查找 / 替换", lambda: find_dialog(editor))
    for caption, fn in (
        ("折叠多余空格", lambda t: re.sub(r"[ \t\u3000]{2,}", " ", t)),
        ("折叠空行", lambda t: re.sub(r"\n(?:[ \t]*\n)+", "\n", t)),
        ("合并段落", lambda t: "\n\n".join(re.sub(r"\s*\n\s*", " ", p) for p in re.split(r"\n\s*\n", t))),
        ("转简体", lambda t: map_chinese(t, False)),
        ("转繁体", lambda t: map_chinese(t, True)),
        ("ASCII 转全角", lambda t: t.translate(TO_FULL)),
        ("全角 ASCII 转半角", lambda t: t.translate(TO_HALF)),
    ):
        action = result.addAction(caption)
        action.triggered.connect(lambda _checked=False, fn=fn: run(fn))

    wrap = result.addAction("自动换行")
    wrap.setCheckable(True)
    wrap.setChecked(True)
    wrap.toggled.connect(lambda enabled: editor.setLineWrapMode(
        QPlainTextEdit.LineWrapMode.WidgetWidth if enabled else QPlainTextEdit.LineWrapMode.NoWrap))

    def font():
        value, ok = QInputDialog.getInt(editor, "原文字号", "像素", max(15, editor.font().pixelSize()), 9, 36)
        if ok:
            editor.setStyleSheet(f"font-size: {value}px;")

    result.addAction("调整字号", font)
    return result
