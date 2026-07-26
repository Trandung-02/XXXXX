"""
Đổi tên hiển thị + ảnh đại diện (sau khi đã login).

Dựa trên ảnh chẩn đoán thực tế:
- Form tên cũ (facebook.com/settings?tab=account&section=name) đã chết.
  Meta chuyển sang Accounts Center → Profiles → [FB profile] → Name.
- Upload mù input[type=file] trên trang cá nhân www hay trúng ẢNH BÌA
  (thấy dialog "Your cover photo is public" / "cover photo is too small").

Luồng đúng theo Facebook Help:
1) Accounts Center → Profiles → chọn profile Facebook
2) Name / Profile picture → Upload
3) Fallback ảnh đại diện: mbasic.facebook.com (không có cover editor)
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support.ui import WebDriverWait

from config import settings
from services.logger_service import LoggerService


@dataclass
class ProfileUpdateResult:
    ok: bool
    message: str
    new_name: str = ""


class FacebookProfileService:
    """Đổi tên + ảnh đại diện qua Accounts Center / mbasic."""

    # Nhãn UI Accounts Center: EN / VI / JA (ngôn ngữ tài khoản FB)
    LABEL_NAME = ("Name", "Tên", "Your name", "Tên của bạn", "名前")
    LABEL_USERNAME = ("Username", "Tên người dùng", "ユーザーネーム")
    LABEL_PROFILE_PICTURE = (
        "Profile picture",
        "Profile Picture",
        "Ảnh đại diện",
        "Ảnh hồ sơ",
        "Picture",
        "プロフィール写真",
    )
    LABEL_AVATAR = ("Avatar", "アバター")
    LABEL_PROFILES_SECTION = (
        "Profiles and personal details",
        "Hồ sơ và thông tin cá nhân",
        "プロフィールと個人の情報",
        "Profiles",
        "Hồ sơ",
        "プロフィール",
    )

    NAME_FIRST_SELECTORS = [
        "input[name='firstname']",
        "input[name='first']",
        "input[aria-label='First name']",
        "input[aria-label='Tên']",
        "input[aria-label='名']",
        "input[placeholder='First name']",
        "input[placeholder='Tên']",
        "input[placeholder='名']",
    ]
    NAME_MIDDLE_SELECTORS = [
        "input[name='middlename']",
        "input[name='middle']",
        "input[aria-label='Middle name']",
        "input[aria-label='Tên đệm']",
        "input[aria-label='ミドルネーム']",
        "input[placeholder='Middle name']",
        "input[placeholder='Tên đệm']",
        "input[placeholder='ミドルネーム']",
    ]
    NAME_LAST_SELECTORS = [
        "input[name='lastname']",
        "input[name='last']",
        "input[aria-label='Last name']",
        "input[aria-label='Họ']",
        "input[aria-label='姓']",
        "input[placeholder='Last name']",
        "input[placeholder='Họ']",
        "input[placeholder='姓']",
    ]

    REVIEW_NAME_XPATHS = [
        "//*[@role='button' or self::button][.//span[contains(., 'Review change') or contains(., 'Review Change') or contains(., 'Xem lại thay đổi') or contains(., 'Xem lại') or contains(., '変更を確認') or contains(., '変更内容を確認')]]",
        "//*[@role='button' or self::button][contains(., 'Review change') or contains(., 'Xem lại thay đổi') or contains(., 'Xem lại') or contains(., '変更を確認') or contains(., '変更内容を確認')]",
        "//*[@role='button' or self::button][.//span[contains(., 'Confirm') or contains(., 'Xác nhận') or contains(., '確認')]]",
    ]

    SAVE_XPATHS = [
        "//*[@role='button' or self::button][.//span[normalize-space()='Save changes' or normalize-space()='Save Changes' or normalize-space()='Lưu thay đổi' or normalize-space()='変更を保存']]",
        "//*[@role='button' or self::button][.//span[normalize-space()='Save' or normalize-space()='Lưu' or normalize-space()='保存']]",
        "//*[@role='button' or self::button][normalize-space()='Save changes' or normalize-space()='Lưu thay đổi' or normalize-space()='変更を保存' or normalize-space()='Save' or normalize-space()='Lưu' or normalize-space()='保存']",
        "//*[@role='button' or self::button][.//span[normalize-space()='Confirm' or normalize-space()='Xác nhận' or normalize-space()='Done' or normalize-space()='Xong' or normalize-space()='確認' or normalize-space()='完了']]",
        "//*[@aria-label='Save' or @aria-label='Lưu' or @aria-label='保存' or @aria-label='Save changes' or @aria-label='Lưu thay đổi' or @aria-label='変更を保存']",
    ]

    PASSWORD_SELECTORS = [
        "input[name='password']",
        "input[type='password']",
        "input[aria-label='Password']",
        "input[aria-label='Mật khẩu']",
        "input[aria-label='パスワード']",
    ]

    # Tuyệt đối không click các phần tử này
    COVER_BLOCKLIST = (
        "cover photo",
        "cover",
        "ảnh bìa",
        "anh bia",
        "edit cover",
        "update cover",
        "cập nhật ảnh bìa",
        "chỉnh sửa ảnh bìa",
        "カバー写真",
        "カバーを編集",
    )

    def __init__(self, logger: LoggerService | None = None) -> None:
        self.logger = logger or LoggerService()

    # ------------------------------------------------------------------ API

    def update_profile(
        self,
        driver: WebDriver,
        user_id: str,
        new_name: str = "",
        avatar_path: str = "",
        password: str = "",
    ) -> ProfileUpdateResult:
        new_name = (new_name or "").strip()
        avatar_path = (avatar_path or "").strip()

        if avatar_path and not Path(avatar_path).is_file():
            return ProfileUpdateResult(
                False, f"File ảnh đại diện không tồn tại: {avatar_path}"
            )
        if not new_name and not avatar_path:
            return ProfileUpdateResult(True, "Không có tên/ảnh mới để cập nhật")

        done: list[str] = []
        problems: list[str] = []
        final_name = ""

        try:
            if new_name:
                name_result = self._change_name(driver, new_name, password)
                if name_result.ok:
                    # Phân biệt đã đổi vs bỏ qua (60 ngày / đã đúng tên)
                    msg = (name_result.message or "").lower()
                    if "bỏ qua" in msg or "skip" in msg:
                        done.append(name_result.message)
                    else:
                        done.append(f"đổi tên → {name_result.new_name or new_name}")
                    final_name = name_result.new_name or new_name
                else:
                    problems.append(f"tên: {name_result.message}")

            if avatar_path:
                avatar_result = self._change_avatar(driver, user_id, avatar_path)
                if avatar_result.ok:
                    done.append(f"đổi ảnh đại diện ({Path(avatar_path).name})")
                else:
                    problems.append(f"ảnh đại diện: {avatar_result.message}")
        finally:
            # Luôn dọn dialog / về facebook.com trước khi gửi tin
            self._stabilize_browser_after_profile(driver)

        if problems and not done:
            return ProfileUpdateResult(False, "; ".join(problems), final_name)
        if problems:
            return ProfileUpdateResult(
                False,
                f"Đã {', '.join(done)} nhưng lỗi: {'; '.join(problems)}",
                final_name,
            )
        return ProfileUpdateResult(True, f"Đã {', '.join(done)}", final_name)

    def _stabilize_browser_after_profile(self, driver: WebDriver) -> None:
        """Đóng dialog Accounts Center / upload, Escape, về trang chủ FB."""
        try:
            from utils.helpers import is_driver_alive

            if not is_driver_alive(driver):
                self.logger.warning(
                    "Chrome session đã chết sau bước đổi hồ sơ — bỏ qua stabilize"
                )
                return
            # Nếu có nhiều cửa sổ (Accounts Center), chọn cửa sổ còn sống
            handles = driver.window_handles
            if handles:
                driver.switch_to.window(handles[-1])
        except Exception:
            pass

        # Đóng dialog đang mở
        try:
            for _ in range(3):
                driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
                time.sleep(0.25)
        except Exception:
            pass

        for xpath in (
            "//*[@role='dialog']//*[@aria-label='Close' or @aria-label='Đóng' "
            "or @aria-label='閉じる' or @aria-label='Cancel' or @aria-label='Hủy' "
            "or @aria-label='キャンセル']",
            "//*[@role='button' or self::button][.//span[normalize-space()='Close' "
            "or normalize-space()='Đóng' or normalize-space()='閉じる' "
            "or normalize-space()='Done' or normalize-space()='Xong' "
            "or normalize-space()='完了']]",
        ):
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if el.is_displayed():
                        try:
                            el.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", el)
                        time.sleep(0.3)
            except Exception:
                continue

        # Về facebook.com để Messenger mở sạch (tránh kẹt Accounts Center)
        try:
            driver.get(settings.FACEBOOK_HOME_URL)
            self._wait_document_ready(driver)
            self.logger.info("Đã về facebook.com sau bước đổi hồ sơ")
        except Exception as exc:
            self.logger.warning(f"Không về được facebook.com sau đổi hồ sơ: {exc}")

    # ----------------------------------------------------------- Đổi tên

    def _change_name(
        self, driver: WebDriver, new_name: str, password: str
    ) -> ProfileUpdateResult:
        first, middle, last = self._split_name_for_facebook(new_name)
        self.logger.info(
            f"Đổi tên hiển thị → {new_name} "
            f"(First/Tên={first!r}, Middle={middle!r}, Last/Họ={last!r})"
        )

        try:
            if not self._open_accounts_center_facebook_profile(driver):
                self.logger.info("Accounts Center thất bại — thử URL settings cũ")
                driver.get(settings.FACEBOOK_NAME_SETTINGS_URL)
                self._wait_document_ready(driver)
                self._dismiss_overlays(driver)
            else:
                # Tên trên menu đã trùng mục tiêu → bỏ qua
                if self._current_display_name_matches(driver, new_name):
                    self.logger.info(
                        f"Tên đã đúng '{new_name}' — bỏ qua bước đổi tên"
                    )
                    return ProfileUpdateResult(
                        True, f"Bỏ qua đổi tên (đã là '{new_name}')", new_name
                    )

                # Profiles (FB) → bắt buộc bấm Name → mới có ô nhập
                if not self._open_accounts_center_name_dialog(driver):
                    # Có thể bị chặn 60 ngày ngay khi mở Name
                    blocked = self._detect_name_change_blocked(driver)
                    if blocked:
                        self.logger.info(f"Bỏ qua đổi tên: {blocked}")
                        return ProfileUpdateResult(True, blocked, new_name)
                    diag = self._save_diagnostic(driver, "name_menu_not_opened")
                    return ProfileUpdateResult(
                        False,
                        "Đã vào Profiles nhưng không mở được mục Name "
                        "(cần bấm Name mới hiện ô nhập)"
                        + (f"; ảnh: {diag}" if diag else ""),
                    )

            # Chặn đổi tên trong 60 ngày / đã đổi gần đây
            blocked = self._detect_name_change_blocked(driver)
            if blocked:
                self.logger.info(f"Bỏ qua đổi tên: {blocked}")
                return ProfileUpdateResult(True, blocked, new_name)

            fields = self._find_name_fields(driver)
            if not fields.get("first"):
                self._wait_name_form_ready(driver, timeout=5)
                fields = self._find_name_fields(driver)
            if not fields.get("first"):
                blocked = self._detect_name_change_blocked(driver)
                if blocked:
                    self.logger.info(f"Bỏ qua đổi tên: {blocked}")
                    return ProfileUpdateResult(True, blocked, new_name)
                diag = self._save_diagnostic(driver, "name_no_form")
                return ProfileUpdateResult(
                    False,
                    "Đã mở Name nhưng không tìm thấy ô nhập First/Last name"
                    + (f"; ảnh: {diag}" if diag else ""),
                )

            # Ô nhập đã sẵn đúng tên mục tiêu → bỏ qua
            if self._name_fields_already_match(fields, first, middle, last):
                self.logger.info(
                    f"Ô tên đã sẵn '{new_name}' — bỏ qua bước đổi tên"
                )
                return ProfileUpdateResult(
                    True, f"Bỏ qua đổi tên (đã là '{new_name}')", new_name
                )

            self._fill_react_input(driver, fields["first"], first)
            if fields.get("middle") is not None:
                self._fill_react_input(driver, fields["middle"], middle)
            if fields.get("last") is not None:
                self._fill_react_input(driver, fields["last"], last)
            time.sleep(0.6)

            # Review change → tới màn "Preview your new name"
            if not self._click_review_change(driver):
                self.logger.warning("Không bấm được Review change — thử tiếp")
            # Chờ màn Preview / nút Save hiện ra
            self._wait_name_preview_ready(driver, timeout=10)
            self._dismiss_overlays(driver)

            # Sau Review có thể hiện thông báo 60 ngày
            blocked = self._detect_name_change_blocked(driver)
            if blocked:
                self.logger.info(f"Bỏ qua đổi tên: {blocked}")
                return ProfileUpdateResult(True, blocked, new_name)

            # Nếu Facebook hỏi mật khẩu để xác nhận
            pwd_el = self._find_first(driver, self.PASSWORD_SELECTORS)
            if pwd_el is not None:
                if not password:
                    diag = self._save_diagnostic(driver, "name_need_password")
                    return ProfileUpdateResult(
                        False,
                        "Facebook yêu cầu mật khẩu để xác nhận đổi tên"
                        + (f"; ảnh: {diag}" if diag else ""),
                    )
                self._fill_react_input(driver, pwd_el, password)

            # Bấm Save trên màn Preview (chuột thật + fallback)
            if not self._click_save_name(driver):
                blocked = self._detect_name_change_blocked(driver)
                if blocked:
                    self.logger.info(f"Bỏ qua đổi tên: {blocked}")
                    return ProfileUpdateResult(True, blocked, new_name)
                # Có thể còn 1 bước xác nhận thứ tự tên
                self._click_text_button(
                    driver, ("Continue", "Tiếp tục", "Next", "Tiếp", "続ける", "次へ")
                )
                time.sleep(1.0)
                blocked = self._detect_name_change_blocked(driver)
                if blocked:
                    self.logger.info(f"Bỏ qua đổi tên: {blocked}")
                    return ProfileUpdateResult(True, blocked, new_name)
                if not self._click_save_name(driver):
                    blocked = self._detect_name_change_blocked(driver)
                    if blocked:
                        self.logger.info(f"Bỏ qua đổi tên: {blocked}")
                        return ProfileUpdateResult(True, blocked, new_name)
                    diag = self._save_diagnostic(driver, "name_no_save")
                    return ProfileUpdateResult(
                        False,
                        "Không tìm thấy nút Lưu ở màn Preview your new name"
                        + (f"; ảnh: {diag}" if diag else ""),
                    )

            time.sleep(2.5)
            # Sau Save vẫn có thể bị FB từ chối vì 60 ngày
            blocked = self._detect_name_change_blocked(driver)
            if blocked:
                self.logger.info(f"Bỏ qua đổi tên: {blocked}")
                return ProfileUpdateResult(True, blocked, new_name)

            self.logger.info(f"Đã gửi yêu cầu đổi tên → {new_name}")
            return ProfileUpdateResult(True, "Đã lưu tên mới", new_name)

        except Exception as exc:
            self.logger.error(f"Lỗi đổi tên: {exc}")
            return ProfileUpdateResult(False, f"Exception đổi tên: {exc}")

    def _detect_name_change_blocked(self, driver: WebDriver) -> str:
        """
        Trả về thông báo bỏ qua nếu FB chặn đổi tên (60 ngày / đã đổi gần đây),
        ngược lại trả "".
        """
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            return ""

        markers_en = (
            "you can't change your name right now",
            "you cant change your name right now",
            "changed it in the last 60 days",
            "changed your name in the last 60 days",
            "can't change your name",
            "cannot change your name",
            "name change limit",
            "try again later",
        )
        markers_vi = (
            "bạn không thể đổi tên ngay bây giờ",
            "không thể đổi tên lúc này",
            "đã đổi tên trong 60 ngày",
            "trong 60 ngày qua",
            "không thể thay đổi tên",
            "thử lại sau",
        )
        markers_ja = (
            "名前を変更できません",
            "今は名前を変更できません",
            "60日以内に名前を変更",
            "60日に1回",
            "60日ごとに1回",
            "後でもう一度お試しください",
        )
        # Chỉ coi là chặn khi có cụm liên quan tên + (60 ngày / can't change)
        has_name_block = (
            any(m in body for m in markers_en)
            or any(m in body for m in markers_vi)
            or any(m in body for m in markers_ja)
        )
        if not has_name_block:
            # Một số UI chỉ hiện "60 days" cạnh mục Name
            if (
                "60 days" in body
                or "60 ngày" in body
                or "60日" in body
            ) and (
                "name" in body
                or "tên" in body
                or "change" in body
                or "đổi" in body
                or "名前" in body
            ):
                # Tránh false positive trên trang dài — cần cụm rõ hơn
                if (
                    "last 60" in body
                    or "60 ngày qua" in body
                    or "within 60" in body
                    or "every 60" in body
                    or "60日以内" in body
                    or "60日に" in body
                ):
                    has_name_block = True

        if not has_name_block:
            return ""

        return (
            "Bỏ qua đổi tên (Facebook giới hạn 60 ngày / "
            "You can't change your name right now)"
        )

    def _current_display_name_matches(
        self, driver: WebDriver, new_name: str
    ) -> bool:
        """So sánh tên đang hiện trên menu chi tiết profile với tên mục tiêu."""
        target = self._normalize_name(new_name)
        if not target:
            return False
        try:
            current = driver.execute_script(
                r"""
                // Trong dialog chi tiết profile: tên thường là heading lớn gần ảnh
                const root = document.querySelector('[role="dialog"]') || document.body;
                const candidates = [];
                for (const el of root.querySelectorAll('h1, h2, span, div')) {
                  const t = (el.innerText || el.textContent || '').trim();
                  if (!t || t.length < 2 || t.length > 80) continue;
                  if (/\n/.test(t)) continue;
                  const low = t.toLowerCase();
                  if (low === 'facebook' || low === 'instagram' || low === 'name'
                      || low === 'username' || low === 'profile picture'
                      || low === 'avatar' || low === 'tên'
                      || t === '名前' || t === 'ユーザーネーム'
                      || t === 'プロフィール写真' || t === 'アバター') continue;
                  const r = el.getBoundingClientRect();
                  if (r.width < 20 || r.height < 10) continue;
                  // Heading tên thường nằm phía trên menu
                  if (r.top > 0 && r.top < 420) candidates.push(t);
                }
                return candidates.slice(0, 8);
                """
            )
        except Exception:
            return False
        if not current:
            return False
        for item in current:
            if self._normalize_name(item) == target:
                return True
        return False

    def _name_fields_already_match(
        self, fields: dict, first: str, middle: str, last: str
    ) -> bool:
        def val(el) -> str:
            if el is None:
                return ""
            try:
                return (el.get_attribute("value") or "").strip()
            except Exception:
                return ""

        cur_first = val(fields.get("first"))
        cur_middle = val(fields.get("middle"))
        cur_last = val(fields.get("last"))
        return (
            self._normalize_name(cur_first) == self._normalize_name(first)
            and self._normalize_name(cur_middle) == self._normalize_name(middle)
            and self._normalize_name(cur_last) == self._normalize_name(last)
        )

    @staticmethod
    def _normalize_name(value: str) -> str:
        return " ".join((value or "").strip().lower().split())

    def _open_accounts_center_name_dialog(self, driver: WebDriver) -> bool:
        """
        Từ trang chi tiết profile Facebook (menu Name/Username/Profile picture),
        bấm hàng Name — CHỈ khi đang ở menu — rồi chờ form có ô nhập tên.

        Tránh lỗi cũ: click lặp lại làm bấm trúng tiêu đề "Name" trong form
        → quay ngược về menu. Vì vậy chỉ click khi còn thấy menu.
        """
        if self._name_form_ready(driver):
            self.logger.info("Form Name đã sẵn sàng")
            return True

        for attempt in range(1, 5):
            if not self._ac_on_name_menu(driver):
                # Đã rời menu; nếu form hiện thì xong
                if self._wait_name_form_ready(driver, timeout=6):
                    self.logger.info("Form Name đã mở (có ô nhập tên)")
                    return True
                # Rời menu nhưng không phải form tên — quay lại menu để thử lại
                self._ac_go_back(driver)
                time.sleep(1.0)

            clicked = self._click_name_menu_row(driver)
            self.logger.info(
                f"Thử mở Name lần {attempt}: "
                f"{'đã click' if clicked else 'không click được'}"
            )
            if not clicked:
                time.sleep(1.0)
                continue

            if self._wait_name_form_ready(driver, timeout=12):
                self.logger.info("Form Name đã mở (có ô nhập tên)")
                return True
            self.logger.warning(
                f"Đã click Name lần {attempt} nhưng form chưa hiện — thử lại"
            )
            time.sleep(1.0)

        return self._name_form_ready(driver)

    def _ac_on_name_menu(self, driver: WebDriver) -> bool:
        """Còn đang ở menu chi tiết profile (thấy Name + Username + Avatar)."""
        try:
            return bool(
                driver.execute_script(
                    r"""
                    const isVisible = (el) => {
                      if (!el) return false;
                      const r = el.getBoundingClientRect();
                      const st = window.getComputedStyle(el);
                      return r.width > 20 && r.height > 10
                        && st.visibility !== 'hidden' && st.display !== 'none';
                    };
                    const nameLabels = new Set(arguments[0]);
                    const userLabels = new Set(arguments[1]);
                    const otherLabels = new Set(arguments[2]);
                    const wanted = {name:false, username:false, other:false};
                    const nodes = Array.from(document.querySelectorAll('span, div, a'));
                    for (const n of nodes) {
                      const t = (n.textContent || '').trim();
                      if ((n.innerText || '').trim().length > 40) continue;
                      if (!isVisible(n)) continue;
                      if (nameLabels.has(t)) wanted.name = true;
                      else if (userLabels.has(t)) wanted.username = true;
                      else if (otherLabels.has(t)) wanted.other = true;
                    }
                    return wanted.name && (wanted.username || wanted.other);
                    """,
                    list(self.LABEL_NAME),
                    list(self.LABEL_USERNAME),
                    list(self.LABEL_PROFILE_PICTURE) + list(self.LABEL_AVATAR),
                )
            )
        except Exception:
            return False

    def _ac_go_back(self, driver: WebDriver) -> None:
        """Bấm nút quay lại (back arrow) trong dialog Accounts Center nếu có."""
        for xpath in (
            "//*[@role='dialog']//*[@aria-label='Back' or @aria-label='Quay lại' "
            "or @aria-label='Go back' or @aria-label='戻る']",
            "//*[@aria-label='Back' or @aria-label='Quay lại' or @aria-label='Go back' "
            "or @aria-label='戻る']",
        ):
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if el.is_displayed():
                        try:
                            el.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", el)
                        time.sleep(0.6)
                        return
            except Exception:
                continue

    def _click_name_menu_row(self, driver: WebDriver) -> bool:
        """
        Đánh dấu đúng hàng menu "Name" (chỉ khi đang ở menu) rồi click bằng
        chuột thật (ActionChains) — đáng tin hơn dispatch event thủ công.
        """
        mark_script = r"""
        const isVisible = (el) => {
          if (!el) return false;
          const r = el.getBoundingClientRect();
          const st = window.getComputedStyle(el);
          return r.width > 30 && r.height > 18
            && st.visibility !== 'hidden' && st.display !== 'none';
        };
        const nameLabels = new Set(arguments[0]);
        const menuOther = new Set(arguments[1]);
        const reject = /instagram|first name|last name|middle name|review change|manage other|other names|tên đệm|xem lại|xác nhận|ミドルネーム|変更を確認|変更内容を確認/i;
        const isFieldOnly = (t) => {
          const s = (t || '').trim().toLowerCase();
          return s === 'họ' || s === 'last name' || s === 'last'
            || s === '姓' || s === '名' || t === '姓' || t === '名';
        };
        // Xác nhận đang ở menu: Username / Profile picture / Avatar (EN/VI/JA)
        let onMenu = false;
        for (const n of document.querySelectorAll('span, div, a')) {
          const t = (n.textContent || '').trim();
          if ((n.innerText || '').trim().length > 40) continue;
          if (!isVisible(n)) continue;
          if (menuOther.has(t)) { onMenu = true; break; }
        }
        if (!onMenu) return null;

        const climb = (el) => {
          let p = el;
          for (let i = 0; i < 10 && p; i++) {
            const role = (p.getAttribute && p.getAttribute('role')) || '';
            const tag = (p.tagName || '').toLowerCase();
            const tab = p.getAttribute && p.getAttribute('tabindex');
            const href = p.getAttribute && p.getAttribute('href');
            const h = p.getBoundingClientRect ? p.getBoundingClientRect().height : 0;
            if ((tag === 'a' || role === 'link' || role === 'button' || tab === '0' || href)
                && h >= 36 && h <= 120) {
              return p;
            }
            p = p.parentElement;
          }
          return null;
        };

        const hits = [];
        for (const n of document.querySelectorAll('span, div, a')) {
          const raw = (n.textContent || '').trim();
          if (!nameLabels.has(raw)) continue;
          if ((n.innerText || '').trim().length > 40) continue;
          if (!isVisible(n)) continue;
          const row = climb(n) || n.parentElement || n;
          const rowText = (row.innerText || '').trim();
          if (reject.test(rowText) || isFieldOnly(rowText)) continue;
          if (rowText.length > 40) continue;
          const h = row.getBoundingClientRect().height;
          if (h < 24 || h > 120) continue;
          hits.push(row);
        }
        if (!hits.length) return null;
        hits.sort((a,b) =>
          a.getBoundingClientRect().height - b.getBoundingClientRect().height
        );
        const row = hits[0];
        document.querySelectorAll('[data-fbauto="name-row"]').forEach(
          e => e.removeAttribute('data-fbauto')
        );
        row.setAttribute('data-fbauto', 'name-row');
        row.scrollIntoView({block:'center'});
        return 'name-row';
        """
        marked = False
        try:
            marked = bool(
                driver.execute_script(
                    mark_script,
                    list(self.LABEL_NAME),
                    list(self.LABEL_USERNAME)
                    + list(self.LABEL_PROFILE_PICTURE)
                    + list(self.LABEL_AVATAR),
                )
            )
        except Exception as exc:
            self.logger.warning(f"JS đánh dấu Name row lỗi: {exc}")

        if marked:
            try:
                el = driver.find_element(
                    By.CSS_SELECTOR, "[data-fbauto='name-row']"
                )
                time.sleep(0.2)
                # 1) Chuột thật vào giữa hàng
                try:
                    ActionChains(driver).move_to_element(el).pause(0.15).click().perform()
                    time.sleep(1.0)
                    return True
                except Exception:
                    pass
                # 2) Native click
                try:
                    el.click()
                    time.sleep(1.0)
                    return True
                except Exception:
                    pass
                # 3) Dispatch events
                driver.execute_script(
                    r"""
                    const el = arguments[0];
                    const o = {bubbles:true, cancelable:true, view:window};
                    try { el.dispatchEvent(new PointerEvent('pointerdown', o)); } catch(e){}
                    el.dispatchEvent(new MouseEvent('mousedown', o));
                    try { el.dispatchEvent(new PointerEvent('pointerup', o)); } catch(e){}
                    el.dispatchEvent(new MouseEvent('mouseup', o));
                    el.dispatchEvent(new MouseEvent('click', o));
                    if (typeof el.click === 'function') el.click();
                    """,
                    el,
                )
                time.sleep(1.0)
                return True
            except Exception as exc:
                self.logger.warning(f"Click Name row (marked) lỗi: {exc}")

        # Fallback Selenium: XPath chính xác (EN + VI + JA)
        xpaths = []
        for label in self.LABEL_NAME:
            xpaths.append(
                f"//*[@role='link' or @role='button' or self::a]"
                f"[.//span[normalize-space()='{label}'] or normalize-space()='{label}']"
            )
            xpaths.append(
                f"//span[normalize-space()='{label}']"
                f"/ancestor::*[@role='button' or @role='link' or self::a][1]"
            )
        for xpath in xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if not el.is_displayed():
                        continue
                    text = (el.text or "").strip()
                    if len(text) > 40:
                        continue
                    lower = text.lower()
                    if (
                        "instagram" in lower
                        or "first name" in lower
                        or "last name" in lower
                        or "tên đệm" in lower
                        or lower == "họ"
                        or text in ("姓", "名", "ミドルネーム")
                    ):
                        continue
                    try:
                        driver.execute_script(
                            "arguments[0].scrollIntoView({block:'center'});", el
                        )
                        el.click()
                    except Exception:
                        driver.execute_script("arguments[0].click();", el)
                    time.sleep(1.2)
                    return True
            except Exception:
                continue
        return False

    def _name_form_ready(self, driver: WebDriver) -> bool:
        """
        Form đổi tên đã mở khi:
        - KHÔNG còn ở menu (không thấy đồng thời Name+Username+Avatar), VÀ
        - có nút Review change HOẶC có >=1 ô text nhập tên.
        """
        # Vẫn ở menu → chưa mở form
        if self._ac_on_name_menu(driver):
            return False
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            body = ""
        if (
            "review change" in body
            or "xem lại thay đổi" in body
            or "xem lại" in body
            or "変更を確認" in body
            or "変更内容を確認" in body
        ):
            return True
        if "first name" in body and "last name" in body:
            return True
        # UI tiếng Việt: Họ + Tên (có/không có Tên đệm)
        if "họ" in body and "tên" in body:
            return True
        if "tên đệm" in body and ("họ" in body or "last" in body):
            return True
        # UI tiếng Nhật: 姓 + 名
        if "姓" in body and "名" in body:
            return True
        if "ミドルネーム" in body and ("姓" in body or "名" in body):
            return True
        # Có ô text nhập trong dialog (loại ô search)
        try:
            count = driver.execute_script(
                r"""
                const root = document.querySelector('[role="dialog"]') || document.body;
                const inputs = Array.from(root.querySelectorAll(
                  'input[type="text"], input:not([type])'
                )).filter(el => {
                  const r = el.getBoundingClientRect();
                  const st = window.getComputedStyle(el);
                  const meta = (
                    (el.getAttribute('aria-label') || '') + ' ' +
                    (el.getAttribute('placeholder') || '') + ' ' +
                    (el.getAttribute('name') || '')
                  ).toLowerCase();
                  if (/search|tìm kiếm/.test(meta)) return false;
                  return r.width > 50 && r.height > 12
                    && st.visibility !== 'hidden' && st.display !== 'none'
                    && el.type !== 'hidden' && el.type !== 'password' && !el.disabled;
                });
                return inputs.length;
                """
            )
            return int(count or 0) >= 1
        except Exception:
            return False

    def _wait_name_form_ready(self, driver: WebDriver, timeout: float = 12) -> bool:
        try:
            WebDriverWait(driver, timeout, poll_frequency=0.4).until(
                lambda d: self._name_form_ready(d)
            )
            return True
        except Exception:
            return self._name_form_ready(driver)

    def _name_dialog_present(self, driver: WebDriver) -> bool:
        return self._name_form_ready(driver)

    def _find_name_fields(self, driver: WebDriver) -> dict:
        """
        Tìm First / Middle / Last trong dialog Name đã mở.

        UI EN: First → Middle → Last (trên xuống).
        UI VI (--lang=vi-VN): Họ → Tên đệm → Tên (trên xuống) = Last → Middle → First.

        Ưu tiên map theo aria/placeholder; fallback theo thứ tự visual đúng ngôn ngữ.
        """
        result: dict = {"first": None, "middle": None, "last": None}

        try:
            mapped = driver.execute_script(
                r"""
                const visibleInputs = (root) => Array.from(root.querySelectorAll(
                  'input[type="text"], input:not([type]), input[type="search"]'
                )).filter(el => {
                  const r = el.getBoundingClientRect();
                  const st = window.getComputedStyle(el);
                  const meta = (
                    (el.getAttribute('aria-label') || '') + ' ' +
                    (el.getAttribute('placeholder') || '') + ' ' +
                    (el.getAttribute('name') || '')
                  ).toLowerCase();
                  if (/search|tìm kiếm/.test(meta)) return false;
                  return r.width > 50 && r.height > 12
                    && st.visibility !== 'hidden' && st.display !== 'none'
                    && el.type !== 'hidden' && el.type !== 'password'
                    && !el.disabled;
                }).sort((a,b) =>
                  a.getBoundingClientRect().top - b.getBoundingClientRect().top
                );

                const fieldMeta = (el) => (
                  (el.getAttribute('aria-label') || '') + ' ' +
                  (el.getAttribute('placeholder') || '') + ' ' +
                  (el.getAttribute('name') || '')
                ).toLowerCase().normalize('NFC');

                // Không dùng \\b với chữ có dấu (ọ) — JS \\b chỉ hiểu ASCII [A-Za-z0-9_]
                const classify = (meta) => {
                  if (!meta) return null;
                  const m = meta.trim();
                  // Middle
                  if (m.includes('tên đệm') || m.includes('ten dem')
                      || m.includes('middlename') || m.includes('middle name')
                      || m === 'middle' || /\bmiddle\b/.test(m)
                      || m.includes('ミドルネーム') || m === 'ミドルネーム') {
                    return 'middle';
                  }
                  // Last / Họ / 姓
                  if (m === 'họ' || m.startsWith('họ ') || m.endsWith(' họ')
                      || m.includes(' họ ') || m.includes('lastname')
                      || m.includes('last name') || m === 'last'
                      || /\blast\b/.test(m) || m.includes('family name')
                      || m === '姓' || m.includes('姓')) {
                    return 'last';
                  }
                  // First / Tên / 名 — không phải Tên đệm / Username / 名前(menu)
                  if (m.includes('tên đệm') || m.includes('người dùng')
                      || m.includes('username') || m.includes('ユーザーネーム')
                      || m === '名前') {
                    return null;
                  }
                  if (m === 'tên' || m.startsWith('tên ') || m.endsWith(' tên')
                      || m.includes(' tên ') || m.includes('firstname')
                      || m.includes('first name') || m === 'first'
                      || /\bfirst\b/.test(m) || m.includes('given name')
                      || m === '名' || (m.includes('名') && !m.includes('姓')
                          && !m.includes('ユーザー') && !m.includes('ミドル'))) {
                    return 'first';
                  }
                  return null;
                };

                const dialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
                let ordered = [];
                for (const dlg of dialogs) {
                  const list = visibleInputs(dlg);
                  if (list.length >= 2) { ordered = list; break; }
                }
                if (!ordered.length) ordered = visibleInputs(document.body);

                const out = {first: null, middle: null, last: null};
                let labeledCount = 0;
                let hasViLabel = false;
                let hasEnLabel = false;

                // 1) Map theo nhãn (ưu tiên tuyệt đối)
                for (const el of ordered) {
                  const meta = fieldMeta(el);
                  const kind = classify(meta);
                  if (!kind) continue;
                  out[kind] = el;
                  labeledCount += 1;
                  if (/họ|tên đệm|姓|ミドルネーム/.test(meta)
                      || (meta.includes('tên') && !/first|last|middle/.test(meta))
                      || (meta.includes('名') && !meta.includes('ユーザー'))) {
                    hasViLabel = true;  // VI/JA cùng thứ tự: Last→Middle→First
                  }
                  if (/first|last|middle/.test(meta)) {
                    hasEnLabel = true;
                  }
                }

                // 2) Fallback theo thứ tự visual cho ô còn thiếu
                //    EN: First, Middle, Last | VI: Họ(Last), Đệm, Tên(First)
                const useViOrder = hasViLabel || (!hasEnLabel && (() => {
                  try {
                    const body = (document.body.innerText || '').toLowerCase();
                    return (body.includes('họ') && body.includes('tên'))
                      || (body.includes('姓') && body.includes('名'));
                  } catch (e) { return false; }
                })());

                const assignMissing = (key, el) => {
                  if (el && !out[key]) out[key] = el;
                };

                if (ordered.length >= 3) {
                  if (useViOrder) {
                    assignMissing('last', ordered[0]);
                    assignMissing('middle', ordered[1]);
                    assignMissing('first', ordered[2]);
                  } else {
                    assignMissing('first', ordered[0]);
                    assignMissing('middle', ordered[1]);
                    assignMissing('last', ordered[2]);
                  }
                } else if (ordered.length === 2) {
                  if (useViOrder) {
                    assignMissing('last', ordered[0]);
                    assignMissing('first', ordered[1]);
                  } else {
                    assignMissing('first', ordered[0]);
                    assignMissing('last', ordered[1]);
                  }
                } else if (ordered.length === 1) {
                  assignMissing('first', ordered[0]);
                }

                return out;
                """
            )
            if isinstance(mapped, dict):
                for key in ("first", "middle", "last"):
                    if mapped.get(key) is not None:
                        result[key] = mapped[key]
        except Exception as exc:
            self.logger.debug(f"JS find name fields lỗi: {exc}")

        if result["first"] is None:
            result["first"] = self._find_first(driver, self.NAME_FIRST_SELECTORS)
        if result["middle"] is None:
            result["middle"] = self._find_first(driver, self.NAME_MIDDLE_SELECTORS)
        if result["last"] is None:
            result["last"] = self._find_first(driver, self.NAME_LAST_SELECTORS)

        found = [k for k, v in result.items() if v is not None]
        self.logger.info(f"Tìm thấy ô tên: {found or 'không có'}")
        return result

    def _fill_react_input(self, driver: WebDriver, element, value: str) -> None:
        """Điền ô input React/Accounts Center (clear + gõ / JS fallback)."""
        value = value or ""
        try:
            driver.execute_script(
                "arguments[0].scrollIntoView({block:'center'});", element
            )
        except Exception:
            pass
        try:
            element.click()
        except Exception:
            try:
                driver.execute_script("arguments[0].click();", element)
            except Exception:
                pass
        time.sleep(0.15)

        # Clear bằng phím
        try:
            element.send_keys(Keys.CONTROL, "a")
            element.send_keys(Keys.BACKSPACE)
        except Exception:
            pass
        try:
            element.clear()
        except Exception:
            pass

        if value:
            try:
                element.send_keys(value)
            except Exception:
                pass

        # React controlled: set value + dispatch input/change
        try:
            driver.execute_script(
                """
                const el = arguments[0];
                const val = arguments[1];
                const proto = window.HTMLInputElement
                  ? window.HTMLInputElement.prototype
                  : null;
                const desc = proto
                  ? Object.getOwnPropertyDescriptor(proto, 'value')
                  : null;
                if (desc && desc.set) {
                  desc.set.call(el, val);
                } else {
                  el.value = val;
                }
                el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
                """,
                element,
                value,
            )
        except Exception as exc:
            self.logger.debug(f"JS fill input lỗi: {exc}")

        # Xác nhận
        try:
            actual = element.get_attribute("value") or ""
            if value and value not in actual:
                element.send_keys(Keys.CONTROL, "a")
                element.send_keys(value)
        except Exception:
            pass

    def _click_review_change(self, driver: WebDriver) -> bool:
        if self._click_first_xpath(driver, self.REVIEW_NAME_XPATHS):
            return True
        if self._click_text_button(
            driver,
            (
                "Review change",
                "Review Change",
                "Xem lại thay đổi",
                "Xem lại",
                "Confirm",
                "Xác nhận",
                "変更を確認",
                "変更内容を確認",
                "確認",
            ),
        ):
            return True
        # JS theo text nút
        try:
            ok = driver.execute_script(
                r"""
                const want = /review change|xem lại thay đổi|xem lại|xác nhận|confirm|変更を確認|変更内容を確認|^確認$/i;
                const nodes = Array.from(document.querySelectorAll(
                  '[role="button"], button, a, div, span'
                ));
                for (const n of nodes) {
                  const t = (n.innerText || '').trim();
                  if (!want.test(t)) continue;
                  if (t.length > 40) continue;
                  let p = n;
                  for (let i = 0; i < 5 && p; i++) {
                    const role = (p.getAttribute && p.getAttribute('role')) || '';
                    const tag = (p.tagName || '').toLowerCase();
                    if (tag === 'button' || role === 'button' || tag === 'a') {
                      p.click();
                      return true;
                    }
                    p = p.parentElement;
                  }
                  n.click();
                  return true;
                }
                return false;
                """
            )
            return bool(ok)
        except Exception:
            return False

    def _wait_name_preview_ready(self, driver: WebDriver, timeout: float = 10) -> bool:
        """Chờ màn Preview tên mới / nút Save xuất hiện (EN + VI)."""

        def ready(d):
            try:
                body = (d.find_element(By.TAG_NAME, "body").text or "").lower()
            except Exception:
                return False
            preview_markers = (
                "preview your new name",
                "xem trước tên",
                "xem trước tên mới",
                "preview name",
                "tên mới của bạn",
                "新しい名前をプレビュー",
                "新しい名前",
                "プレビュー",
            )
            if any(m in body for m in preview_markers):
                return True
            # Hoặc đã có nút Save/Lưu/Xác nhận/保存 hiển thị
            try:
                return bool(
                    d.execute_script(
                        r"""
                        const want = /^(save|save changes|lưu|lưu thay đổi|done|xong|confirm|xác nhận|保存|変更を保存|完了|確認)$/i;
                        const root = document.querySelector('[role="dialog"]') || document.body;
                        for (const el of root.querySelectorAll('[role="button"], button, a')) {
                          const t = (el.innerText || '').trim();
                          if (want.test(t)) {
                            const r = el.getBoundingClientRect();
                            if (r.width > 20 && r.height > 12) return true;
                          }
                        }
                        return false;
                        """
                    )
                )
            except Exception:
                return False

        try:
            WebDriverWait(driver, timeout, poll_frequency=0.4).until(ready)
            return True
        except Exception:
            return False

    def _click_save_name(self, driver: WebDriver) -> bool:
        """Bấm nút Save trên màn Preview — đánh dấu rồi click chuột thật."""
        # 1) Native Selenium theo XPath sẵn có
        if self._click_first_xpath(driver, self.SAVE_XPATHS, exclude_cover=True):
            return True

        # 2) Đánh dấu nút Save bằng JS rồi click ActionChains (đáng tin nhất)
        mark_script = r"""
        const want = /^(save|save changes|lưu|lưu thay đổi|done|xong|confirm|xác nhận|保存|変更を保存|完了|確認)$/i;
        const isVisible = (el) => {
          const r = el.getBoundingClientRect();
          const st = window.getComputedStyle(el);
          return r.width > 20 && r.height > 12
            && st.visibility !== 'hidden' && st.display !== 'none';
        };
        const root = document.querySelector('[role="dialog"]') || document.body;
        const hits = [];
        for (const el of root.querySelectorAll('[role="button"], button, a, div[tabindex="0"]')) {
          const t = (el.innerText || '').trim();
          if (!want.test(t)) continue;
          if (!isVisible(el)) continue;
          const aria = (el.getAttribute('aria-disabled') || '').toLowerCase();
          if (aria === 'true' || el.disabled) continue;
          hits.push(el);
        }
        if (!hits.length) return null;
        // Ưu tiên nút nằm thấp/nổi bật nhất (thường là primary dưới cùng)
        hits.sort((a,b) =>
          b.getBoundingClientRect().top - a.getBoundingClientRect().top
        );
        document.querySelectorAll('[data-fbauto="save-name"]').forEach(
          e => e.removeAttribute('data-fbauto')
        );
        hits[0].setAttribute('data-fbauto', 'save-name');
        hits[0].scrollIntoView({block:'center'});
        return 'save';
        """
        try:
            if driver.execute_script(mark_script):
                el = driver.find_element(By.CSS_SELECTOR, "[data-fbauto='save-name']")
                time.sleep(0.2)
                try:
                    ActionChains(driver).move_to_element(el).pause(0.15).click().perform()
                    return True
                except Exception:
                    pass
                try:
                    el.click()
                    return True
                except Exception:
                    pass
                driver.execute_script("arguments[0].click();", el)
                return True
        except Exception as exc:
            self.logger.warning(f"Click Save name lỗi: {exc}")

        # 3) Fallback theo text
        return self._click_text_button(
            driver,
            (
                "Save changes",
                "Lưu thay đổi",
                "Save",
                "Lưu",
                "Done",
                "Xong",
                "Confirm",
                "Xác nhận",
                "変更を保存",
                "保存",
                "完了",
                "確認",
            ),
            exclude_cover=True,
        )

    # --------------------------------------------------------- Đổi ảnh đại diện

    def _change_avatar(
        self, driver: WebDriver, user_id: str, avatar_path: str
    ) -> ProfileUpdateResult:
        absolute_path = str(Path(avatar_path).resolve())
        filename = Path(absolute_path).name
        self.logger.info(f"Đổi ảnh đại diện → {filename}")

        # Ưu tiên 1: www Edit profile → Profile picture
        # (mbasic bị FB chặn browser; AC thường kẹt sync)
        result = self._change_avatar_via_edit_profile(driver, user_id, absolute_path)
        if result.ok:
            return result
        self.logger.warning(f"www ảnh thất bại: {result.message}")

        # Ưu tiên 2: Accounts Center → Profile picture
        result = self._change_avatar_via_accounts_center(driver, absolute_path)
        if result.ok:
            return result
        self.logger.warning(f"Accounts Center ảnh thất bại: {result.message}")

        # Ưu tiên 3: mbasic (nhiều máy bị chặn "not available on this browser")
        result = self._change_avatar_via_mbasic(driver, user_id, absolute_path)
        return result

    def _change_avatar_via_accounts_center(
        self, driver: WebDriver, absolute_path: str
    ) -> ProfileUpdateResult:
        try:
            if not self._open_accounts_center_facebook_profile(driver):
                return ProfileUpdateResult(
                    False, "Không mở được profile Facebook trong Accounts Center"
                )

            # Chỉ click hàng menu "Profile picture" — không đụng Avatar (Meta 3D)
            if not self._click_ac_profile_picture_menu(driver):
                diag = self._save_diagnostic(driver, "avatar_ac_no_menu")
                return ProfileUpdateResult(
                    False,
                    "Không thấy mục Profile picture trong Accounts Center"
                    + (f"; ảnh: {diag}" if diag else ""),
                )

            time.sleep(1.5)

            # Hộp đồng bộ FB/IG — bỏ nhanh (upload trên www chắc hơn)
            if self._is_synced_picture_dialog(driver):
                self.logger.info(
                    "Accounts Center: ảnh đang đồng bộ — bỏ qua, dùng www"
                )
                self._click_text_button(driver, ("Cancel", "Hủy", "Close", "Đóng", "キャンセル", "閉じる"))
                return ProfileUpdateResult(
                    False,
                    "Accounts Center: ảnh đại diện đang đồng bộ — chuyển cách khác",
                )

            self._click_upload_photo_button(driver)
            time.sleep(1.0)

            if self._is_cover_upload_ui(driver):
                self._close_cover_mistake_dialogs(driver)
                return ProfileUpdateResult(
                    False, "Accounts Center mở nhầm UI ảnh bìa — đã hủy"
                )

            if not self._send_file_safe(driver, absolute_path, profile_only=True):
                if not self._send_file_in_open_dialog(driver, absolute_path):
                    diag = self._save_diagnostic(driver, "avatar_ac_no_input")
                    return ProfileUpdateResult(
                        False,
                        "Accounts Center: không tìm thấy ô tải ảnh đại diện"
                        + (f"; ảnh: {diag}" if diag else ""),
                    )

            time.sleep(2.0)
            if self._abort_if_cover(driver, "avatar_ac_hit_cover"):
                return ProfileUpdateResult(
                    False, "Accounts Center vẫn mở UI ảnh bìa — đã hủy, không lưu"
                )

            if not self._click_save_avatar(driver):
                diag = self._save_diagnostic(driver, "avatar_ac_no_save")
                return ProfileUpdateResult(
                    False,
                    "Accounts Center: đã tải ảnh nhưng không thấy nút Lưu"
                    + (f"; ảnh: {diag}" if diag else ""),
                )

            time.sleep(2.5)
            self.logger.info("Đã lưu ảnh đại diện qua Accounts Center")
            return ProfileUpdateResult(True, "Đã đổi ảnh đại diện (Accounts Center)")

        except Exception as exc:
            return ProfileUpdateResult(False, f"Exception Accounts Center ảnh: {exc}")

    def _click_ac_profile_picture_menu(self, driver: WebDriver) -> bool:
        """Click đúng hàng 'Profile picture' trong menu chi tiết AC (không Avatar 3D)."""
        mark = r"""
        const isVisible = (el) => {
          if (!el) return false;
          const r = el.getBoundingClientRect();
          const st = window.getComputedStyle(el);
          return r.width > 30 && r.height > 18
            && st.visibility !== 'hidden' && st.display !== 'none';
        };
        const labels = new Set(arguments[0]);
        const reject = /avatar|cover|ảnh bìa|instagram|meta\s*avatar|アバター|カバー/i;
        const climb = (el) => {
          let p = el;
          for (let i = 0; i < 10 && p; i++) {
            const role = (p.getAttribute && p.getAttribute('role')) || '';
            const tag = (p.tagName || '').toLowerCase();
            const tab = p.getAttribute && p.getAttribute('tabindex');
            const href = p.getAttribute && p.getAttribute('href');
            const h = p.getBoundingClientRect ? p.getBoundingClientRect().height : 0;
            if ((tag === 'a' || role === 'link' || role === 'button' || tab === '0' || href)
                && h >= 36 && h <= 120) return p;
            p = p.parentElement;
          }
          return null;
        };
        const hits = [];
        for (const n of document.querySelectorAll('span, div, a')) {
          const raw = (n.textContent || '').trim();
          if (!labels.has(raw)) continue;
          if ((n.innerText || '').trim().length > 40) continue;
          if (!isVisible(n)) continue;
          const row = climb(n) || n.parentElement || n;
          const rowText = (row.innerText || '').trim();
          if (reject.test(rowText)) continue;
          if (rowText.length > 60) continue;
          hits.push(row);
        }
        if (!hits.length) return null;
        hits.sort((a,b) =>
          a.getBoundingClientRect().height - b.getBoundingClientRect().height
        );
        document.querySelectorAll('[data-fbauto="pp-row"]').forEach(
          e => e.removeAttribute('data-fbauto')
        );
        hits[0].setAttribute('data-fbauto', 'pp-row');
        hits[0].scrollIntoView({block:'center'});
        return 'pp-row';
        """
        try:
            if not driver.execute_script(mark, list(self.LABEL_PROFILE_PICTURE)):
                return False
            el = driver.find_element(By.CSS_SELECTOR, "[data-fbauto='pp-row']")
            try:
                ActionChains(driver).move_to_element(el).pause(0.1).click().perform()
            except Exception:
                try:
                    el.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", el)
            time.sleep(1.0)
            return True
        except Exception as exc:
            self.logger.warning(f"Click Profile picture menu lỗi: {exc}")
            return False

    def _change_avatar_via_mbasic(
        self, driver: WebDriver, user_id: str, absolute_path: str
    ) -> ProfileUpdateResult:
        """mbasic/m — bỏ ngay nếu FB chặn trình duyệt."""
        try:
            urls = [
                settings.FACEBOOK_MBASIC_PROFILE_PICTURE_URL,
                settings.FACEBOOK_M_PROFILE_PICTURE_URL,
            ]
            if user_id:
                urls.extend(
                    [
                        f"https://mbasic.facebook.com/profile_picture/?id={user_id}",
                        f"https://m.facebook.com/profile_picture/?id={user_id}",
                    ]
                )

            for url in urls:
                self.logger.info(f"Thử URL ảnh đại diện: {url}")
                driver.get(url)
                self._wait_document_ready(driver)
                if self._is_browser_blocked_page(driver):
                    self.logger.warning(
                        "mbasic/m bị chặn: Facebook is not available on this browser"
                    )
                    return ProfileUpdateResult(
                        False,
                        "mbasic: Facebook is not available on this browser",
                    )
                if self._is_cover_upload_ui(driver):
                    self._close_cover_mistake_dialogs(driver)
                    continue
                cur = (driver.current_url or "").lower()
                if "cover_photo" in cur or "edit_cover" in cur:
                    continue
                if not (
                    self._mbasic_has_profile_upload(driver)
                    or driver.find_elements(By.CSS_SELECTOR, "input[type='file']")
                ):
                    continue

                if not self._send_file_to_mbasic_profile(driver, absolute_path):
                    continue
                time.sleep(1.5)
                if self._abort_if_cover(driver, "avatar_mbasic_hit_cover"):
                    continue
                if self._click_mbasic_upload_submit(driver):
                    time.sleep(2.0)
                    self.logger.info("Đã lưu ảnh đại diện qua mbasic")
                    return ProfileUpdateResult(True, "Đã đổi ảnh đại diện (mbasic)")

            diag = self._save_diagnostic(driver, "avatar_mbasic_no_page")
            return ProfileUpdateResult(
                False,
                "mbasic: không mở được trang upload ảnh đại diện"
                + (f"; ảnh: {diag}" if diag else ""),
            )
        except Exception as exc:
            return ProfileUpdateResult(False, f"Exception mbasic ảnh: {exc}")

    def _mbasic_has_profile_upload(self, driver: WebDriver) -> bool:
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            body = ""
        if self._is_browser_blocked_page(driver) or self._is_cover_upload_ui(driver):
            return False
        markers = (
            "profile picture",
            "ảnh đại diện",
            "upload a profile",
            "change profile picture",
            "đổi ảnh đại diện",
            "choose a file",
            "chọn tệp",
        )
        if any(m in body for m in markers):
            return True
        cur = (driver.current_url or "").lower()
        return "profile_picture" in cur and "cover" not in cur

    def _send_file_to_mbasic_profile(self, driver: WebDriver, absolute_path: str) -> bool:
        if self._is_cover_upload_ui(driver):
            return False
        cur = (driver.current_url or "").lower()
        if "cover" in cur:
            return False
        inputs = driver.find_elements(By.CSS_SELECTOR, "input[type='file']")
        for input_el in inputs:
            try:
                ctx = self._element_context_text(input_el)
                if self._looks_like_cover(ctx):
                    continue
                try:
                    form = input_el.find_element(By.XPATH, "./ancestor::form[1]")
                    action = (form.get_attribute("action") or "").lower()
                    if "cover" in action:
                        continue
                except Exception:
                    pass
                driver.execute_script(
                    "arguments[0].style.display='block';"
                    "arguments[0].style.visibility='visible';"
                    "arguments[0].removeAttribute('hidden');"
                    "arguments[0].disabled=false;",
                    input_el,
                )
                input_el.send_keys(absolute_path)
                time.sleep(1.0)
                self.logger.info("Đã gửi file ảnh đại diện (mbasic profile_picture)")
                return True
            except Exception:
                continue
        return False

    def _click_mbasic_upload_submit(self, driver: WebDriver) -> bool:
        if self._is_cover_upload_ui(driver):
            return False
        for css in (
            "input[type='submit'][value*='Save']",
            "input[type='submit'][value*='Lưu']",
            "input[type='submit'][value*='Upload']",
            "input[type='submit'][value*='Submit']",
            "input[name='submit']",
            "button[type='submit']",
        ):
            try:
                for el in driver.find_elements(By.CSS_SELECTOR, css):
                    if not el.is_displayed():
                        continue
                    ctx = self._element_context_text(el)
                    if self._looks_like_cover(ctx):
                        continue
                    el.click()
                    return True
            except Exception:
                continue
        return self._click_text_button(
            driver,
            ("Save", "Lưu", "Upload", "Tải lên", "Submit"),
            exclude_cover=True,
        )

    def _change_avatar_via_edit_profile(
        self, driver: WebDriver, user_id: str, absolute_path: str
    ) -> ProfileUpdateResult:
        """
        www: Edit profile → Profile picture → Upload.
        Không bao giờ bấm 'Edit cover photo'.
        """
        try:
            if user_id:
                url = settings.FACEBOOK_PROFILE_URL.format(user_id=user_id)
            else:
                url = settings.FACEBOOK_PROFILE_ME_URL
            driver.get(url)
            self._wait_document_ready(driver)
            self._dismiss_overlays(driver)

            # 1) Mở UI ảnh đại diện (Edit profile hoặc click vòng avatar)
            if not self._open_www_profile_picture_ui(driver):
                diag = self._save_diagnostic(driver, "avatar_www_no_pp_button")
                return ProfileUpdateResult(
                    False,
                    "www: không mở được UI ảnh đại diện"
                    + (f"; ảnh: {diag}" if diag else ""),
                )

            time.sleep(1.0)
            if self._is_cover_upload_ui(driver):
                self._close_cover_mistake_dialogs(driver)
                return ProfileUpdateResult(
                    False, "www: mở nhầm UI ảnh bìa — đã hủy"
                )

            # 2) Dialog "Select / プロフィール写真を選択" đã mở:
            #    ưu tiên gửi file thẳng vào input ẩn — không mở OS file picker.
            sent = self._send_file_safe(driver, absolute_path, profile_only=True)
            if not sent:
                sent = self._send_file_in_open_dialog(driver, absolute_path)

            if not sent:
                # Bấm "+ 写真をアップロード" rồi thử lại (kích hoạt input)
                uploaded_btn = self._click_upload_photo_button(driver)
                if not uploaded_btn:
                    self.logger.warning(
                        "Chưa bấm được nút Upload photo / 写真をアップロード"
                    )
                time.sleep(1.0)

                if self._is_cover_upload_ui(driver):
                    self._close_cover_mistake_dialogs(driver)
                    return ProfileUpdateResult(
                        False, "www: sau Upload hiện UI ảnh bìa — đã hủy"
                    )

                sent = (
                    self._send_file_safe(driver, absolute_path, profile_only=False)
                    or self._send_file_in_open_dialog(driver, absolute_path)
                )

            if not sent:
                diag = self._save_diagnostic(driver, "avatar_www_no_input")
                return ProfileUpdateResult(
                    False,
                    "www: không tìm thấy ô tải ảnh đại diện"
                    + (f"; ảnh: {diag}" if diag else ""),
                )

            time.sleep(2.0)
            if self._abort_if_cover(driver, "avatar_www_hit_cover"):
                return ProfileUpdateResult(
                    False, "www: sau upload hiện UI ảnh bìa — đã hủy, không lưu"
                )

            # 4) Save
            if not self._click_save_avatar(driver):
                diag = self._save_diagnostic(driver, "avatar_www_no_save")
                return ProfileUpdateResult(
                    False,
                    "www: đã tải ảnh nhưng không thấy nút Lưu"
                    + (f"; ảnh: {diag}" if diag else ""),
                )

            time.sleep(2.0)
            if self._is_cover_upload_ui(driver):
                self._close_cover_mistake_dialogs(driver)
                return ProfileUpdateResult(
                    False, "www: Save thuộc UI ảnh bìa — đã hủy"
                )

            self.logger.info("Đã lưu ảnh đại diện qua Edit profile (www)")
            return ProfileUpdateResult(True, "Đã đổi ảnh đại diện (Edit profile)")

        except Exception as exc:
            return ProfileUpdateResult(False, f"Exception www ảnh: {exc}")

    def _click_upload_photo_button(self, driver: WebDriver) -> bool:
        """
        Bấm nút Upload photo trong dialog chọn ảnh đại diện.
        Hỗ trợ EN/VI/JA — kể cả nhãn có dấu '+' như '+ 写真をアップロード'.
        Không click tiêu đề dialog 'プロフィール写真を選択'.
        """
        upload_needles = (
            "Upload photo",
            "Upload Photo",
            "Upload new photo",
            "Add photo",
            "Tải ảnh lên",
            "Tải lên ảnh",
            "写真をアップロード",
            "新しい写真をアップロード",
            "プロフィール写真を追加",
        )

        # 1) JS trong dialog — đáng tin nhất (contains, không exact)
        try:
            ok = driver.execute_script(
                r"""
                const needles = arguments[0];
                const dialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
                const roots = dialogs.length ? dialogs : [document.body];
                const isVisible = (el) => {
                  const r = el.getBoundingClientRect();
                  const st = window.getComputedStyle(el);
                  return r.width > 30 && r.height > 18
                    && st.visibility !== 'hidden' && st.display !== 'none';
                };
                const climb = (el) => {
                  let p = el;
                  for (let i = 0; i < 8 && p; i++) {
                    const role = (p.getAttribute && p.getAttribute('role')) || '';
                    const tag = (p.tagName || '').toLowerCase();
                    if (tag === 'button' || role === 'button' || tag === 'a'
                        || role === 'link'
                        || (p.getAttribute && p.getAttribute('tabindex') === '0')) {
                      return p;
                    }
                    p = p.parentElement;
                  }
                  return el;
                };
                const hits = [];
                for (const root of roots) {
                  for (const n of root.querySelectorAll(
                    '[role="button"], button, a, span, div, [tabindex="0"]'
                  )) {
                    const t = (n.innerText || n.textContent || '')
                      .trim().replace(/\s+/g, ' ');
                    if (!t || t.length > 60) continue;
                    if (!isVisible(n)) continue;
                    // Bỏ tiêu đề dialog / heading section
                    if (t === 'Select profile picture'
                        || t === 'プロフィール写真を選択'
                        || t === 'おすすめの写真'
                        || t === 'アップロード'
                        || t === 'プロフィール写真'
                        || t === 'Uploads'
                        || t === 'もっと見る'
                        || t === 'See more') continue;
                    let matched = false;
                    for (const needle of needles) {
                      if (t.includes(needle)) { matched = true; break; }
                    }
                    if (!matched) continue;
                    if (!/upload|tải|アップロード|add photo|thêm ảnh/i.test(t)) continue;
                    const btn = climb(n);
                    const r = btn.getBoundingClientRect();
                    if (r.width < 40 || r.height < 20) continue;
                    hits.push({el: btn, w: r.width, top: r.top});
                  }
                }
                if (!hits.length) return false;
                hits.sort((a,b) => (b.w - a.w) || (a.top - b.top));
                const el = hits[0].el;
                document.querySelectorAll('[data-fbauto="upload-photo"]').forEach(
                  e => e.removeAttribute('data-fbauto')
                );
                el.setAttribute('data-fbauto', 'upload-photo');
                el.scrollIntoView({block:'center'});
                el.click();
                return true;
                """,
                list(upload_needles),
            )
            if ok:
                try:
                    el = driver.find_element(
                        By.CSS_SELECTOR, "[data-fbauto='upload-photo']"
                    )
                    try:
                        ActionChains(driver).move_to_element(el).pause(0.1).click().perform()
                    except Exception:
                        pass
                except Exception:
                    pass
                self.logger.info("Đã bấm nút Upload photo / 写真をアップロード")
                return True
        except Exception as exc:
            self.logger.debug(f"JS click upload photo lỗi: {exc}")

        # 2) XPath contains trong dialog
        for needle in upload_needles:
            xpaths = [
                f"//*[@role='dialog']//*[@role='button' or self::button or @tabindex='0']"
                f"[contains(., '{needle}')]",
                f"//*[@role='dialog']//span[contains(., '{needle}')]"
                f"/ancestor::*[@role='button' or self::button][1]",
            ]
            for xpath in xpaths:
                try:
                    for el in driver.find_elements(By.XPATH, xpath):
                        if not el.is_displayed():
                            continue
                        text = (el.text or "").strip()
                        if text in (
                            "プロフィール写真を選択",
                            "Select profile picture",
                            "アップロード",
                            "おすすめの写真",
                        ):
                            continue
                        if needle not in text:
                            continue
                        try:
                            ActionChains(driver).move_to_element(el).pause(0.1).click().perform()
                        except Exception:
                            try:
                                el.click()
                            except Exception:
                                driver.execute_script("arguments[0].click();", el)
                        self.logger.info(f"Đã bấm Upload photo (XPath: {needle})")
                        time.sleep(0.5)
                        return True
                except Exception:
                    continue

        return self._click_text_button(
            driver,
            (
                "Upload photo",
                "Upload Photo",
                "Upload new photo",
                "Tải ảnh lên",
                "写真をアップロード",
                "新しい写真をアップロード",
            ),
            exclude_cover=True,
        )

    def _send_file_in_open_dialog(
        self, driver: WebDriver, absolute_path: str
    ) -> bool:
        """Gửi file vào input trong dialog đang mở (loại cover)."""
        try:
            inputs = driver.execute_script(
                r"""
                const roots = Array.from(document.querySelectorAll('[role="dialog"]'));
                if (!roots.length) roots.push(document.body);
                const out = [];
                for (const root of roots) {
                  for (const el of root.querySelectorAll('input[type="file"]')) {
                    const ctx = (
                      (el.getAttribute('accept')||'') + ' ' +
                      (root.innerText||'').slice(0, 400)
                    ).toLowerCase();
                    if (/cover|ảnh bìa|カバー/.test(ctx) && !/profile picture|ảnh đại diện|プロフィール写真/.test(ctx)) {
                      continue;
                    }
                    out.push(el);
                  }
                }
                return out;
                """
            )
        except Exception:
            inputs = []
        # Nếu dialog chọn ảnh đang mở mà chưa thấy input: thử bấm Upload trước
        if not inputs:
            self._click_upload_photo_button(driver)
            time.sleep(0.8)
            try:
                inputs = driver.execute_script(
                    r"""
                    const roots = Array.from(document.querySelectorAll('[role="dialog"]'));
                    if (!roots.length) roots.push(document.body);
                    const out = [];
                    for (const root of roots) {
                      for (const el of root.querySelectorAll('input[type="file"]')) {
                        const ctx = (
                          (el.getAttribute('accept')||'') + ' ' +
                          (root.innerText||'').slice(0, 500)
                        ).toLowerCase();
                        if (/cover|ảnh bìa|カバー/.test(ctx)
                            && !/profile picture|ảnh đại diện|プロフィール写真/.test(ctx)) {
                          continue;
                        }
                        out.push(el);
                      }
                    }
                    return out;
                    """
                )
            except Exception:
                inputs = []
        for input_el in inputs or []:
            try:
                driver.execute_script(
                    "arguments[0].style.display='block';"
                    "arguments[0].style.visibility='visible';"
                    "arguments[0].style.opacity=1;"
                    "arguments[0].removeAttribute('hidden');"
                    "arguments[0].disabled=false;"
                    "arguments[0].style.width='2px';"
                    "arguments[0].style.height='2px';"
                    "arguments[0].style.position='fixed';"
                    "arguments[0].style.left='0';"
                    "arguments[0].style.top='0';"
                    "arguments[0].style.zIndex='999999';",
                    input_el,
                )
                input_el.send_keys(absolute_path)
                time.sleep(1.2)
                if self._is_cover_upload_ui(driver):
                    self._close_cover_mistake_dialogs(driver)
                    continue
                self.logger.info("Đã gửi file ảnh đại diện (dialog)")
                return True
            except Exception:
                continue
        return False

    def _open_www_profile_picture_ui(self, driver: WebDriver) -> bool:
        """
        Mở UI đổi ảnh đại diện trên www.
        Thứ tự: Edit profile → Profile picture; rồi click vòng avatar
        → menu 'Select profile picture' / プロフィール写真を選択.
        Tuyệt đối không bấm Edit cover photo / View stories.
        """
        # --- Cách 1: Edit profile (nút cạnh tên) → Profile picture trong dialog ---
        if self._click_edit_profile_button(driver):
            time.sleep(1.5)
            if self._is_cover_upload_ui(driver):
                self._close_cover_mistake_dialogs(driver)
            else:
                # Trong dialog Edit profile: click "Profile picture" / camera avatar
                if self._click_profile_picture_in_edit_dialog(driver):
                    time.sleep(0.8)
                    # Có thể hiện thêm menu chọn ảnh
                    self._click_select_profile_picture_menu(driver)
                    time.sleep(0.8)
                    if not self._is_cover_upload_ui(driver):
                        if self._avatar_upload_ui_ready(driver):
                            self.logger.info("Đã mở UI ảnh đại diện qua Edit profile")
                            return True
                    self._close_cover_mistake_dialogs(driver)

        # --- Cách 2: Click trực tiếp vòng ảnh đại diện → menu chọn ảnh ---
        if self._click_www_avatar_circle(driver):
            time.sleep(0.8)
            if self._is_cover_upload_ui(driver):
                self._close_cover_mistake_dialogs(driver)
            else:
                # Menu: View stories / View picture / Select picture
                selected = self._click_select_profile_picture_menu(driver)
                time.sleep(1.0)
                if self._is_cover_upload_ui(driver):
                    self._close_cover_mistake_dialogs(driver)
                elif selected:
                    self.logger.info(
                        "Đã mở UI ảnh đại diện qua click avatar + Select picture"
                    )
                    return True
                elif self._avatar_upload_ui_ready(driver):
                    self.logger.info("Đã mở UI ảnh đại diện qua click avatar")
                    return True
                else:
                    self.logger.warning(
                        "Đã click avatar nhưng chưa chọn được "
                        "'Select profile picture' / プロフィール写真を選択"
                    )

        return False

    def _avatar_upload_ui_ready(self, driver: WebDriver) -> bool:
        """Đã vào bước upload/chọn ảnh (có file input hoặc dialog Upload)."""
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "")
            body_low = body.lower()
        except Exception:
            body = ""
            body_low = ""
        # Vẫn đang ở menu avatar (có cả xem tin + chọn ảnh) → chưa sẵn sàng
        if (
            "ストーリーズを見る" in body
            or "view stories" in body_low
            or "プロフィール写真を見る" in body
        ) and (
            "プロフィール写真を選択" in body
            or "select profile picture" in body_low
            or "choose profile picture" in body_low
        ):
            return False

        markers = (
            "upload photo",
            "upload new photo",
            "add photos",
            "tải ảnh lên",
            "写真をアップロード",
            "プロフィール写真を追加",
            "drag and drop",
            "kéo và thả",
            "ドラッグアンドドロップ",
            "crop",
            "切り抜き",
            "reposition",
        )
        if any(m in body_low or m in body for m in markers):
            return True
        try:
            files = driver.find_elements(By.CSS_SELECTOR, "input[type='file']")
            for el in files:
                ctx = self._element_context_text(el)
                if self._looks_like_cover(ctx):
                    continue
                # Ẩn cũng được — dùng để send_keys
                return True
        except Exception:
            pass
        # Dialog role có chữ upload / profile picture editor
        try:
            return bool(
                driver.execute_script(
                    r"""
                    const dlg = document.querySelector('[role="dialog"]');
                    if (!dlg) return false;
                    const t = (dlg.innerText || '').toLowerCase();
                    const raw = dlg.innerText || '';
                    if (/ストーリーズを見る|プロフィール写真を見る/.test(raw)
                        && /プロフィール写真を選択|select profile picture/i.test(raw)) {
                      return false; // vẫn là menu
                    }
                    return /upload|tải|写真をアップロード|choose|select a photo|add photo|crop|切り抜/.test(t)
                      || !!dlg.querySelector('input[type="file"]');
                    """
                )
            )
        except Exception:
            return False

    def _click_select_profile_picture_menu(self, driver: WebDriver) -> bool:
        """
        Bấm mục 'Select / Choose profile picture' trong menu sau khi click avatar.
        Tránh 'View profile picture' / 'View stories' / xem ảnh.
        """
        select_labels = (
            "Select profile picture",
            "Choose profile picture",
            "Update profile picture",
            "Change profile picture",
            "Upload profile picture",
            "Chọn ảnh đại diện",
            "Cập nhật ảnh đại diện",
            "Đổi ảnh đại diện",
            "プロフィール写真を選択",
            "プロフィール写真を更新",
            "プロフィール写真を変更",
        )
        # Không bấm các mục chỉ xem
        view_block = (
            "view profile picture",
            "view stories",
            "see profile picture",
            "xem ảnh đại diện",
            "xem tin",
            "プロフィール写真を見る",
            "ストーリーズを見る",
            "ストーリーを見る",
        )

        # 1) Text / menuitem rõ ràng
        if self._click_text_button(
            driver,
            select_labels,
            exclude_cover=True,
        ):
            # Đảm bảo không nhầm sang "見る" (view) — nhãn select không chứa 見る
            self.logger.info("Đã chọn mục Select profile picture trong menu avatar")
            return True

        # 2) JS: tìm menuitem / role=button khớp select, loại view
        try:
            ok = driver.execute_script(
                r"""
                const selectRe = /select profile picture|choose profile picture|update profile picture|change profile picture|upload profile picture|chọn ảnh đại diện|cập nhật ảnh đại diện|đổi ảnh đại diện|プロフィール写真を選択|プロフィール写真を更新|プロフィール写真を変更/i;
                const viewRe = /view profile picture|view stories|see profile picture|xem ảnh|xem tin|プロフィール写真を見る|ストーリーズを見る|ストーリーを見る/i;
                const coverRe = /cover|ảnh bìa|カバー/i;
                const isVisible = (el) => {
                  const r = el.getBoundingClientRect();
                  const st = window.getComputedStyle(el);
                  return r.width > 20 && r.height > 12
                    && st.visibility !== 'hidden' && st.display !== 'none';
                };
                const climb = (el) => {
                  let p = el;
                  for (let i = 0; i < 6 && p; i++) {
                    const role = (p.getAttribute && p.getAttribute('role')) || '';
                    const tag = (p.tagName || '').toLowerCase();
                    if (tag === 'button' || tag === 'a' || role === 'button'
                        || role === 'menuitem' || role === 'link' || role === 'option') {
                      return p;
                    }
                    p = p.parentElement;
                  }
                  return el;
                };
                const nodes = Array.from(document.querySelectorAll(
                  '[role="menuitem"], [role="option"], [role="button"], button, a, span, div'
                ));
                const hits = [];
                for (const n of nodes) {
                  const t = (n.innerText || n.textContent || '').trim();
                  if (!t || t.length > 80) continue;
                  if (!isVisible(n)) continue;
                  if (viewRe.test(t) || coverRe.test(t)) continue;
                  if (!selectRe.test(t)) continue;
                  // Tránh khớp nhầm "見る" trong chuỗi dài
                  if (/見る/.test(t) && !/選択|更新|変更/.test(t)) continue;
                  hits.push(climb(n));
                }
                if (!hits.length) return false;
                // Ưu tiên nhãn ngắn nhất (đúng hàng menu)
                hits.sort((a,b) =>
                  (a.innerText||'').trim().length - (b.innerText||'').trim().length
                );
                const el = hits[0];
                el.scrollIntoView({block:'center'});
                el.click();
                return true;
                """
            )
            if ok:
                self.logger.info("Đã click Select profile picture (JS menu)")
                return True
        except Exception as exc:
            self.logger.debug(f"JS select profile picture lỗi: {exc}")

        # 3) XPath menuitem chứa chữ chọn/select (không phải xem)
        xpaths = [
            "//*[@role='menuitem' or @role='option' or @role='button']"
            "[contains(., 'Select profile picture') or contains(., 'Choose profile picture') "
            "or contains(., 'Chọn ảnh đại diện') or contains(., 'プロフィール写真を選択')]",
            "//span[normalize-space()='プロフィール写真を選択' "
            "or normalize-space()='Select profile picture' "
            "or normalize-space()='Choose profile picture' "
            "or normalize-space()='Chọn ảnh đại diện']"
            "/ancestor::*[@role='menuitem' or @role='button' or @role='option' or self::a][1]",
        ]
        for xpath in xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if not el.is_displayed():
                        continue
                    text = (el.text or "").strip().lower()
                    # Chặn mục chỉ xem
                    if any(v in text for v in view_block):
                        continue
                    if "見る" in (el.text or "") and "選択" not in (el.text or ""):
                        continue
                    try:
                        ActionChains(driver).move_to_element(el).pause(0.1).click().perform()
                    except Exception:
                        try:
                            el.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", el)
                    self.logger.info("Đã click Select profile picture (XPath)")
                    time.sleep(0.6)
                    return True
            except Exception:
                continue
        return False

    def _click_edit_profile_button(self, driver: WebDriver) -> bool:
        """Click đúng nút 'Edit profile' — không phải Edit cover photo."""
        edit_markers = (
            "edit profile",
            "chỉnh sửa trang cá nhân",
            "chỉnh sửa hồ sơ",
            "プロフィールを編集",
        )
        xpaths = [
            "//*[@role='button' or self::button]"
            "[.//span[normalize-space()='Edit profile'] "
            "or normalize-space()='Edit profile']",
            "//*[@role='button' or self::button]"
            "[.//span[normalize-space()='Chỉnh sửa trang cá nhân'] "
            "or normalize-space()='Chỉnh sửa trang cá nhân']",
            "//*[@role='button' or self::button]"
            "[.//span[normalize-space()='Chỉnh sửa hồ sơ'] "
            "or normalize-space()='Chỉnh sửa hồ sơ']",
            "//*[@role='button' or self::button]"
            "[.//span[normalize-space()='プロフィールを編集'] "
            "or normalize-space()='プロフィールを編集']",
            "//*[@aria-label='Edit profile' or @aria-label='Chỉnh sửa trang cá nhân' "
            "or @aria-label='Chỉnh sửa hồ sơ' or @aria-label='プロフィールを編集']",
        ]
        for xpath in xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if not el.is_displayed():
                        continue
                    text = (el.text or "").strip().lower()
                    aria = (el.get_attribute("aria-label") or "").lower()
                    if "cover" in text or "ảnh bìa" in text:
                        continue
                    if "cover" in aria or "ảnh bìa" in aria:
                        continue
                    blob = f"{text} {aria}"
                    if not any(m in blob for m in edit_markers):
                        continue
                    try:
                        ActionChains(driver).move_to_element(el).pause(0.1).click().perform()
                    except Exception:
                        try:
                            el.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", el)
                    return True
            except Exception:
                continue
        return False

    def _click_profile_picture_in_edit_dialog(self, driver: WebDriver) -> bool:
        """Trong dialog Edit profile: bấm Profile picture / camera trên avatar."""
        # Text rõ ràng
        if self._click_text_button(
            driver,
            ("Profile picture", "Ảnh đại diện", "Add profile picture", "Thêm ảnh đại diện",
             "プロフィール写真", "プロフィール写真を追加"),
            exclude_cover=True,
            require_profile_hint=True,
        ):
            return True

        xpaths = [
            "//*[@role='dialog']//*[@aria-label='Update profile picture' "
            "or @aria-label='Cập nhật ảnh đại diện' "
            "or @aria-label='プロフィール写真を更新' "
            "or @aria-label='Edit profile picture' "
            "or @aria-label='Chỉnh sửa ảnh đại diện' "
            "or @aria-label='プロフィール写真を編集' "
            "or @aria-label='Add profile picture' "
            "or @aria-label='Thêm ảnh đại diện' "
            "or @aria-label='プロフィール写真を追加' "
            "or @aria-label='Profile picture' "
            "or @aria-label='Ảnh đại diện' "
            "or @aria-label='プロフィール写真']",
            "//*[@role='dialog']//*[@role='button' or self::button]"
            "[contains(@aria-label,'profile picture') "
            "or contains(@aria-label,'ảnh đại diện') "
            "or contains(@aria-label,'プロフィール写真')]",
        ]
        if self._click_first_xpath(driver, xpaths, exclude_cover=True):
            return True

        # JS: trong dialog, click phần tử tròn bên trái (avatar), bỏ nút cover
        try:
            ok = driver.execute_script(
                r"""
                const dialog = document.querySelector('[role="dialog"]');
                if (!dialog) return false;
                const reject = /cover|ảnh bìa|カバー/i;
                const want = /profile picture|ảnh đại diện|プロフィール写真|camera|update|edit|add/i;
                const buttons = Array.from(dialog.querySelectorAll(
                  '[role="button"], button, a, [tabindex="0"]'
                ));
                for (const el of buttons) {
                  const aria = (el.getAttribute('aria-label') || '');
                  const text = (el.innerText || '').trim();
                  const blob = (aria + ' ' + text).toLowerCase();
                  if (reject.test(blob)) continue;
                  if (!want.test(blob) && !/profile picture|ảnh đại diện|プロフィール写真/i.test(aria)) continue;
                  const r = el.getBoundingClientRect();
                  if (r.width < 20 || r.height < 20) continue;
                  el.scrollIntoView({block:'center'});
                  el.click();
                  return true;
                }
                // Fallback: ảnh/svg tròn trong dialog (avatar preview)
                const imgs = Array.from(dialog.querySelectorAll('img, image, svg'));
                for (const img of imgs) {
                  const r = img.getBoundingClientRect();
                  if (r.width < 60 || r.width > 220) continue;
                  if (Math.abs(r.width - r.height) > 30) continue; // gần vuông/tròn
                  let p = img;
                  for (let i = 0; i < 6 && p; i++) {
                    const role = (p.getAttribute && p.getAttribute('role')) || '';
                    const tag = (p.tagName || '').toLowerCase();
                    if (tag === 'a' || role === 'button' || role === 'link') {
                      const blob = ((p.getAttribute('aria-label')||'') + (p.innerText||'')).toLowerCase();
                      if (reject.test(blob)) break;
                      p.click();
                      return true;
                    }
                    p = p.parentElement;
                  }
                }
                return false;
                """
            )
            return bool(ok)
        except Exception:
            return False

    def _click_www_avatar_circle(self, driver: WebDriver) -> bool:
        """Click vòng ảnh đại diện trên trang profile (không đụng cover)."""
        xpaths = [
            "//*[@aria-label='Update profile picture' or @aria-label='Cập nhật ảnh đại diện' "
            "or @aria-label='プロフィール写真を更新']",
            "//*[@aria-label='Edit profile picture' or @aria-label='Chỉnh sửa ảnh đại diện' "
            "or @aria-label='プロフィール写真を編集']",
            "//*[@aria-label='Profile picture' or @aria-label='Ảnh đại diện' "
            "or @aria-label='プロフィール写真']",
            "//*[@aria-label='Profile picture actions' or @aria-label='Tùy chọn ảnh đại diện' "
            "or @aria-label='プロフィール写真のオプション']",
            "//img[contains(@alt,'profile picture') or contains(@alt,'Ảnh đại diện') "
            "or contains(@alt,'ảnh đại diện') or contains(@alt,'プロフィール写真')]"
            "/ancestor::*[@role='button' or self::a][1]",
            "//*[@role='button'][contains(@aria-label,'profile picture') "
            "or contains(@aria-label,'ảnh đại diện') "
            "or contains(@aria-label,'プロフィール写真')]",
        ]
        for xpath in xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if not el.is_displayed():
                        continue
                    aria = (el.get_attribute("aria-label") or "").lower()
                    if "cover" in aria or "ảnh bìa" in aria:
                        continue
                    try:
                        ActionChains(driver).move_to_element(el).pause(0.15).click().perform()
                    except Exception:
                        try:
                            el.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", el)
                    return True
            except Exception:
                continue

        # JS: vòng tròn ảnh bên trái header (x nhỏ, gần vuông), bỏ Edit cover bên phải
        try:
            ok = driver.execute_script(
                r"""
                const reject = /cover|ảnh bìa|edit cover/i;
                const candidates = [];
                for (const el of document.querySelectorAll(
                  '[role="button"], a, [tabindex="0"]'
                )) {
                  const aria = (el.getAttribute('aria-label') || '').toLowerCase();
                  const text = (el.innerText || '').trim().toLowerCase();
                  if (reject.test(aria) || reject.test(text)) continue;
                  const r = el.getBoundingClientRect();
                  // Avatar thường nằm nửa trái, cao vừa, gần tròn
                  if (r.left > window.innerWidth * 0.45) continue;
                  if (r.top < 40 || r.top > 520) continue;
                  if (r.width < 70 || r.width > 220) continue;
                  if (Math.abs(r.width - r.height) > 40) continue;
                  let score = 0;
                  if (/profile picture|ảnh đại diện/.test(aria)) score += 10;
                  if (el.querySelector('img, image, svg')) score += 3;
                  // Gần mép trái hơn = avatar hơn
                  score += Math.max(0, 10 - r.left / 80);
                  candidates.push({el, score, left: r.left});
                }
                if (!candidates.length) return false;
                candidates.sort((a,b) => b.score - a.score || a.left - b.left);
                const target = candidates[0].el;
                target.setAttribute('data-fbauto', 'avatar-circle');
                target.scrollIntoView({block:'center'});
                target.click();
                return true;
                """
            )
            return bool(ok)
        except Exception:
            return False

    def _abort_if_cover(self, driver: WebDriver, reason: str) -> bool:
        """Nếu đang ở UI ảnh bìa → Cancel ngay, trả True (= đã abort)."""
        if not self._is_cover_upload_ui(driver):
            return False
        self.logger.warning(f"Phát hiện UI ảnh bìa ({reason}) — hủy, không lưu")
        self._close_cover_mistake_dialogs(driver)
        self._save_diagnostic(driver, reason)
        return True

    # -------------------------------------------- Accounts Center helpers

    def _open_accounts_center_facebook_profile(self, driver: WebDriver) -> bool:
        """
        Mở Accounts Center → click đúng hàng profile Facebook
        (ví dụ: "Shannon Stegall" + dòng "Facebook"), bỏ qua Instagram.

        UI thực tế (từ ảnh chẩn đoán): danh sách dưới heading "Profiles",
        mỗi hàng là khối có ảnh + tên + nhãn Facebook/Instagram + chevron.
        XPath role=link/button thường không khớp → dùng JS tìm theo text.
        """
        driver.get(settings.FACEBOOK_ACCOUNTS_CENTER_PROFILES_URL)
        self._wait_document_ready(driver)
        self._dismiss_overlays(driver)
        # Accounts Center render chậm / lazy
        self._wait_accounts_center_profiles_list(driver)

        # Đảm bảo đang ở mục Profiles (sidebar) — nhưng KHÔNG nhầm với heading
        self._ensure_accounts_center_profiles_section(driver)
        time.sleep(0.8)

        before_url = (driver.current_url or "").lower()
        if self._click_facebook_profile_row(driver):
            time.sleep(2.0)
            if self._accounts_center_profile_detail_ready(driver, before_url):
                self.logger.info("Đã vào chi tiết profile Facebook (Accounts Center)")
                return True
            self.logger.warning(
                "Đã click hàng Facebook nhưng chưa vào trang chi tiết — thử lại"
            )
            # Thử click lần 2 (đôi khi lần 1 chỉ focus)
            if self._click_facebook_profile_row(driver):
                time.sleep(2.5)
                if self._accounts_center_profile_detail_ready(driver, before_url):
                    self.logger.info("Đã vào chi tiết profile Facebook (lần 2)")
                    return True

        # Log DOM để debug
        self._log_accounts_center_candidates(driver)
        diag = self._save_diagnostic(driver, "ac_no_facebook_row")
        self.logger.warning(
            "Không chọn được profile Facebook trong Accounts Center"
            + (f"; ảnh: {diag}" if diag else "")
        )
        return False

    def _wait_accounts_center_profiles_list(self, driver: WebDriver) -> None:
        """Chờ danh sách Profiles / Hồ sơ (Facebook hoặc Instagram) xuất hiện."""

        def list_ready(d):
            try:
                body = (d.find_element(By.TAG_NAME, "body").text or "").lower()
            except Exception:
                return False
            has_network = "facebook" in body or "instagram" in body
            has_section = (
                "profiles" in body
                or "hồ sơ" in body
                or "ho so" in body
                or "personal details" in body
                or "thông tin cá nhân" in body
                or "プロフィール" in body
                or "個人の情報" in body
            )
            return has_network and has_section

        try:
            WebDriverWait(driver, 20, poll_frequency=0.5).until(list_ready)
        except Exception:
            self.logger.warning("Timeout chờ danh sách Profiles Accounts Center")
        time.sleep(1.0)

    def _ensure_accounts_center_profiles_section(self, driver: WebDriver) -> None:
        """Click sidebar 'Profiles and personal details' nếu chưa active."""
        # Chỉ click item sidebar, tránh heading giữa trang
        sidebar_xpaths = [
            "//nav//*[@role='link' or @role='button' or self::a]"
            "[.//span[contains(., 'Profiles and personal details') "
            "or contains(., 'Hồ sơ và thông tin cá nhân') "
            "or contains(., 'プロフィールと個人の情報') "
            "or normalize-space()='Profiles' or normalize-space()='Hồ sơ' "
            "or normalize-space()='プロフィール']]",
            "//*[@role='navigation']//*[@role='link' or @role='button']"
            "[contains(., 'Profiles') or contains(., 'Hồ sơ') "
            "or contains(., 'プロフィール')]",
        ]
        self._click_first_xpath(driver, sidebar_xpaths, exclude_cover=True)
        time.sleep(0.8)

    def _click_facebook_profile_row(self, driver: WebDriver) -> bool:
        """Tìm và click hàng profile có nhãn Facebook (không phải Instagram)."""
        # Cách 1: JavaScript — đáng tin nhất với DOM Accounts Center
        script = r"""
        const reject = /instagram|add accounts|thêm tài khoản|profiles and personal|hồ sơ và thông tin|プロフィールと個人|アカウントを追加/i;
        const isVisible = (el) => {
          if (!el) return false;
          const r = el.getBoundingClientRect();
          const st = window.getComputedStyle(el);
          return r.width > 40 && r.height > 20
            && st.visibility !== 'hidden' && st.display !== 'none';
        };
        const climbClickable = (el) => {
          let p = el;
          for (let i = 0; i < 10 && p; i++) {
            const role = (p.getAttribute && p.getAttribute('role')) || '';
            const tag = (p.tagName || '').toLowerCase();
            const href = p.getAttribute && p.getAttribute('href');
            const tab = p.getAttribute && p.getAttribute('tabindex');
            if (tag === 'a' || role === 'link' || role === 'button' || role === 'row'
                || tab === '0' || href) {
              return p;
            }
            p = p.parentElement;
          }
          return el;
        };

        // Ưu tiên: span/div đúng chữ "Facebook" rồi leo lên hàng cha
        const nodes = Array.from(document.querySelectorAll('span, div, a'));
        const exact = [];
        for (const n of nodes) {
          const t = (n.textContent || '').trim();
          if (t === 'Facebook' || t === 'facebook') {
            const row = climbClickable(n);
            const rowText = (row.innerText || row.textContent || '');
            if (reject.test(rowText)) continue;
            if (!isVisible(row)) continue;
            // Hàng profile thường có tên + Facebook, cao vừa phải
            const h = row.getBoundingClientRect().height;
            if (h < 36 || h > 220) continue;
            exact.push(row);
          }
        }
        const fireClick = (el) => {
          el.scrollIntoView({block: 'center'});
          const opts = {bubbles: true, cancelable: true, view: window};
          try {
            el.dispatchEvent(new PointerEvent('pointerdown', opts));
          } catch (e) {}
          el.dispatchEvent(new MouseEvent('mousedown', opts));
          try {
            el.dispatchEvent(new PointerEvent('pointerup', opts));
          } catch (e) {}
          el.dispatchEvent(new MouseEvent('mouseup', opts));
          el.dispatchEvent(new MouseEvent('click', opts));
          if (typeof el.click === 'function') el.click();
        };

        if (exact.length) {
          fireClick(exact[0]);
          return 'exact-facebook-label';
        }

        // Fallback: khối text chứa Facebook, không Instagram, có >= 2 dòng
        const blocks = Array.from(document.querySelectorAll(
          'a, [role="link"], [role="button"], [role="row"], [tabindex="0"]'
        ));
        for (const el of blocks) {
          if (!isVisible(el)) continue;
          const text = (el.innerText || '').trim();
          if (!/facebook/i.test(text)) continue;
          if (reject.test(text)) continue;
          const lines = text.split(/\n+/).map(s => s.trim()).filter(Boolean);
          if (lines.length < 2) continue;
          const h = el.getBoundingClientRect().height;
          if (h < 40 || h > 220) continue;
          fireClick(el);
          return 'block-facebook';
        }
        return null;
        """
        try:
            result = driver.execute_script(script)
            if result:
                self.logger.info(f"Click profile Facebook bằng JS ({result})")
                return True
        except Exception as exc:
            self.logger.warning(f"JS click Facebook profile lỗi: {exc}")

        # Cách 2: Selenium — tìm text node "Facebook" rồi click ancestor
        try:
            labels = driver.find_elements(
                By.XPATH,
                "//*[normalize-space()='Facebook' or normalize-space()='facebook']",
            )
            for label in labels:
                try:
                    if not label.is_displayed():
                        continue
                    # Leo lên tối đa 8 cấp tìm phần tử click được
                    clickable = None
                    current = label
                    for _ in range(8):
                        parent = current.find_element(By.XPATH, "..")
                        text = (parent.text or "").lower()
                        if "instagram" in text:
                            break
                        if "profiles and personal" in text and "shannon" not in text:
                            # Quá rộng (cả trang) — dừng
                            if len(text) > 400:
                                break
                        role = (parent.get_attribute("role") or "").lower()
                        tag = parent.tag_name.lower()
                        href = parent.get_attribute("href") or ""
                        tabindex = parent.get_attribute("tabindex")
                        size = parent.size or {}
                        h = int(size.get("height") or 0)
                        if h and (h < 36 or h > 220):
                            current = parent
                            continue
                        if (
                            tag == "a"
                            or role in ("link", "button", "row")
                            or tabindex == "0"
                            or href
                        ):
                            clickable = parent
                            break
                        current = parent
                    if clickable is None:
                        continue
                    driver.execute_script(
                        "arguments[0].scrollIntoView({block:'center'});",
                        clickable,
                    )
                    time.sleep(0.3)
                    try:
                        clickable.click()
                    except Exception:
                        driver.execute_script("arguments[0].click();", clickable)
                    self.logger.info("Click profile Facebook bằng Selenium ancestor")
                    return True
                except Exception:
                    continue
        except Exception as exc:
            self.logger.debug(f"Selenium ancestor click lỗi: {exc}")

        return False

    def _accounts_center_profile_detail_ready(
        self, driver: WebDriver, before_url: str
    ) -> bool:
        """Đã vào trang chi tiết nếu thấy menu Name / Profile picture / Username."""
        time.sleep(0.5)
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            body = ""
        url = (driver.current_url or "").lower()

        strong_markers = (
            "profile picture",
            "ảnh đại diện",
            "プロフィール写真",
            "username",
            "tên người dùng",
            "ユーザーネーム",
            "change name",
            "đổi tên",
            "your name",
            "tên của bạn",
            "名前",
            "アバター",
        )
        if any(m in body for m in strong_markers):
            return True

        # URL chi tiết thường dài hơn /profiles/ (có id), khác trang list
        if "/profiles/" in url and url.rstrip("/") != before_url.rstrip("/"):
            # Tránh coi cùng URL list là thành công
            tail = url.split("/profiles/", 1)[-1].strip("/")
            if tail and tail not in ("", "profiles"):
                return True

        # Có mục Name / Tên / 名前 đứng riêng (dòng menu)
        try:
            for label in self.LABEL_NAME:
                name_items = driver.find_elements(
                    By.XPATH,
                    "//*[@role='link' or @role='button' or self::a]"
                    f"[.//span[normalize-space()='{label}'] or normalize-space()='{label}']",
                )
                for el in name_items:
                    if el.is_displayed():
                        return True
        except Exception:
            pass
        return False

    def _log_accounts_center_candidates(self, driver: WebDriver) -> None:
        try:
            info = driver.execute_script(
                r"""
                const out = [];
                for (const el of document.querySelectorAll('a, [role="link"], [role="button"], [tabindex="0"]')) {
                  const t = (el.innerText || '').trim().replace(/\s+/g, ' ');
                  if (!t) continue;
                  if (/facebook|instagram/i.test(t)) {
                    out.push(t.slice(0, 120));
                  }
                }
                return out.slice(0, 20);
                """
            )
            self.logger.warning(f"Candidates Accounts Center: {info}")
        except Exception as exc:
            self.logger.debug(f"Không đọc được candidates: {exc}")

    # --------------------------------------------------------- File upload

    def _send_file_safe(
        self, driver: WebDriver, absolute_path: str, profile_only: bool
    ) -> bool:
        """Gửi file vào input, ưu tiên dialog profile picture; loại cover."""
        if self._is_cover_upload_ui(driver):
            self.logger.warning("Bỏ qua gửi file — đang ở UI ảnh bìa")
            return False

        inputs = driver.find_elements(By.CSS_SELECTOR, "input[type='file']")
        ranked: list[tuple[int, object]] = []
        for input_el in inputs:
            try:
                ctx = self._element_context_text(input_el)
                if self._looks_like_cover(ctx):
                    continue
                # Form action chứa cover → bỏ
                try:
                    form = input_el.find_element(By.XPATH, "./ancestor::form[1]")
                    action = (form.get_attribute("action") or "").lower()
                    if "cover" in action:
                        continue
                except Exception:
                    pass
                score = 0
                accept = (input_el.get_attribute("accept") or "").lower()
                if "image" in accept or not accept:
                    score += 2
                if input_el.find_elements(
                    By.XPATH, "./ancestor::*[@role='dialog'][1]"
                ):
                    score += 4
                if any(
                    k in ctx
                    for k in (
                        "profile picture",
                        "ảnh đại diện",
                        "profile photo",
                        "upload profile",
                        "プロフィール写真",
                        "写真をアップロード",
                        "select profile picture",
                    )
                ):
                    score += 8
                # Dialog chọn ảnh JP/EN đang mở
                if any(
                    k in ctx
                    for k in (
                        "おすすめの写真",
                        "recommended photos",
                        "アップロード",
                        "uploads",
                    )
                ):
                    score += 5
                # Từ khóa upload chung — điểm thấp hơn
                if ("upload" in ctx or "アップロード" in ctx) and score < 8:
                    score += 1
                ranked.append((score, input_el))
            except Exception:
                continue

        ranked.sort(key=lambda item: item[0], reverse=True)

        # Nếu đang ở dialog chọn ảnh đại diện: nới điều kiện profile_only
        in_pp_dialog = False
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "")
            in_pp_dialog = (
                "プロフィール写真を選択" in body
                or "select profile picture" in body.lower()
                or "choose profile picture" in body.lower()
                or "chọn ảnh đại diện" in body.lower()
            )
        except Exception:
            pass

        for score, input_el in ranked:
            # profile_only: bắt buộc có tín hiệu profile (score >= 6) hoặc
            # là input duy nhất trong dialog với score >= 4
            # hoặc đang ở dialog chọn ảnh đại diện (score >= 2)
            if profile_only:
                if in_pp_dialog and score >= 2:
                    pass
                elif score < 6 and not (score >= 4 and len(ranked) == 1):
                    continue
            elif score < 2:
                continue
            try:
                driver.execute_script(
                    "arguments[0].style.display='block';"
                    "arguments[0].style.visibility='visible';"
                    "arguments[0].style.opacity=1;"
                    "arguments[0].removeAttribute('hidden');"
                    "arguments[0].disabled=false;"
                    "arguments[0].style.width='2px';"
                    "arguments[0].style.height='2px';"
                    "arguments[0].style.position='fixed';"
                    "arguments[0].style.left='0';"
                    "arguments[0].style.top='0';"
                    "arguments[0].style.zIndex='999999';",
                    input_el,
                )
                input_el.send_keys(absolute_path)
                time.sleep(1.2)
                if self._is_cover_upload_ui(driver):
                    self.logger.warning(
                        "Sau send_keys hiện UI ảnh bìa — hủy, không dùng input này"
                    )
                    self._close_cover_mistake_dialogs(driver)
                    continue
                self.logger.info(f"Đã gửi file ảnh đại diện (score={score})")
                return True
            except Exception as exc:
                self.logger.debug(f"send_keys file lỗi (score={score}): {exc}")
                continue
        return False

    def _click_save_avatar(self, driver: WebDriver) -> bool:
        if self._is_cover_upload_ui(driver):
            self.logger.warning("Không bấm Save — đang ở UI ảnh bìa")
            return False
        dialog_xpaths = [
            "//*[@role='dialog']//*[@role='button' or self::button]"
            "[.//span[normalize-space()='Save' or normalize-space()='Lưu' "
            "or normalize-space()='Save changes' or normalize-space()='Lưu thay đổi' "
            "or normalize-space()='保存' or normalize-space()='変更を保存']]",
            "//*[@role='dialog']//*[@aria-label='Save' or @aria-label='Lưu' "
            "or @aria-label='Save changes' or @aria-label='Lưu thay đổi' "
            "or @aria-label='保存' or @aria-label='変更を保存']",
        ]
        if self._click_first_xpath(driver, dialog_xpaths, exclude_cover=True):
            return True
        return self._click_text_button(
            driver,
            ("Save changes", "Lưu thay đổi", "Save", "Lưu", "変更を保存", "保存"),
            exclude_cover=True,
        )

    def _is_synced_picture_dialog(self, driver: WebDriver) -> bool:
        """Hộp 'profile picture is synced across Facebook and Instagram'."""
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            body = ""
        markers = (
            "profile picture is synced",
            "synced across facebook",
            "manage synced profile picture",
            "syncing profile pictures",
            "ảnh đại diện được đồng bộ",
            "đồng bộ trên facebook",
            "đồng bộ giữa facebook và instagram",
            "quản lý ảnh đại diện đã đồng bộ",
        )
        return any(m in body for m in markers)

    def _is_cover_upload_ui(self, driver: WebDriver) -> bool:
        """
        Chỉ nhận diện khi ĐANG ở editor ảnh bìa (reposition / public banner).
        KHÔNG dùng 'Edit cover photo' — nút này luôn có trên trang profile thường.
        """
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            body = ""
        # Marker của UI đang chỉnh ảnh bìa (không phải nút trên profile)
        active_markers = (
            "your cover photo is public",
            "cover photo is public",
            "drag or use arrow keys to reposition",
            "reposition cover",
            "choose a different cover photo",
            "cover photo is too small",
            "ảnh bìa của bạn là công khai",
            "ảnh bìa công khai",
            "kéo hoặc dùng phím mũi tên",
            "kéo để điều chỉnh ảnh bìa",
            "chọn ảnh bìa khác",
        )
        if any(m in body for m in active_markers):
            return True
        cur = (driver.current_url or "").lower()
        if ("cover_photo" in cur or "edit_cover" in cur) and "profile_picture" not in cur:
            return True
        return False

    def _is_browser_blocked_page(self, driver: WebDriver) -> bool:
        """mbasic/m bị chặn: 'Facebook is not available on this browser'."""
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            return False
        return (
            "not available on this browser" in body
            or "không khả dụng trên trình duyệt" in body
            or "get one of the browsers below" in body
        )

    def _close_cover_mistake_dialogs(self, driver: WebDriver) -> None:
        """Nếu lỡ mở UI ảnh bìa thì Cancel/Close, không Save."""
        if not self._is_cover_upload_ui(driver):
            return
        self.logger.warning("Phát hiện UI ảnh bìa — đang hủy, không lưu")
        self._click_text_button(
            driver,
            ("Cancel", "Hủy", "Close", "Đóng", "Discard", "Bỏ", "キャンセル", "閉じる"),
        )
        # Nút Cancel trên thanh chỉnh cover
        self._click_first_xpath(
            driver,
            [
                "//*[@role='button' or self::button][.//span[normalize-space()='Cancel' or normalize-space()='Hủy' or normalize-space()='キャンセル']]",
                "//*[@aria-label='Cancel' or @aria-label='Hủy' or @aria-label='キャンセル']",
            ],
        )
        time.sleep(0.8)

    # --------------------------------------------------------- Helpers

    @staticmethod
    def _split_name_for_facebook(full_name: str) -> tuple[str, str, str]:
        """
        Map sang First / Middle / Last của form Facebook.
        - 1 từ: First=Last=từ đó
        - 2 từ: First Last (kiểu Tây, ví dụ Shannon Stegall)
        - ≥3 từ: Họ Đệm Tên kiểu Việt → Last=họ, Middle=đệm, First=tên
        """
        parts = [p for p in full_name.split() if p]
        if not parts:
            return "", "", ""
        if len(parts) == 1:
            return parts[0], "", parts[0]
        if len(parts) == 2:
            return parts[0], "", parts[1]
        return parts[-1], " ".join(parts[1:-1]), parts[0]

    def _looks_like_cover(self, text: str) -> bool:
        value = (text or "").lower()
        return any(k in value for k in self.COVER_BLOCKLIST)

    def _element_context_text(self, element) -> str:
        parts: list[str] = []
        for attr in ("aria-label", "alt", "title", "name", "id", "href"):
            try:
                parts.append(element.get_attribute(attr) or "")
            except Exception:
                pass
        try:
            parts.append(element.text or "")
        except Exception:
            pass
        try:
            for ancestor in element.find_elements(
                By.XPATH,
                "./ancestor::*[@role='dialog' or @aria-label or @role='menu'][1]",
            ):
                parts.append(ancestor.get_attribute("aria-label") or "")
                parts.append((ancestor.text or "")[:300])
        except Exception:
            pass
        return " ".join(parts).lower()

    def _find_first(self, driver: WebDriver, selectors: list[str]):
        for css in selectors:
            try:
                for el in driver.find_elements(By.CSS_SELECTOR, css):
                    if el.is_displayed() and el.is_enabled():
                        return el
            except Exception:
                continue
        return None

    def _set_input(self, element, value: str) -> None:
        try:
            element.click()
        except Exception:
            pass
        try:
            element.send_keys(Keys.CONTROL, "a")
            element.send_keys(Keys.DELETE)
        except Exception:
            pass
        try:
            element.clear()
        except Exception:
            pass
        if value:
            element.send_keys(value)

    def _click_first_xpath(
        self,
        driver: WebDriver,
        xpaths: list[str],
        exclude_cover: bool = False,
    ) -> bool:
        for xpath in xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if not el.is_displayed():
                        continue
                    if exclude_cover and self._looks_like_cover(
                        self._element_context_text(el)
                    ):
                        continue
                    try:
                        el.click()
                    except Exception:
                        driver.execute_script("arguments[0].click();", el)
                    return True
            except Exception:
                continue
        return False

    def _click_text_button(
        self,
        driver: WebDriver,
        labels: tuple[str, ...],
        exclude_cover: bool = True,
        require_profile_hint: bool = False,
    ) -> bool:
        """Click phần tử có text/aria khớp nhãn, tránh cover."""
        for label in labels:
            xpaths = [
                f"//*[@role='button' or @role='link' or @role='menuitem' or self::a or self::button]"
                f"[.//span[normalize-space()='{label}'] or normalize-space()='{label}']",
                f"//*[@aria-label='{label}']",
                f"//span[normalize-space()='{label}']/ancestor::*[@role='button' or @role='link' or self::a][1]",
            ]
            for xpath in xpaths:
                try:
                    for el in driver.find_elements(By.XPATH, xpath):
                        if not el.is_displayed():
                            continue
                        ctx = self._element_context_text(el)
                        if exclude_cover and self._looks_like_cover(ctx):
                            continue
                        if require_profile_hint:
                            # Khi chọn "Profile picture", context không được là cover
                            if self._looks_like_cover(ctx):
                                continue
                        try:
                            el.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", el)
                        time.sleep(0.6)
                        return True
                except Exception:
                    continue
        return False

    def _wait_document_ready(self, driver: WebDriver) -> None:
        try:
            WebDriverWait(driver, 15).until(
                lambda d: d.execute_script("return document.readyState")
                in ("interactive", "complete")
            )
        except Exception:
            pass
        time.sleep(1.5)

    def _dismiss_overlays(self, driver: WebDriver) -> None:
        for xpath in (
            "//div[@role='button'][.//span[contains(., 'Allow all') or contains(., 'Cho phép tất cả') or contains(., 'すべて許可')]]",
            "//div[@role='button'][.//span[contains(., 'Not Now') or contains(., 'Để sau') or contains(., '後で')]]",
        ):
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if el.is_displayed():
                        el.click()
                        time.sleep(0.4)
            except Exception:
                continue

    def _save_diagnostic(self, driver: WebDriver, reason: str) -> str:
        try:
            folder = Path(settings.DATA_DIR) / "diagnostics"
            folder.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            path = folder / f"profile_{reason}_{stamp}.png"
            driver.save_screenshot(str(path))
            self.logger.warning(f"Đã lưu ảnh chẩn đoán profile: {path}")
            return str(path)
        except Exception as exc:
            self.logger.warning(f"Không lưu được ảnh chẩn đoán: {exc}")
            return ""
