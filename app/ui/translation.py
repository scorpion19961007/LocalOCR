"""Explicit API configuration; never display a stored key."""
from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMessageBox, QPushButton

from app.translation.config import endpoint
from app.translation import credentials


def api_settings(parent):
    preferences = parent.settings.value
    dialog = QDialog(parent)
    dialog.setWindowTitle("联网翻译设置")
    dialog.setMinimumWidth(470)
    layout = QFormLayout(dialog)
    url = QLineEdit(preferences.api_url)
    url.setPlaceholderText("https://服务商/v1 或 http://127.0.0.1:端口/v1")
    model = QLineEdit(preferences.api_model)
    key = QLineEdit()
    key.setEchoMode(QLineEdit.EchoMode.Password)
    key.setPlaceholderText("留空保留；密钥不写入设置文件")
    enable = QCheckBox("允许手动将待翻译的文字发送给此接口")
    enable.setChecked(preferences.allow_api)
    note = QLabel("默认离线。自动翻译和截图翻译不调用联网接口；不会发送图片。")
    note.setWordWrap(True)
    layout.addRow(note)
    layout.addRow("接口基址", url)
    layout.addRow("模型 ID", model)
    layout.addRow("新密钥", key)
    layout.addRow(enable)
    delete = QPushButton("删除此地址的已存密钥")
    layout.addRow(delete)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    layout.addRow(buttons)

    def save():
        address, model_id = url.text().strip(), model.text().strip()
        original = None
        try:
            normalized = endpoint(address)[0] if address else ""
            if (enable.isChecked() and not (normalized and model_id)) or (key.text() and not normalized):
                raise ValueError("请填好接口地址及模型 ID。")
            if len(model_id) > 150:
                raise ValueError("模型 ID 太长。")
            # Save credentials under the exact endpoint, not under an old provider's slot.
            if key.text():
                original = credentials.get(normalized)
                credentials.set_key(normalized, key.text())
            try:
                parent.settings.save(allow_api=enable.isChecked(), api_url=address, api_model=model_id)
            except (OSError, ValueError):
                if original is not None:
                    if original:
                        credentials.set_key(normalized, original)
                    else:
                        credentials.remove(normalized)
                raise
        except (OSError, ValueError) as exc:
            QMessageBox.warning(dialog, "设置未保存", str(exc))
            return
        key.clear()
        dialog.accept()

    def erase():
        try:
            address, _ = endpoint(url.text().strip())
            credentials.remove(address)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(dialog, "密钥删除失败", str(exc))
            return
        key.clear()
        note.setText("此接口的已存密钥已删除。")

    buttons.accepted.connect(save)
    buttons.rejected.connect(dialog.reject)
    delete.clicked.connect(erase)
    return dialog.exec()
