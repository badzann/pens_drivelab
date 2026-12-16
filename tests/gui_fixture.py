"""Pembersihan Dashboard pada thread GUI untuk uji tanpa app.exec()."""

import gc
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent

from dashboard import Dashboard


def close_dashboard(win):
    win.close()
    win.deleteLater()
    # processEvents() saja tidak menjamin DeferredDelete diproses tanpa app.exec().
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()
    gc.collect()


@contextmanager
def dashboard_window(tmp):
    """Isolasi kalibrasi dan keluaran, lalu tutup jendela meski assertion gagal."""
    with patch("dashboard.ROOT", Path(tmp)):
        win = Dashboard()
        try:
            win.output = Path(tmp)
            yield win
        finally:
            close_dashboard(win)
