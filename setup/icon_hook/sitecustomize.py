"""
Worm icon for every window the suite's tools open.

Python imports a module named `sitecustomize` automatically at startup if one is
on the path. The launcher adds this folder to PYTHONPATH only for the tools it
starts (and anything those start), so nothing system-wide changes and no tool
code needs editing.

It does nothing until a tool imports tkinter or PyQt5; then every Tk root window
(tool windows, matplotlib figure windows) and every Qt app gets the worm icon.
Any failure is swallowed: the icon is cosmetic and must never break a tool.
"""
import sys

_PNG = __import__("os").path.join(
    __import__("os").path.dirname(__file__), "..", "icon", "worm.png")


def _app_id():
    # Windows: own taskbar identity so the worm shows instead of python.exe's icon
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SWT.WormSuite")
        except Exception:
            pass


def _patch_tkinter(tk):
    orig_init = tk.Tk.__init__
    orig_iconphoto = tk.Wm.iconphoto

    def __init__(self, *a, **kw):
        orig_init(self, *a, **kw)
        try:
            self._worm_icon = tk.PhotoImage(master=self, file=_PNG)
            orig_iconphoto(self, True, self._worm_icon)   # True: also future Toplevels
        except Exception:
            pass

    def iconphoto(self, default=False, *images, **kw):
        # matplotlib sets its own logo on figure windows; keep the worm instead
        if getattr(self._root(), "_worm_icon", None) is not None:
            return None
        return orig_iconphoto(self, default, *images, **kw)

    tk.Tk.__init__ = __init__
    tk.Wm.iconphoto = iconphoto
    _app_id()


def _patch_qt(qtw):
    base = qtw.QApplication

    class QApplication(base):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            try:
                from PyQt5.QtGui import QIcon
                self.setWindowIcon(QIcon(_PNG))
            except Exception:
                pass

    QApplication.__name__ = QApplication.__qualname__ = "QApplication"
    qtw.QApplication = QApplication
    _app_id()


_PATCHES = {"tkinter": _patch_tkinter, "PyQt5.QtWidgets": _patch_qt}


class _Finder:
    """Patch a GUI module right after it loads, before the tool sees it."""

    def find_spec(self, name, path=None, target=None):
        if name not in _PATCHES:
            return None
        sys.meta_path.remove(self)          # find the real module the normal way
        try:
            import importlib.util
            spec = importlib.util.find_spec(name)
        finally:
            sys.meta_path.insert(0, self)
        if spec is None or spec.loader is None:
            return spec
        loader, patch = spec.loader, _PATCHES[name]
        orig_exec = loader.exec_module

        def exec_module(module):
            orig_exec(module)
            try:
                patch(module)
            except Exception:
                pass

        loader.exec_module = exec_module
        return spec


sys.meta_path.insert(0, _Finder())
