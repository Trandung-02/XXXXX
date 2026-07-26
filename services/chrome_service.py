"""
Service khởi tạo Google Chrome với profile riêng cho từng luồng.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager

from config import settings
from services.logger_service import LoggerService
from utils.helpers import compute_window_tile, ensure_dir, window_grid_shape


class ChromeService:
    """
    Tạo WebDriver Chrome độc lập theo profile_id.
    Mỗi token/luồng dùng một user-data-dir riêng để tránh xung đột session.
    """

    def __init__(self, logger: LoggerService | None = None) -> None:
        self.logger = logger or LoggerService()

    def profile_path(self, profile_id: str) -> Path:
        return Path(settings.PROFILES_DIR) / profile_id

    def create_driver(
        self,
        profile_id: str,
        *,
        window_slot: int = 0,
        window_count: int = 1,
    ) -> webdriver.Chrome:
        profile_dir = ensure_dir(self.profile_path(profile_id))
        self.logger.info(f"Khởi tạo Chrome profile: {profile_id}")

        # Profile hay nhớ maximize / vị trí cũ → xóa trước khi mở
        self._clear_saved_window_bounds(profile_dir)

        options = Options()
        options.add_argument(f"--user-data-dir={profile_dir}")
        options.add_argument("--profile-directory=Default")
        options.add_argument("--disable-notifications")
        options.add_argument("--disable-popup-blocking")
        options.add_argument("--disable-blink-features=AutomationControlled")
        options.add_argument("--no-first-run")
        options.add_argument("--no-default-browser-check")
        options.add_argument("--lang=vi-VN")
        # Không để Chrome tự khôi phục kích thước cửa sổ phiên trước
        options.add_argument("--disable-session-crashed-bubble")
        options.add_argument("--hide-crash-restore-bubble")
        options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
        options.add_experimental_option("useAutomationExtension", False)
        # Giữ Chrome mở sau khi script/driver kết thúc (không bị tắt theo process)
        if settings.KEEP_BROWSER_ON_SUCCESS or settings.KEEP_BROWSER_ON_FAILURE:
            options.add_experimental_option("detach", True)

        # Giảm tải RAM khi chạy nhiều luồng
        options.add_argument("--disable-dev-shm-usage")
        options.add_argument("--no-sandbox")

        tile: tuple[int, int, int, int] | None = None
        if settings.HEADLESS:
            options.add_argument("--window-size=1280,800")
        else:
            # Chia màn hình theo số luồng — không maximize chồng lên nhau
            tile = compute_window_tile(window_slot, window_count)
            x, y, width, height = tile
            options.add_argument(f"--window-position={x},{y}")
            options.add_argument(f"--window-size={width},{height}")

        if settings.CHROME_BINARY_PATH:
            options.binary_location = settings.CHROME_BINARY_PATH

        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=options)
        driver.set_page_load_timeout(settings.PAGE_LOAD_TIMEOUT)
        driver.implicitly_wait(settings.IMPLICIT_WAIT)

        if tile is not None:
            self.apply_window_tile(
                driver,
                window_slot=window_slot,
                window_count=window_count,
                retries=4,
            )

        # Ẩn navigator.webdriver cơ bản
        try:
            driver.execute_cdp_cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                {
                    "source": """
                        Object.defineProperty(navigator, 'webdriver', {
                            get: () => undefined
                        });
                    """
                },
            )
        except Exception as exc:
            self.logger.debug(f"Không gắn CDP anti-detect: {exc}")

        return driver

    def apply_window_tile(
        self,
        driver: webdriver.Chrome,
        *,
        window_slot: int,
        window_count: int,
        retries: int = 3,
    ) -> None:
        """Xếp cửa sổ vào ô lưới — gọi lại sau login nếu Chrome tự phóng to."""
        if settings.HEADLESS or driver is None:
            return
        tile = compute_window_tile(window_slot, window_count)
        self._place_window(driver, tile, window_slot, window_count, retries=retries)

    def _clear_saved_window_bounds(self, profile_dir: Path) -> None:
        """Xóa window_placement trong Preferences để Chrome không maximize theo lần trước."""
        prefs_path = profile_dir / "Default" / "Preferences"
        if not prefs_path.exists():
            return
        try:
            data = json.loads(prefs_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            changed = False
            browser = data.get("browser")
            if isinstance(browser, dict):
                for key in (
                    "window_placement",
                    "window_placement_popup",
                    "window_placement_app",
                ):
                    if key in browser:
                        browser.pop(key, None)
                        changed = True
            session = data.get("session")
            if isinstance(session, dict) and "window_placement" in session:
                session.pop("window_placement", None)
                changed = True
            if changed:
                prefs_path.write_text(
                    json.dumps(data, ensure_ascii=False),
                    encoding="utf-8",
                )
        except Exception as exc:
            self.logger.debug(f"Không xóa window_placement profile: {exc}")

    def _place_window(
        self,
        driver: webdriver.Chrome,
        tile: tuple[int, int, int, int],
        window_slot: int,
        window_count: int,
        *,
        retries: int = 3,
    ) -> None:
        """Ép kích thước/vị trí cửa sổ (Selenium + CDP), thử lại vì Chrome hay restore."""
        x, y, width, height = tile
        rows, cols = window_grid_shape(window_count)
        last_error = ""

        for attempt in range(1, max(1, retries) + 1):
            try:
                # Về trạng thái normal trước (tránh đang maximize)
                try:
                    driver.set_window_rect(x=x, y=y, width=width, height=height)
                except Exception:
                    pass

                if self._place_window_cdp(driver, x, y, width, height):
                    rect = driver.get_window_rect()
                    ok_pos = abs(int(rect.get("x", 0)) - x) <= 40
                    ok_size = abs(int(rect.get("width", 0)) - width) <= 100
                    if ok_pos and ok_size:
                        if attempt == 1:
                            self.logger.info(
                                f"Xếp Chrome slot {window_slot + 1}/{window_count} "
                                f"lưới {rows}x{cols} → ({x},{y}) {width}x{height}"
                            )
                        return
            except Exception as exc:
                last_error = str(exc)

            time.sleep(0.35)

        self.logger.warning(
            f"Xếp Chrome slot {window_slot + 1}/{window_count} "
            f"có thể chưa khớp — thử đặt ({x},{y}) {width}x{height}"
            + (f": {last_error}" if last_error else "")
        )

    @staticmethod
    def _place_window_cdp(
        driver: webdriver.Chrome,
        x: int,
        y: int,
        width: int,
        height: int,
    ) -> bool:
        """Dùng CDP Browser.setWindowBounds — chắc hơn set_window_rect trên Windows."""
        try:
            info = driver.execute_cdp_cmd("Browser.getWindowForTarget", {})
            window_id = info.get("windowId")
            if window_id is None:
                return False
            driver.execute_cdp_cmd(
                "Browser.setWindowBounds",
                {
                    "windowId": window_id,
                    "bounds": {
                        "left": int(x),
                        "top": int(y),
                        "width": int(width),
                        "height": int(height),
                        "windowState": "normal",
                    },
                },
            )
            return True
        except Exception:
            return False

    def delete_profile(self, profile_id: str) -> tuple[bool, str]:
        """
        Xóa thư mục Chrome profile (cookie/session lưu cục bộ).
        Dùng khi tài khoản lỗi để lần chạy sau inject cookie sạch.
        """
        profile_dir = self.profile_path(profile_id)
        if not profile_dir.exists():
            return True, "Không có profile cookie để xóa"

        try:
            shutil.rmtree(profile_dir)
            self.logger.info(f"Đã xóa Chrome profile: {profile_id}")
            return True, f"Đã xóa cookie/profile ({profile_id})"
        except PermissionError:
            return (
                False,
                "Không xóa được — đóng cửa sổ Chrome của tài khoản này rồi thử lại",
            )
        except Exception as exc:
            return False, f"Xóa cookie thất bại: {exc}"

    @staticmethod
    def safe_quit(driver: webdriver.Chrome | None) -> None:
        """Đóng driver an toàn, không ném lỗi ra ngoài."""
        if driver is None:
            return
        try:
            driver.quit()
        except Exception:
            try:
                driver.close()
            except Exception:
                pass
