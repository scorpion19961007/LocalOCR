"""Read, reopen and manage local OCR records."""
from datetime import datetime
import sqlite3

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout
)

from app.settings import ENGINES

DB_ERRORS = (ValueError, OSError, sqlite3.Error)


class HistoryDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.history = window.history
        self.chosen = None
        self.setWindowTitle("本地识别历史")
        self.resize(800, 550)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索原文或译文")
        layout.addWidget(self.search)
        panes = QSplitter(Qt.Orientation.Horizontal)
        self.listing = QListWidget()
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        panes.addWidget(self.listing)
        panes.addWidget(self.preview)
        panes.setSizes([280, 500])
        layout.addWidget(panes, 1)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        row = QHBoxLayout()
        for label, callback in (("打开", self.reopen), ("删除选中", self.delete), ("清空历史", self.clear),
                                ("关闭", self.reject)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        layout.addLayout(row)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.refresh)
        self.search.textChanged.connect(lambda: self.timer.start(180))
        self.listing.itemSelectionChanged.connect(self.show_record)
        self.listing.itemDoubleClicked.connect(lambda _item: self.reopen())
        self.refresh()

    def refresh(self):
        self.listing.clear()
        try:
            records = self.history.list(self.search.text().strip())
            for result in records:
                time = datetime.fromisoformat(result["created"]).astimezone().strftime("%m-%d %H:%M:%S")
                model = ENGINES.get(result["engine"], result["engine"])
                snippet = " ".join(result["snippet"].split())
                item = QListWidgetItem(f"{time} · {model} / {result['device'].upper()}\n{snippet}")
                item.setData(Qt.ItemDataRole.UserRole, result["id"])
                self.listing.addItem(item)
            self.hint.setText(f"匹配 {len(records)} 条（最多显示 200 条）；历史只保存文字及表格，不保存原图。")
        except DB_ERRORS:
            self.hint.setText("读取历史失败，数据库未被覆盖。")

    def current(self):
        item = self.listing.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def show_record(self):
        self.preview.clear()
        try:
            item = self.history.load(self.current()) if self.current() else None
            if item:
                self.preview.setPlainText(item["source"] + (
                    "\n\n—— 译文 ——\n" + item["translation"] if item["translation"] else ""))
        except DB_ERRORS:
            self.hint.setText("读取该条历史失败。")

    def reopen(self):
        try:
            self.chosen = self.history.load(self.current()) if self.current() else None
            if self.chosen:
                self.accept()
        except DB_ERRORS:
            self.hint.setText("打开该条历史失败。")

    def delete(self):
        key = self.current()
        if key and QMessageBox.question(self, "删除历史", "删除选中的记录？") == QMessageBox.StandardButton.Yes:
            try:
                self.history.delete(key)
                self.refresh()
            except DB_ERRORS:
                self.hint.setText("删除失败，历史未变更。")

    def clear(self):
        if QMessageBox.question(self, "清空历史", "删除所有已保存的识别及翻译历史？") == QMessageBox.StandardButton.Yes:
            try:
                self.history.clear()
                self.refresh()
            except DB_ERRORS:
                self.hint.setText("清空失败，历史未变更。")
