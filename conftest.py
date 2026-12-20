import pytest


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        yield app
        from PySide6.QtCore import QCoreApplication, QEvent
        from shiboken6 import delete, isValid
        import gc
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
        for widget in app.topLevelWidgets():
            if isValid(widget):
                delete(widget)
        app.clipboard().clear()
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        delete(app)
