"""Windows Cleaner — application entry point.

Mirror of the macOS Cleaner `MacCleanApp.swift`: bootstraps the Qt
application and shows the main window.
"""

from __future__ import annotations

import os
import sys

# Allow running this file directly (python src/main.py).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ui import MainWindow  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Windows Cleaner")
    app.setOrganizationName("Nazmul")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
