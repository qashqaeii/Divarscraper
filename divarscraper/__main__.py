from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMainWindow, QPushButton, QStackedWidget, QVBoxLayout, QWidget
import sys

PAGES = ["میز کار", "استخراج از دیوار", "نتایج", "تاریخچه", "بازاریابی", "کیف پول", "تنظیمات"]

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("دیوار اسکرپر | Divarscraper")
        self.resize(1200, 760)
        shell = QWidget()
        self.setCentralWidget(shell)
        layout = QHBoxLayout(shell)
        self.pages = QStackedWidget()
        menu = QListWidget()
        menu.setFixedWidth(230)
        menu.addItems(PAGES)
        menu.currentRowChanged.connect(self.pages.setCurrentIndex)
        for name in PAGES:
            page = QWidget()
            content = QVBoxLayout(page)
            heading = QLabel(name)
            heading.setObjectName("heading")
            content.addWidget(heading)
            if name == "استخراج از دیوار":
                for placeholder in ("شهر", "محله", "دسته‌بندی", "عبارت جست‌وجو"):
                    field = QLineEdit()
                    field.setPlaceholderText(placeholder)
                    content.addWidget(field)
                note = QLabel("موتور استخراج هنوز متصل نشده است؛ شروع استخراج غیرفعال است.")
                content.addWidget(note)
                start = QPushButton("شروع استخراج (در دست توسعه)")
                start.setEnabled(False)
                content.addWidget(start)
            else:
                content.addWidget(QLabel("این بخش در مراحل بعدی به سرویس وب‌اسکرپر متصل می‌شود."))
            content.addStretch()
            self.pages.addWidget(page)
        layout.addWidget(menu)
        layout.addWidget(self.pages, 1)
        menu.setCurrentRow(0)
        self.setStyleSheet("""
            QWidget { background: #101827; color: #e8eef8; font-family: 'Vazirmatn', 'Segoe UI'; font-size: 14px; }
            QListWidget { background: #172337; border: none; padding: 16px 8px; }
            QListWidget::item { padding: 15px; border-radius: 10px; }
            QListWidget::item:selected { background: #254569; }
            QLabel#heading { font-size: 24px; font-weight: 700; margin-bottom: 24px; }
            QLineEdit { background: #1c2b40; padding: 13px; border: 1px solid #33455f; border-radius: 9px; }
            QPushButton { padding: 14px; border-radius: 9px; background: #2d658e; }
            QPushButton:disabled { background: #303e51; color: #98a5b8; }
        """)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

def main():
    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    window = MainWindow()
    window.show()
    return app.exec()

if __name__ == "__main__":
    raise SystemExit(main())
