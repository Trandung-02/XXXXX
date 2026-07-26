"""
Điểm vào ứng dụng Auto Login Facebook.

Chạy:
    python main.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# Đảm bảo import được các package trong project khi chạy trực tiếp
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _set_windows_app_id() -> None:
    """
    Windows taskbar dùng AppUserModelID — nếu không set sẽ hiện icon Python.
    Phải gọi trước khi tạo cửa sổ Tk.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "AutoSendToken.AutoLoginFacebook.1.0"
        )
    except Exception:
        pass


def main() -> None:
    _set_windows_app_id()

    from controllers.main_controller import MainController
    from views.main_window import MainWindow

    controller = MainController()
    app = MainWindow(controller)
    app.mainloop()


if __name__ == "__main__":
    main()
