"""Exercise real offline translation without passing any formula to the engine."""
from pathlib import Path
import tempfile

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from app.settings import Settings
from app.translation.math_text import protect
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until


FORMULA = r"$ \int_0^1 \frac{x^2}{\sqrt{1+x^3}}\,dx = \frac{2}{3}(\sqrt{2}-1) $"
EN_BEFORE = "The document is ready."
EN_AFTER = "This machine works offline."


def formulas():
    for expression in (
        FORMULA, r"$x^2$", r"\(x^2+1\)", "\\[\n\\frac{1}{3}\n\\]",
        "$$\nx^2+1\n$$", r"\begin{align*} a &= b \\ c &= d \end{align*}",
        r"\int_0^1 \frac{x^2}{\sqrt{1+x^3}}\,dx",
    ):
        guarded = protect(expression)
        assert guarded is not None and not guarded.prose, expression
    assert protect("The prices are $5 and $10.") is None
    marked = "The variable is x² + y² = z². Do not alter it."
    start = marked.index("x²")
    end = marked.index(".")
    guarded = protect(marked, [(start, end)])
    assert guarded.restore(["变量是", "请不要修改。"]) == "变量是 x² + y² = z²请不要修改。"


def main():
    formulas()
    app = QApplication([])
    with tempfile.TemporaryDirectory(dir="work") as temporary:
        settings = Settings(Path(temporary) / "settings.json")
        settings.save(auto_copy=False, auto_translate=True)
        window = MainWindow(settings, app_icon())
        try:
            window.source.setPlainText(FORMULA)
            until(app, lambda: "仅含公式" in window.translation_status.text(), "formula-only was not skipped", 10)
            assert window.translator.current is None and window.translator.tasks.available
            assert not window.translation.toPlainText()
            assert window.source.toPlainText() == FORMULA
            print("PASS exact reported LaTeX skips automatic translation without starting a worker", flush=True)

            window.source.setPlainText(EN_BEFORE + "\n\n" + FORMULA + "\n\n" + EN_AFTER)
            until(app, lambda: "已保留公式" in window.translation_status.text(), "mixed translation missing", 20)
            first, formula, last = window.translation.toPlainText().split("\n\n")
            assert "准备" in first and "离线" in last, (first, last)
            assert formula == FORMULA
            print("PASS real automatic offline translation of prose; equation unchanged", flush=True)

            settings.save(auto_translate=False)
            source = "😀  " + FORMULA
            window.source.setPlainText(source)
            fragment = r"\sqrt{1+x^3}"
            start = len(source[:source.index(fragment)].encode("utf-16-le")) // 2
            cursor = window.source.textCursor()
            cursor.setPosition(start)
            cursor.setPosition(start + len(fragment), QTextCursor.MoveMode.KeepAnchor)
            window.source.setTextCursor(cursor)
            window._translate_text(True)
            assert "仅含公式" in window.translation_status.text() and window.translator.current is None
            print("PASS manual selection inside formula is skipped (including UTF-16 position offset)", flush=True)
        finally:
            window.cleanup()


if __name__ == "__main__":
    main()
