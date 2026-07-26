"""
Service đăng nhập Facebook bằng Cookie / Access Token.

Luồng chính (đúng thực tế web):
1) Mở https://www.facebook.com/
2) Gắn cookie (c_user, xs, ...) hoặc lấy session từ access token
3) Reload facebook.com → kiểm tra đã login

Không chặn sớm bằng Graph API (dễ báo "hết hạn" nhầm).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import unquote

import requests
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from config import settings
from services.logger_service import LoggerService
from utils.constants import TokenStatus
from utils.helpers import (
    is_access_token,
    mask_token,
    parse_cookies_from_credential,
)


@dataclass
class LoginResult:
    """Kết quả đăng nhập một credential."""

    status: TokenStatus
    message: str
    user_id: str = ""
    user_name: str = ""


class FacebookLoginService:
    """Đăng nhập Facebook qua cookie trên www.facebook.com."""

    def __init__(self, logger: LoggerService | None = None) -> None:
        self.logger = logger or LoggerService()

    def login(
        self,
        driver: WebDriver,
        credential: str,
        login_id: str = "",
        password: str = "",
    ) -> LoginResult:
        """
        1) Đăng nhập bằng cookie/token.
        2) Nếu cookie lỗi (màn hình profile + nút Tiếp tục) và có mật khẩu
           → tự bấm "Tiếp tục" → nhập mật khẩu → đăng nhập.
        """
        credential = (credential or "").strip()
        login_id = (login_id or "").strip()
        password = (password or "").strip()

        if not credential:
            if login_id and password:
                self.logger.info("Không có cookie — đăng nhập bằng mật khẩu")
                return self.continue_with_password(driver, login_id, password)
            return LoginResult(
                TokenStatus.INVALID,
                "Không có cookie/token để đăng nhập",
            )

        self.logger.info("Bước 1 — đăng nhập bằng cookie/token")
        result = self._login_with_token(driver, credential)
        if result.status == TokenStatus.SUCCESS:
            return result

        # Cookie lỗi / ra màn hình "Tiếp tục" + avatar → tự nhập mật khẩu nếu có
        if password:
            self.logger.warning(
                f"Cookie chưa vào được ({result.status.value}) — "
                f"tự bấm Tiếp tục và nhập mật khẩu"
                + (f" (uid={login_id})" if login_id else "")
            )
            return self.continue_with_password(driver, login_id, password)

        return result

    def check_cookie(self, driver: WebDriver, credential: str) -> LoginResult:
        """
        Chỉ kiểm tra cookie/token còn sống hay không.
        Không fallback mật khẩu, không đổi hồ sơ / gửi tin.
        """
        credential = (credential or "").strip()
        if not credential:
            return LoginResult(
                TokenStatus.INVALID,
                "Không có cookie/token để kiểm tra",
            )

        self.logger.info("Kiểm tra cookie còn sống hay không")
        result = self._login_with_token(driver, credential)
        if result.status == TokenStatus.SUCCESS:
            return LoginResult(
                TokenStatus.SUCCESS,
                "Cookie còn sống — đăng nhập được",
                user_id=result.user_id,
                user_name=result.user_name,
            )
        if result.status == TokenStatus.EXPIRED:
            return LoginResult(
                TokenStatus.EXPIRED,
                result.message or "Cookie hết hạn / không còn sống",
                user_id=result.user_id,
                user_name=result.user_name,
            )
        return result

    def continue_with_password(
        self,
        driver: WebDriver,
        login_id: str,
        password: str,
    ) -> LoginResult:
        """
        Cookie lỗi → tự xử lý màn hình Facebook rồi nhập mật khẩu:
        - Nhiều tài khoản: chọn tài khoản đầu tiên
        - Một tài khoản (nút Tiếp tục): bấm Tiếp tục
        - Sau đó điền mật khẩu + đăng nhập
        """
        login_id = (login_id or "").strip()
        password = (password or "").strip()
        if not password:
            return LoginResult(TokenStatus.FAILED, "Chưa có mật khẩu để tiếp tục")

        self.logger.info(
            "Tự động xử lý màn hình cookie lỗi + mật khẩu"
            + (f" (uid={login_id})" if login_id else "")
        )
        try:
            self._dismiss_cookie_banners(driver)

            # Bước A: chưa có ô pass → chọn tài khoản / bấm Tiếp tục
            if not self._wait_password_field(driver, timeout=2):
                progressed = self._progress_cookie_error_screen(driver)
                if progressed:
                    time.sleep(1.5)
                else:
                    self.logger.warning(
                        "Không thao tác được màn hình cookie lỗi — vẫn thử tìm ô mật khẩu"
                    )

            pass_el = self._wait_password_field(driver, timeout=15)
            if pass_el is None:
                # Còn kẹt ở list / Tiếp tục → thử thêm một vòng
                if self._progress_cookie_error_screen(driver):
                    time.sleep(2.0)
                    pass_el = self._wait_password_field(driver, timeout=10)
            if pass_el is None:
                return LoginResult(
                    TokenStatus.FAILED,
                    "Không thấy ô mật khẩu sau khi chọn tài khoản / bấm Tiếp tục",
                )

            # Bước B: điền uid (nếu có ô) + mật khẩu
            if login_id:
                self._fill_login_id_if_present(driver, login_id)
            if not self._fill_react_password(driver, pass_el, password):
                return LoginResult(
                    TokenStatus.FAILED,
                    "Không điền được mật khẩu vào form Facebook",
                )
            self.logger.info("Đã điền mật khẩu — bấm Đăng nhập")

            # Bước C: submit
            if not self._submit_password_form(driver, pass_el):
                pass_el.send_keys(Keys.RETURN)

            try:
                WebDriverWait(driver, 15).until(
                    lambda d: self._is_logged_in(d)
                    or "checkpoint" in (d.current_url or "").lower()
                    or (
                        self._get_cookie_value(d, "c_user")
                        and not self._is_cookie_error_screen(d)
                        and not self._has_visible_password_field(d)
                    )
                )
            except Exception:
                time.sleep(3.0)

            if not self._is_logged_in(driver):
                driver.get(settings.FACEBOOK_HOME_URL)
                time.sleep(2.5)

            result = self._evaluate_login_state(driver)
            if result.status == TokenStatus.SUCCESS:
                result.message = "Đăng nhập thành công (chọn tài khoản + mật khẩu)"
                return result
            if "checkpoint" in (driver.current_url or "").lower():
                return LoginResult(
                    TokenStatus.FAILED,
                    "Gặp checkpoint sau khi nhập mật khẩu — cần xác minh thủ công",
                    user_id=result.user_id,
                )
            if result.status == TokenStatus.EXPIRED or self._has_visible_password_field(
                driver
            ):
                return LoginResult(
                    TokenStatus.FAILED,
                    "Nhập mật khẩu thất bại (sai mật khẩu / cần xác minh)",
                    user_id=result.user_id,
                )
            return result
        except Exception as exc:
            return LoginResult(
                TokenStatus.FAILED, f"Exception tiếp tục mật khẩu: {exc}"
            )

    def _progress_cookie_error_screen(self, driver: WebDriver) -> bool:
        """
        Đẩy tiếp màn hình cookie lỗi:
        1) List nhiều tài khoản → bấm tài khoản đầu tiên
        2) Một tài khoản + nút Tiếp tục → bấm Tiếp tục
        """
        if self._has_visible_password_field(driver):
            return True

        # Ưu tiên: màn hình nhiều tài khoản (ảnh mới)
        if self._is_account_picker_screen(driver) or self._has_saved_account_rows(driver):
            if self._click_first_saved_account(driver):
                time.sleep(1.2)
                # Sau khi chọn tài khoản có thể ra nút Tiếp tục hoặc ô pass
                if self._wait_password_field(driver, timeout=3):
                    return True
                if self._click_primary_continue_button(driver):
                    return True
                return True

        # Màn hình 1 tài khoản + nút xanh Tiếp tục
        if self._click_primary_continue_button(driver):
            return True
        return self._click_continue_buttons(driver)

    def _is_cookie_error_screen(self, driver: WebDriver) -> bool:
        return self._is_account_picker_screen(driver) or self._is_saved_profile_continue_screen(
            driver
        )

    def _is_account_picker_screen(self, driver: WebDriver) -> bool:
        """
        Màn hình list tài khoản đã lưu:
        'Đăng nhập vào Facebook' + các dòng tên + 'Dùng trang cá nhân khác'.
        """
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "")
        except Exception:
            body = ""
        lower = body.lower()
        has_header = (
            "đăng nhập vào facebook" in lower
            or "log into facebook" in lower
            or "log in to facebook" in lower
        )
        has_other = (
            "dùng trang cá nhân khác" in lower
            or "use another profile" in lower
            or "use another account" in lower
            or "log into another account" in lower
        )
        if has_other and self._has_saved_account_rows(driver):
            return True
        return bool(has_header and has_other and not self._has_visible_password_field(driver))

    def _has_saved_account_rows(self, driver: WebDriver) -> bool:
        return len(self._find_saved_account_rows(driver)) > 0

    def _find_saved_account_rows(self, driver: WebDriver) -> list:
        """Tìm các dòng tài khoản đã lưu (avatar + tên + mũi tên)."""
        try:
            rows = driver.execute_script(
                """
                const badExact = new Set([
                    'dùng trang cá nhân khác', 'use another profile',
                    'use another account', 'tạo tài khoản mới', 'create new account',
                    'create new profile', 'đăng nhập vào facebook',
                    'log into facebook', 'log in to facebook', 'tiếp tục', 'continue'
                ]);
                const badPart = ['meta', 'settings', 'cài đặt', 'cookie', 'privacy'];
                const nodes = Array.from(document.querySelectorAll(
                    "div[role='button'], a[role='link'], a[role='button'], li, div[tabindex='0']"
                ));
                const out = [];
                for (const el of nodes) {
                    let text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (!text) continue;
                    const lower = text.toLowerCase();
                    if (badExact.has(lower)) continue;
                    if (badPart.some(b => lower === b)) continue;
                    // Dòng tài khoản thường ngắn, có tên người, không phải nút CTA dài
                    if (text.length < 2 || text.length > 80) continue;
                    if (lower.includes('dùng trang') || lower.includes('tạo tài khoản')) continue;
                    if (lower.includes('use another') || lower.includes('create new')) continue;
                    // Cần có ảnh avatar trong dòng
                    const img = el.querySelector('image, img, svg, div[role="img"]');
                    if (!img) continue;
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden') continue;
                    const r = el.getBoundingClientRect();
                    if (r.width < 120 || r.height < 36) continue;
                    if (r.bottom < 0 || r.top > window.innerHeight) continue;
                    // Tránh lấy cả container cha quá lớn
                    if (r.height > 120) continue;
                    out.push({ el, y: r.top, h: r.height });
                }
                // Khử trùng: bỏ phần tử cha nếu đã có con trong list
                const filtered = [];
                for (const item of out) {
                    const nested = out.some(other =>
                        other.el !== item.el && item.el.contains(other.el)
                    );
                    if (!nested) filtered.push(item);
                }
                filtered.sort((a, b) => a.y - b.y);
                return filtered.map(i => i.el);
                """
            )
            return rows or []
        except Exception as exc:
            self.logger.debug(f"find saved account rows: {exc}")
            return []

    def _click_first_saved_account(self, driver: WebDriver) -> bool:
        """Bấm tài khoản đầu tiên trong list cookie lỗi nhiều TK."""
        rows = self._find_saved_account_rows(driver)
        if not rows:
            # Fallback xpath: dòng có ảnh + mũi tên / role=button phía trên các nút CTA
            try:
                rows = driver.execute_script(
                    """
                    const cta = Array.from(document.querySelectorAll('div[role="button"], button'))
                        .find(el => {
                            const t = (el.innerText || '').toLowerCase();
                            return t.includes('dùng trang cá nhân khác')
                                || t.includes('use another profile');
                        });
                    const scopeTop = cta ? cta.getBoundingClientRect().top : window.innerHeight;
                    const candidates = [];
                    for (const el of document.querySelectorAll("div[role='button'], a")) {
                        const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                        if (!t || t.length > 80) continue;
                        const low = t.toLowerCase();
                        if (low.includes('dùng trang') || low.includes('tạo tài khoản')) continue;
                        if (low.includes('use another') || low.includes('create new')) continue;
                        if (!el.querySelector('img, image, svg')) continue;
                        const r = el.getBoundingClientRect();
                        if (r.top <= 0 || r.top >= scopeTop) continue;
                        if (r.height < 36 || r.height > 120) continue;
                        candidates.push({ el, y: r.top });
                    }
                    candidates.sort((a, b) => a.y - b.y);
                    return candidates.map(c => c.el);
                    """
                ) or []
            except Exception:
                rows = []

        if not rows:
            self.logger.warning("Không tìm thấy dòng tài khoản nào trên màn hình list")
            return False

        first = rows[0]
        try:
            name = (first.text or "").strip().split("\n")[0][:60]
            driver.execute_script(
                "arguments[0].scrollIntoView({block:'center'});", first
            )
            time.sleep(0.15)
            try:
                first.click()
            except Exception:
                driver.execute_script("arguments[0].click();", first)
            self.logger.info(
                f"Đã chọn tài khoản đầu tiên trên list cookie lỗi: {name or '(không rõ tên)'}"
            )
            return True
        except Exception as exc:
            self.logger.warning(f"Bấm tài khoản đầu tiên thất bại: {exc}")
            return False

    def _wait_password_field(self, driver: WebDriver, timeout: float = 12):
        """Chờ ô mật khẩu hiển thị; trả về element hoặc None."""
        end = time.time() + timeout
        while time.time() < end:
            el = self._find_visible_password_field(driver)
            if el is not None:
                return el
            time.sleep(0.35)
        return None

    def _find_visible_password_field(self, driver: WebDriver):
        try:
            for el in driver.find_elements(
                By.CSS_SELECTOR,
                "input#pass, input[name='pass'], input[type='password']",
            ):
                try:
                    if el.is_displayed() and el.is_enabled():
                        return el
                except Exception:
                    continue
        except Exception:
            pass
        return None

    def _has_visible_password_field(self, driver: WebDriver) -> bool:
        return self._find_visible_password_field(driver) is not None

    def _has_password_field(self, driver: WebDriver) -> bool:
        return self._has_visible_password_field(driver)

    def _fill_login_id_if_present(self, driver: WebDriver, login_id: str) -> None:
        try:
            for el in driver.find_elements(
                By.CSS_SELECTOR, "input#email, input[name='email'], input[name='username']"
            ):
                if not el.is_displayed():
                    continue
                current_val = (el.get_attribute("value") or "").strip()
                if not current_val:
                    self._fill_react_input(driver, el, login_id)
                return
        except Exception:
            pass

    def _fill_react_password(self, driver: WebDriver, element, password: str) -> bool:
        """Điền mật khẩu theo cách React/Facebook nhận sự kiện."""
        try:
            driver.execute_script(
                "arguments[0].scrollIntoView({block:'center'});", element
            )
            try:
                element.click()
            except Exception:
                driver.execute_script("arguments[0].focus(); arguments[0].click();", element)
            time.sleep(0.2)

            ok = driver.execute_script(
                """
                const input = arguments[0];
                const value = arguments[1];
                input.focus();
                const proto = window.HTMLInputElement.prototype;
                const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                if (desc && desc.set) {
                    desc.set.call(input, value);
                } else {
                    input.value = value;
                }
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.dispatchEvent(new Event('change', { bubbles: true }));
                input.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }));
                return (input.value || '').length === (value || '').length;
                """,
                element,
                password,
            )
            if ok:
                return True
            # Fallback send_keys
            try:
                element.send_keys(Keys.CONTROL, "a")
                element.send_keys(Keys.BACKSPACE)
            except Exception:
                pass
            element.send_keys(password)
            return bool((element.get_attribute("value") or "").strip())
        except Exception as exc:
            self.logger.debug(f"fill password lỗi: {exc}")
            return False

    def _fill_react_input(self, driver: WebDriver, element, value: str) -> None:
        try:
            driver.execute_script(
                """
                const input = arguments[0];
                const value = arguments[1];
                input.focus();
                const proto = window.HTMLInputElement.prototype;
                const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                if (desc && desc.set) {
                    desc.set.call(input, value);
                } else {
                    input.value = value;
                }
                input.dispatchEvent(new Event('input', { bubbles: true }));
                input.dispatchEvent(new Event('change', { bubbles: true }));
                """,
                element,
                value,
            )
        except Exception:
            try:
                element.clear()
            except Exception:
                pass
            element.send_keys(value)

    def _submit_password_form(self, driver: WebDriver, pass_el) -> bool:
        """Bấm nút Đăng nhập / Tiếp tục trên form đã có mật khẩu."""
        # Ưu tiên nút gần ô password
        try:
            form_btn = driver.execute_script(
                """
                const pass = arguments[0];
                const form = pass.closest('form');
                if (form) {
                    const btn = form.querySelector(
                        "button[name='login'], button[type='submit'], button, div[role='button']"
                    );
                    if (btn) { btn.click(); return true; }
                }
                return false;
                """,
                pass_el,
            )
            if form_btn:
                return True
        except Exception:
            pass
        return self._click_login_or_continue(driver)

    def _is_saved_profile_continue_screen(self, driver: WebDriver) -> bool:
        """
        Nhận diện màn hình cookie lỗi kiểu:
        avatar + tên + nút xanh 'Tiếp tục' + 'Dùng trang cá nhân khác'.
        """
        try:
            body = (driver.find_element(By.TAG_NAME, "body").text or "")
        except Exception:
            body = ""
        lower = body.lower()
        has_continue = "tiếp tục" in lower or (
            "continue" in lower and "continue as" not in lower
        )
        has_other = (
            "dùng trang cá nhân khác" in lower
            or "use another profile" in lower
            or "use another account" in lower
            or "đăng nhập bằng tài khoản khác" in lower
            or "log into another account" in lower
        )
        if has_continue and has_other:
            return True
        return bool(
            has_continue
            and self._find_continue_as_elements(driver)
            and not self._has_visible_password_field(driver)
        )

    def _click_primary_continue_button(self, driver: WebDriver) -> bool:
        """
        Bấm đúng nút xanh 'Tiếp tục' / 'Continue' trên màn hình profile đã lưu.
        Dùng JS để chọn nút khớp text chính xác, tránh bấm nhầm nút khác.
        """
        try:
            clicked = driver.execute_script(
                """
                const labels = new Set(['tiếp tục', 'continue', 'continuar']);
                const badParts = ['khác', 'other', 'tạo', 'create', 'đăng xuất',
                                  'log out', 'settings', 'cài đặt', 'meta'];
                const nodes = Array.from(document.querySelectorAll(
                    "div[role='button'], button, a[role='button'], a[role='link']"
                ));
                const scored = [];
                for (const el of nodes) {
                    let text = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (!text) continue;
                    const lower = text.toLowerCase();
                    // Chỉ lấy nút có text ngắn đúng 'Tiếp tục' / 'Continue'
                    if (!labels.has(lower)) continue;
                    if (badParts.some(b => lower.includes(b))) continue;
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden') continue;
                    if (style.pointerEvents === 'none') continue;
                    const r = el.getBoundingClientRect();
                    if (r.width < 60 || r.height < 24) continue;
                    if (r.bottom < 0 || r.top > window.innerHeight) continue;
                    // Ưu tiên nút to (nút xanh primary) và nằm phía trên
                    scored.push({ el, area: r.width * r.height, y: r.top });
                }
                // span bên trong
                if (!scored.length) {
                    for (const span of document.querySelectorAll('span')) {
                        const lower = (span.innerText || '').replace(/\\s+/g, ' ').trim().toLowerCase();
                        if (!labels.has(lower)) continue;
                        const el = span.closest("div[role='button'], button, a");
                        if (!el) continue;
                        const r = el.getBoundingClientRect();
                        if (r.width < 60 || r.height < 24) continue;
                        scored.push({ el, area: r.width * r.height, y: r.top });
                    }
                }
                if (!scored.length) return false;
                scored.sort((a, b) => (b.area - a.area) || (a.y - b.y));
                const target = scored[0].el;
                target.scrollIntoView({ block: 'center' });
                target.click();
                return true;
                """
            )
            if clicked:
                self.logger.info("Đã tự bấm nút xanh Tiếp tục trên Facebook")
                return True
        except Exception as exc:
            self.logger.debug(f"JS click Tiếp tục lỗi: {exc}")

        # Fallback Selenium xpath chính xác
        for el in self._find_continue_as_elements(driver):
            try:
                driver.execute_script(
                    "arguments[0].scrollIntoView({block:'center'});", el
                )
                time.sleep(0.15)
                try:
                    el.click()
                except Exception:
                    driver.execute_script("arguments[0].click();", el)
                self.logger.info("Đã tự bấm nút Tiếp tục (fallback Selenium)")
                return True
            except Exception:
                continue
        return False

    def _find_continue_as_elements(self, driver: WebDriver) -> list:
        """Tìm nút xanh Tiếp tục / Continue trên màn hình profile đã lưu."""
        found = []
        xpaths = [
            "//div[@role='button'][normalize-space()='Tiếp tục']",
            "//div[@role='button'][normalize-space()='Continue']",
            "//button[normalize-space()='Tiếp tục']",
            "//button[normalize-space()='Continue']",
            "//span[normalize-space()='Tiếp tục']/ancestor::div[@role='button'][1]",
            "//span[normalize-space()='Continue']/ancestor::div[@role='button'][1]",
            "//span[normalize-space()='Tiếp tục']/ancestor::button[1]",
            "//span[normalize-space()='Continue']/ancestor::button[1]",
            "//a[normalize-space()='Tiếp tục']",
            "//a[normalize-space()='Continue']",
        ]
        for xp in xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xp):
                    try:
                        text = (el.text or "").strip().lower()
                        if any(
                            bad in text
                            for bad in ("khác", "other", "tạo", "create")
                        ):
                            continue
                        if el.is_displayed() and el.is_enabled():
                            found.append(el)
                    except Exception:
                        continue
            except Exception:
                continue
        return found

    def _click_continue_as_button(self, driver: WebDriver) -> bool:
        return self._click_primary_continue_button(driver)

    def _click_continue_buttons(self, driver: WebDriver) -> bool:
        """Fallback: bấm Tiếp tục / Continue nếu không khớp nút xanh chuẩn."""
        if self._click_primary_continue_button(driver):
            return True
        xpath_labels = ("Continue", "Tiếp tục")
        for label in xpath_labels:
            try:
                xp = (
                    f"//button[normalize-space()='{label}'] | "
                    f"//div[@role='button'][normalize-space()='{label}'] | "
                    f"//span[normalize-space()='{label}']/ancestor::div[@role='button'][1]"
                )
                for el in driver.find_elements(By.XPATH, xp):
                    text = (el.text or "").strip().lower()
                    if "khác" in text or "other" in text or "tạo" in text or "create" in text:
                        continue
                    if el.is_displayed() and el.is_enabled():
                        driver.execute_script("arguments[0].click();", el)
                        time.sleep(1.0)
                        self.logger.info(f"Đã bấm nút tiếp tục (fallback): {label}")
                        return True
            except Exception:
                continue
        return False

    def _click_login_or_continue(self, driver: WebDriver) -> bool:
        """Bấm nút submit mật khẩu / Đăng nhập."""
        selectors = [
            (By.CSS_SELECTOR, "button[name='login']"),
            (By.CSS_SELECTOR, "button[type='submit']"),
            (
                By.XPATH,
                "//button[normalize-space()='Log in' or normalize-space()='Đăng nhập' "
                "or normalize-space()='Continue' or normalize-space()='Tiếp tục']",
            ),
            (
                By.XPATH,
                "//div[@role='button'][normalize-space()='Log in' or normalize-space()='Đăng nhập' "
                "or normalize-space()='Continue' or normalize-space()='Tiếp tục']",
            ),
            (
                By.XPATH,
                "//span[normalize-space()='Log in' or normalize-space()='Đăng nhập' "
                "or normalize-space()='Continue' or normalize-space()='Tiếp tục']"
                "/ancestor::div[@role='button'][1]",
            ),
        ]
        for by, sel in selectors:
            try:
                for el in driver.find_elements(by, sel):
                    text = (el.text or "").strip().lower()
                    if "khác" in text or "other" in text or "tạo" in text or "create" in text:
                        continue
                    if el.is_displayed() and el.is_enabled():
                        try:
                            el.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", el)
                        return True
            except Exception:
                continue
        return False

    def _login_with_token(self, driver: WebDriver, credential: str) -> LoginResult:
        masked = mask_token(credential)
        self.logger.info(f"Bắt đầu đăng nhập (cookie/web): {masked}")

        try:
            cookies = parse_cookies_from_credential(credential)

            # Access token → thử lấy session cookies, rồi mới fallback URL login
            if not cookies and is_access_token(credential.split("|", 1)[0].strip()):
                token = credential.split("|", 1)[0].strip()
                self.logger.info("Phát hiện access token — lấy session cookie")
                cookies = self._session_cookies_from_access_token(token)
                if not cookies:
                    self.logger.info("Không lấy được cookie từ API — dùng URL device-based login")
                    return self._login_via_access_token_url(driver, token)

            if not cookies:
                return LoginResult(
                    TokenStatus.INVALID,
                    "Không nhận diện được cookie/token. Dùng: c_user=..; xs=..; hoặc uid|xs hoặc EAAA...",
                )

            expected_uid = next(
                (c["value"] for c in cookies if c.get("name") == "c_user"),
                "",
            )

            # 1) Vào Facebook 1 lần — nếu profile đã login đúng uid thì thôi, không xóa cookie rồi login lại
            driver.get(settings.FACEBOOK_HOME_URL)
            time.sleep(2.0)
            if self._is_logged_in(driver, expected_uid):
                self.logger.info(
                    f"Đã có session sẵn (c_user={expected_uid or self._get_cookie_value(driver, 'c_user')}) — bỏ qua inject"
                )
                return self._evaluate_login_state(driver)

            # 2) Chưa login / sai tài khoản → xóa session cũ, gắn cookie mới (vẫn đang ở facebook.com)
            try:
                driver.delete_all_cookies()
            except Exception:
                pass
            self._inject_cookies(driver, cookies)

            # 3) Reload 1 lần để áp dụng session
            driver.get(settings.FACEBOOK_HOME_URL)
            time.sleep(2.5)

            return self._evaluate_login_state(driver)

        except Exception as exc:
            self.logger.error(f"Lỗi đăng nhập {masked}: {exc}")
            return LoginResult(TokenStatus.FAILED, f"Exception: {exc}")

    def _session_cookies_from_access_token(self, token: str) -> list[dict]:
        """
        Đổi access token → session cookies (c_user, xs, ...).
        Dùng API cũ generate_session_cookies — không dùng /me để tránh báo hết hạn nhầm.
        """
        endpoints = [
            (
                "https://api.facebook.com/method/auth.getSessionforApp"
                f"?access_token={token}&format=json&new_app_id=350685531728"
                "&generate_session_cookies=1"
            ),
            (
                "https://api.facebook.com/method/auth.getSessionforApp"
                f"?access_token={token}&format=json&generate_session_cookies=1"
            ),
        ]

        for url in endpoints:
            try:
                resp = requests.get(url, timeout=20)
                data = resp.json()
                if isinstance(data, dict) and data.get("error_code"):
                    self.logger.warning(
                        f"getSessionforApp lỗi: {data.get('error_msg') or data.get('error_code')}"
                    )
                    continue

                session_cookies = []
                if isinstance(data, dict):
                    session_cookies = data.get("session_cookies") or []
                if not session_cookies:
                    continue

                result: list[dict] = []
                for item in session_cookies:
                    name = item.get("name")
                    value = item.get("value")
                    if not name or value is None:
                        continue
                    result.append(
                        {
                            "name": str(name),
                            "value": unquote(str(value)),
                            "domain": ".facebook.com",
                            "path": "/",
                            "secure": True,
                        }
                    )
                if result:
                    self.logger.info(f"Lấy được {len(result)} session cookie từ access token")
                    return result
            except Exception as exc:
                self.logger.debug(f"getSessionforApp exception: {exc}")
                continue
        return []

    def _login_via_access_token_url(self, driver: WebDriver, token: str) -> LoginResult:
        """Fallback: login bằng URL device-based + access_token."""
        try:
            driver.get(settings.FACEBOOK_HOME_URL)
            time.sleep(1.0)
            try:
                driver.delete_all_cookies()
            except Exception:
                pass

            login_url = settings.FACEBOOK_LOGIN_URL.format(token=token)
            driver.get(login_url)
            time.sleep(3.0)
            driver.get(settings.FACEBOOK_HOME_URL)
            time.sleep(2.0)
            return self._evaluate_login_state(driver)
        except Exception as exc:
            return LoginResult(TokenStatus.FAILED, f"Exception token URL: {exc}")

    def _login_with_password(
        self, driver: WebDriver, login_id: str, password: str
    ) -> LoginResult:
        """Đăng nhập bằng uid/email/số điện thoại + mật khẩu (sau khi cookie lỗi)."""
        try:
            try:
                driver.delete_all_cookies()
            except Exception:
                pass

            driver.get(settings.FACEBOOK_LOGIN_PAGE_URL)
            time.sleep(2.5)
            self._dismiss_cookie_banners(driver)

            wait = WebDriverWait(driver, 15)
            try:
                email_el = wait.until(
                    EC.element_to_be_clickable(
                        (By.CSS_SELECTOR, "input#email, input[name='email']")
                    )
                )
                pass_el = wait.until(
                    EC.element_to_be_clickable(
                        (By.CSS_SELECTOR, "input#pass, input[name='pass']")
                    )
                )
            except Exception:
                return LoginResult(
                    TokenStatus.FAILED,
                    "Không tìm thấy form đăng nhập mật khẩu (có thể bị chặn IP/redirect)",
                )

            self._fill_input(driver, email_el, login_id)
            self._fill_input(driver, pass_el, password)

            try:
                btn = driver.find_element(
                    By.CSS_SELECTOR, "button[name='login'], button[type='submit']"
                )
                btn.click()
            except Exception:
                pass_el.send_keys(Keys.RETURN)

            # Chờ redirect khỏi trang login
            try:
                WebDriverWait(driver, 12).until(
                    lambda d: "login" not in (d.current_url or "").lower()
                    or "checkpoint" in (d.current_url or "").lower()
                )
            except Exception:
                time.sleep(3.0)

            driver.get(settings.FACEBOOK_HOME_URL)
            time.sleep(2.5)

            result = self._evaluate_login_state(driver)
            if result.status == TokenStatus.SUCCESS:
                result.message = "Đăng nhập thành công bằng mật khẩu"
                return result
            if "checkpoint" in (driver.current_url or "").lower():
                return LoginResult(
                    TokenStatus.FAILED,
                    "Gặp checkpoint sau khi nhập mật khẩu — cần xác minh thủ công",
                    user_id=result.user_id,
                )
            if result.status == TokenStatus.EXPIRED:
                return LoginResult(
                    TokenStatus.FAILED,
                    "Đăng nhập mật khẩu thất bại (sai mật khẩu / cần xác minh)",
                    user_id=result.user_id,
                )
            return result
        except Exception as exc:
            return LoginResult(TokenStatus.FAILED, f"Exception login mật khẩu: {exc}")

    def _fill_input(self, driver: WebDriver, element, value: str) -> None:
        """Điền ô input ổn định (React/Facebook hay nuốt clear/send_keys)."""
        try:
            element.click()
        except Exception:
            pass
        try:
            element.clear()
        except Exception:
            pass
        try:
            element.send_keys(Keys.CONTROL, "a")
            element.send_keys(Keys.BACKSPACE)
        except Exception:
            pass
        try:
            driver.execute_script(
                "arguments[0].focus(); arguments[0].value = ''; "
                "arguments[0].dispatchEvent(new Event('input', {bubbles:true}));",
                element,
            )
        except Exception:
            pass
        element.send_keys(value)

    def _dismiss_cookie_banners(self, driver: WebDriver) -> None:
        """Đóng banner cookie / consent nếu có (che form login)."""
        selectors = [
            "button[data-testid='cookie-policy-manage-dialog-accept-button']",
            "button[title='Allow all cookies']",
            "button[title='Accept all']",
            "//button[contains(., 'Allow all')]",
            "//button[contains(., 'Accept all')]",
            "//button[contains(., 'Cho phép')]",
            "//button[contains(., 'Accept')]",
        ]
        for sel in selectors:
            try:
                if sel.startswith("//"):
                    els = driver.find_elements(By.XPATH, sel)
                else:
                    els = driver.find_elements(By.CSS_SELECTOR, sel)
                if els:
                    els[0].click()
                    time.sleep(0.5)
                    return
            except Exception:
                continue

    def _inject_cookies(self, driver: WebDriver, cookies: list[dict]) -> None:
        """Gắn cookie vào trình duyệt (bỏ qua cookie lỗi từng cái)."""
        added = 0
        for cookie in cookies:
            try:
                payload = {
                    "name": cookie["name"],
                    "value": cookie["value"],
                    "domain": cookie.get("domain", ".facebook.com"),
                    "path": cookie.get("path", "/"),
                }
                # Một số cookie cần secure
                if cookie.get("secure"):
                    payload["secure"] = True
                driver.add_cookie(payload)
                added += 1
            except Exception as exc:
                self.logger.debug(f"Bỏ qua cookie {cookie.get('name')}: {exc}")
        self.logger.info(f"Đã gắn {added}/{len(cookies)} cookie vào Chrome")

    def _evaluate_login_state(self, driver: WebDriver) -> LoginResult:
        """Đánh giá trạng thái sau khi gắn cookie / login."""
        current = (driver.current_url or "").lower()
        c_user = self._get_cookie_value(driver, "c_user")

        if "checkpoint" in current:
            return LoginResult(
                TokenStatus.FAILED,
                "Gặp checkpoint — cần xác minh thủ công trên Chrome",
                user_id=c_user or "",
            )

        # Màn hình list nhiều TK / avatar + Tiếp tục = cookie chưa vào session thật
        if self._is_cookie_error_screen(driver):
            kind = (
                "list nhiều tài khoản"
                if self._is_account_picker_screen(driver)
                else "nút Tiếp tục"
            )
            return LoginResult(
                TokenStatus.EXPIRED,
                f"Cookie lỗi — đang ở màn hình {kind} (cần mật khẩu)",
                user_id=c_user or "",
            )

        if self._is_logged_in(driver):
            user_id = c_user or ""
            user_name = self._try_read_display_name(driver)
            if user_id and not user_name:
                user_name = self._lookup_name_optional(user_id)
            return LoginResult(
                status=TokenStatus.SUCCESS,
                message="Đăng nhập thành công bằng cookie",
                user_id=user_id,
                user_name=user_name,
            )

        # Còn trang login → cookie chết / hết hạn thật sự trên web
        if "login" in current or self._has_login_form(driver) or not c_user:
            return LoginResult(
                TokenStatus.EXPIRED,
                "Cookie/token không đăng nhập được trên facebook.com (hết hạn hoặc sai)",
            )

        return LoginResult(
            TokenStatus.FAILED,
            f"Không xác nhận được đăng nhập (url={current[:80]})",
            user_id=c_user or "",
        )

    def _lookup_name_optional(self, user_id: str) -> str:
        """Lấy tên công khai nếu được (không dùng access token — bỏ qua nếu lỗi)."""
        try:
            # Không gọi /me bằng token nữa; chỉ trả uid
            return ""
        except Exception:
            return ""

    def _try_read_display_name(self, driver: WebDriver) -> str:
        """Cố đọc tên hiển thị trên giao diện (best-effort)."""
        selectors = [
            "div[aria-label][role='navigation'] a[role='link'] span",
            "a[aria-label][role='link']",
        ]
        for css in selectors:
            try:
                el = driver.find_element(By.CSS_SELECTOR, css)
                text = (el.get_attribute("aria-label") or el.text or "").strip()
                if text and len(text) < 80:
                    return text
            except Exception:
                continue
        return ""

    def _get_cookie_value(self, driver: WebDriver, name: str) -> str:
        try:
            for c in driver.get_cookies():
                if c.get("name") == name:
                    return str(c.get("value") or "")
        except Exception:
            pass
        return ""

    def _has_login_form(self, driver: WebDriver) -> bool:
        try:
            return bool(
                driver.find_elements(By.CSS_SELECTOR, "input[name='email'], #email, input[name='pass']")
            )
        except Exception:
            return False

    def is_logged_in(self, driver: WebDriver, expected_uid: str = "") -> bool:
        """Public: kiểm tra còn session đăng nhập trên facebook.com."""
        return self._is_logged_in(driver, expected_uid)

    def is_logged_out(self, driver: WebDriver) -> bool:
        """True nếu đã bị văng cookie / đang ở màn hình login (check nhanh)."""
        try:
            current = (driver.current_url or "").lower()
            if any(
                marker in current
                for marker in ("/login", "login.php", "/checkpoint", "recover/initiate")
            ):
                return True
            if self._is_cookie_error_screen(driver):
                return True
            if not self._get_cookie_value(driver, "c_user"):
                return True
            return False
        except Exception:
            return True

    def _is_logged_in(self, driver: WebDriver, expected_uid: str = "") -> bool:
        """Đã login nếu có cookie c_user và đang ở feed (không phải màn hình Tiếp tục)."""
        try:
            # Màn hình cookie lỗi: list TK / avatar + Tiếp tục → chưa login thật
            if self._is_cookie_error_screen(driver):
                return False

            c_user = self._get_cookie_value(driver, "c_user")
            if not c_user:
                return False
            if expected_uid and c_user != expected_uid:
                self.logger.info(
                    f"Session hiện tại c_user={c_user} khác uid cần login={expected_uid} — sẽ gắn cookie mới"
                )
                return False

            current = (driver.current_url or "").lower()
            if "login" in current or "checkpoint" in current:
                return False

            # Xác nhận bằng element trang đã login (feed / navigation)
            wait = WebDriverWait(driver, 6)
            selectors = [
                "input[placeholder*='Search']",
                "input[aria-label*='Tìm kiếm']",
                "[aria-label='Your profile']",
                "[aria-label='Trang cá nhân của bạn']",
                "div[role='navigation']",
                "[data-pagelet='ProfileTilesFeed']",
            ]
            for css in selectors:
                try:
                    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, css)))
                    # Có navigation nhưng vẫn còn nút Tiếp tục kiểu login → chưa OK
                    if self._find_continue_as_elements(driver) and self._is_saved_profile_continue_screen(driver):
                        return False
                    return True
                except Exception:
                    continue

            # Không thấy feed/navigation → chưa coi là đã login
            return False
        except Exception:
            return False
