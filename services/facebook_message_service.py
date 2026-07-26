"""
Gửi tin nhắn Messenger tới Page bằng tài khoản cá nhân (sau khi đã login).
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
from utils.helpers import is_driver_alive, is_session_dead_error


@dataclass
class MessageResult:
    """Kết quả gửi tin tới page."""

    ok: bool
    message: str
    # True = bị văng cookie / logout giữa chừng → worker nên đăng nhập lại rồi gửi tiếp
    needs_relogin: bool = False


class FacebookMessageService:
    """Mở thread Messenger với Page ID và gửi nội dung đã cấu hình."""

    # aria-label / placeholder thường gặp (EN + VI + JA)
    COMPOSER_SELECTORS = [
        "div[role='main'] div[aria-label='Message'][contenteditable='true']",
        "div[role='main'] div[aria-label='Tin nhắn'][contenteditable='true']",
        "div[role='main'] div[aria-label='メッセージ'][contenteditable='true']",
        "div[role='main'] div[aria-label='Aa'][contenteditable='true']",
        "div[role='main'] div[role='textbox'][contenteditable='true'][data-lexical-editor='true']",
        "div[role='main'] div[role='textbox'][contenteditable='true']",
        "div[aria-label='Message'][contenteditable='true']",
        "div[aria-label='Tin nhắn'][contenteditable='true']",
        "div[aria-label='メッセージ'][contenteditable='true']",
        "div[aria-label='Aa'][contenteditable='true']",
        "div[role='textbox'][contenteditable='true'][data-lexical-editor='true']",
    ]

    START_CHAT_BUTTON_XPATHS = [
        "//div[@role='button'][.//span[contains(., 'Get started') or contains(., 'Bắt đầu') or contains(., 'はじめる')]]",
        "//div[@role='button'][.//span[contains(., 'Continue') or contains(., 'Tiếp tục') or contains(., '続ける')]]",
        "//div[@role='button'][.//span[normalize-space()='Message' or normalize-space()='Nhắn tin' or normalize-space()='メッセージ']]",
    ]

    def __init__(self, logger: LoggerService | None = None) -> None:
        self.logger = logger or LoggerService()

    def send_to_page(
        self,
        driver: WebDriver,
        page_id: str,
        text: str,
        attachment_path: str = "",
    ) -> MessageResult:
        page_id = (page_id or "").strip()
        text = (text or "").strip()
        attachment_path = (attachment_path or "").strip()
        if not page_id:
            return MessageResult(False, "Chưa có Page ID")
        if not text:
            return MessageResult(False, "Nội dung tin nhắn trống")
        if attachment_path and not Path(attachment_path).is_file():
            return MessageResult(False, "File đính kèm không tồn tại")

        attachment_note = (
            f" + file {Path(attachment_path).name}" if attachment_path else ""
        )
        self.logger.info(
            f"Gửi tin tới page {page_id}: {text[:60]}{attachment_note}"
        )

        try:
            if not is_driver_alive(driver):
                return MessageResult(False, "Chrome session đã chết trước khi gửi tin")

            url = settings.FACEBOOK_MESSENGER_THREAD_URL.format(page_id=page_id)
            driver.get(url)
            self._wait_document_ready(driver)
            self.logger.info(
                f"Messenger đã mở: {driver.current_url[:160]} | {driver.title[:80]}"
            )

            if self._looks_logged_out(driver):
                return MessageResult(
                    False,
                    "Bị văng cookie/session khi mở Messenger — cần đăng nhập lại",
                    needs_relogin=True,
                )

            self._dismiss_overlays(driver)
            self._try_start_conversation(driver)

            composer = self._wait_composer(driver, timeout=12)
            if composer is None:
                # Một số Page chưa từng chat không tạo thread trực tiếp bằng ID.
                # Mở trang Page và bấm nút Nhắn tin để Facebook tự tạo thread.
                page_url = f"https://www.facebook.com/{page_id}"
                self.logger.info("Thread chưa có composer — thử mở trang Page")
                driver.get(page_url)
                self._wait_document_ready(driver)
                if self._looks_logged_out(driver):
                    return MessageResult(
                        False,
                        "Bị văng cookie/session khi mở trang Page — cần đăng nhập lại",
                        needs_relogin=True,
                    )
                self._dismiss_overlays(driver)
                self._try_start_conversation(driver)
                composer = self._wait_composer(driver, timeout=10)

            if composer is None:
                # Fallback cuối cho giao diện compose cũ.
                compose = settings.FACEBOOK_MESSENGER_COMPOSE_URL.format(page_id=page_id)
                self.logger.info("Không thấy composer — thử URL compose")
                driver.get(compose)
                self._wait_document_ready(driver)
                if self._looks_logged_out(driver):
                    return MessageResult(
                        False,
                        "Bị văng cookie/session khi mở compose — cần đăng nhập lại",
                        needs_relogin=True,
                    )
                self._dismiss_overlays(driver)
                self._try_start_conversation(driver)
                composer = self._wait_composer(driver, timeout=8)

            if composer is None:
                if self._looks_logged_out(driver):
                    return MessageResult(
                        False,
                        "Không thấy ô soạn tin vì đã bị logout — cần đăng nhập lại",
                        needs_relogin=True,
                    )
                diagnostic = self._save_diagnostic(driver, page_id, "no_composer")
                return MessageResult(
                    False,
                    "Không tìm thấy ô soạn tin Messenger"
                    + (f"; ảnh kiểm tra: {diagnostic}" if diagnostic else ""),
                )

            # 1) Đính kèm file trước (bắt buộc có preview nếu có file)
            attached_name = ""
            if attachment_path:
                attached_name = Path(attachment_path).name
                if not self._attach_file(driver, attachment_path, require_preview=True):
                    diagnostic = self._save_diagnostic(
                        driver, page_id, "attachment_failed"
                    )
                    return MessageResult(
                        False,
                        f"Không đính kèm được file {attached_name} — tạm dừng, "
                        "chưa gửi Page này"
                        + (f"; ảnh kiểm tra: {diagnostic}" if diagnostic else ""),
                    )

            # Sau đính kèm: overlay/preview có thể che ô nhập — dọn rồi tìm lại
            self._dismiss_overlays(driver)
            composer = self._wait_composer(driver, timeout=6) or composer

            # 2) Nhập nội dung + bấm Gửi
            if not self._type_send_and_verify(driver, composer, text):
                diagnostic = self._save_diagnostic(driver, page_id, "send_unverified")
                return MessageResult(
                    False,
                    "Không gửi / không xác minh được tin đã gửi"
                    + (f"; ảnh kiểm tra: {diagnostic}" if diagnostic else ""),
                )

            # 3) Xác minh trong hội thoại: đủ nội dung + file (nếu có)
            verified, verify_msg = self._verify_sent_in_thread(
                driver, text, attached_name
            )
            if not verified:
                diagnostic = self._save_diagnostic(driver, page_id, "verify_failed")
                return MessageResult(
                    False,
                    f"{verify_msg} — tạm dừng, không sang Page khác"
                    + (f"; ảnh kiểm tra: {diagnostic}" if diagnostic else ""),
                )

            self.logger.info(f"Đã xác minh gửi thành công tới page {page_id}: {verify_msg}")
            return MessageResult(True, f"Đã gửi và xác minh tới page {page_id}: {verify_msg}")

        except Exception as exc:
            self.logger.error(f"Lỗi gửi tin page {page_id}: {exc}")
            err = str(exc)
            if is_session_dead_error(err):
                return MessageResult(False, f"Chrome session đã chết: {err}")
            return MessageResult(False, f"Lỗi gửi tin: {exc}")

    def _wait_composer(self, driver: WebDriver, timeout: float | None = None):
        """Chờ tất cả selector trong MỘT timeout chung, không nhân timeout."""
        combined = ", ".join(self.COMPOSER_SELECTORS)

        def find_visible_composer(current_driver):
            candidates = current_driver.find_elements(By.CSS_SELECTOR, combined)
            # Ô soạn hội thoại thường là textbox hiển thị cuối cùng; tránh ô search.
            for el in reversed(candidates):
                try:
                    if not el.is_displayed() or not el.is_enabled():
                        continue
                    label = (
                        el.get_attribute("aria-label")
                        or el.get_attribute("data-placeholder")
                        or ""
                    ).lower()
                    if "search" in label or "tìm kiếm" in label or "検索" in label:
                        continue
                    return el
                except Exception:
                    continue
            return False

        try:
            return WebDriverWait(
                driver,
                timeout or settings.MESSAGE_SEND_TIMEOUT,
                poll_frequency=0.4,
            ).until(find_visible_composer)
        except Exception:
            self._log_visible_textboxes(driver)
            return None

    def _wait_document_ready(self, driver: WebDriver) -> None:
        try:
            WebDriverWait(driver, 15).until(
                lambda d: d.execute_script("return document.readyState")
                in ("interactive", "complete")
            )
        except Exception:
            pass
        time.sleep(1.5)

    def _looks_logged_out(self, driver: WebDriver) -> bool:
        """True nếu đang ở trang login / list tài khoản / mất session cookie."""
        try:
            current = (driver.current_url or "").lower()
            if any(
                marker in current
                for marker in (
                    "/login",
                    "login.php",
                    "/checkpoint",
                    "recover/initiate",
                )
            ):
                return True

            # Mất cookie session
            try:
                names = {c.get("name") for c in driver.get_cookies()}
                if "c_user" not in names:
                    # Trang messenger/facebook mà không có c_user → logout
                    if "facebook.com" in current or "messenger.com" in current:
                        return True
            except Exception:
                pass

            # Form login / list tài khoản đã lưu
            try:
                body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
            except Exception:
                body = ""
            if "dùng trang cá nhân khác" in body or "use another profile" in body:
                return True
            if "đăng nhập vào facebook" in body and (
                "tạo tài khoản mới" in body or "create new account" in body
            ):
                return True
            if driver.find_elements(
                By.CSS_SELECTOR, "input#email, input[name='email'], input#pass, input[name='pass']"
            ):
                # Có form login rõ ràng và không có composer messenger
                if not driver.find_elements(
                    By.CSS_SELECTOR,
                    "div[role='textbox'][contenteditable='true']",
                ):
                    return True
        except Exception:
            return False
        return False

    def _try_start_conversation(self, driver: WebDriver) -> None:
        """Bấm Get started / Message nếu đây là conversation mới với page."""
        for xpath in self.START_CHAT_BUTTON_XPATHS:
            try:
                buttons = driver.find_elements(By.XPATH, xpath)
                for btn in buttons:
                    if btn.is_displayed():
                        btn.click()
                        time.sleep(1.5)
                        return
            except Exception:
                continue

    def _dismiss_overlays(self, driver: WebDriver) -> None:
        """Đóng popup cookie / dialog / lớp phủ che ô chat."""
        # Escape vài lần — đóng menu/dialog nhanh
        try:
            body = driver.find_element(By.TAG_NAME, "body")
            for _ in range(3):
                body.send_keys(Keys.ESCAPE)
                time.sleep(0.2)
        except Exception:
            pass

        dismiss_xpaths = [
            "//div[@role='button'][.//span[contains(., 'Allow all') or contains(., 'Cho phép') or contains(., 'すべて許可')]]",
            "//div[@role='button'][.//span[contains(., 'Not Now') or contains(., 'Để sau') or contains(., '後で')]]",
            "//*[@role='dialog']//*[@aria-label='Close' or @aria-label='Đóng' or @aria-label='閉じる']",
            "//*[@aria-label='Close' or @aria-label='Đóng' or @aria-label='閉じる'][@role='button']",
            "//div[@role='button'][.//span[normalize-space()='OK' or normalize-space()='Got it' or normalize-space()='Đã hiểu']]",
        ]
        for xpath in dismiss_xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xpath):
                    if el.is_displayed():
                        try:
                            el.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", el)
                        time.sleep(0.35)
            except Exception:
                continue

        # Ẩn lớp phủ cố định nếu còn (không phá Messenger)
        try:
            driver.execute_script(
                r"""
                const dialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
                for (const d of dialogs) {
                  const t = (d.innerText || '').slice(0, 200).toLowerCase();
                  // Không đóng dialog đính kèm / composer
                  if (/attach|đính kèm|preview|remove attachment|gỡ file/.test(t)) continue;
                  const closeBtn = d.querySelector(
                    '[aria-label="Close"], [aria-label="Đóng"], [aria-label="閉じる"]'
                  );
                  if (closeBtn) { closeBtn.click(); }
                }
                """
            )
        except Exception:
            pass

    def _focus_composer(self, driver: WebDriver, composer) -> bool:
        """Focus ô chat mà không bị element click intercepted."""
        try:
            driver.execute_script(
                "arguments[0].scrollIntoView({block:'center', inline:'nearest'});",
                composer,
            )
        except Exception:
            pass
        time.sleep(0.2)

        # 1) JS focus + click (không phụ thuộc hit-test)
        try:
            driver.execute_script(
                """
                const el = arguments[0];
                el.focus();
                el.dispatchEvent(new MouseEvent('mousedown', {bubbles:true}));
                el.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));
                el.dispatchEvent(new MouseEvent('click', {bubbles:true}));
                """,
                composer,
            )
            return True
        except Exception:
            pass

        # 2) ActionChains
        try:
            ActionChains(driver).move_to_element(composer).pause(0.1).click().perform()
            return True
        except Exception:
            pass

        # 3) Native click cuối
        try:
            composer.click()
            return True
        except Exception as exc:
            self.logger.debug(f"Focus composer thất bại: {exc}")
            return False

    @staticmethod
    def _has_non_bmp(text: str) -> bool:
        """True nếu chuỗi có ký tự ngoài BMP (emoji U+10000+) — send_keys không gõ được."""
        return any(ord(ch) > 0xFFFF for ch in (text or ""))

    def _clear_composer(self, driver: WebDriver, composer) -> None:
        """Xóa sạch ô soạn (JS selectAll+delete, fallback Ctrl+A+Backspace)."""
        try:
            driver.execute_script(
                """
                const el = arguments[0];
                el.focus();
                const sel = window.getSelection();
                const range = document.createRange();
                range.selectNodeContents(el);
                sel.removeAllRanges();
                sel.addRange(range);
                try { document.execCommand('selectAll', false, null); } catch (e) {}
                try { document.execCommand('delete', false, null); } catch (e) {}
                """,
                composer,
            )
        except Exception:
            pass
        try:
            active = driver.switch_to.active_element
            target = active if active is not None else composer
            target.send_keys(Keys.CONTROL, "a")
            target.send_keys(Keys.BACKSPACE)
        except Exception:
            try:
                composer.send_keys(Keys.CONTROL, "a")
                composer.send_keys(Keys.BACKSPACE)
            except Exception:
                pass

    def _insert_text_js(self, driver: WebDriver, composer, text: str) -> bool:
        """
        Thay toàn bộ nội dung composer, giữ xuống dòng + emoji.
        Lexical/Messenger: insertText một phát sẽ nuốt \\n → chèn từng dòng
        rồi insertLineBreak (tương đương Shift+Enter, không gửi tin).
        """
        try:
            ok = driver.execute_script(
                """
                const el = arguments[0];
                const val = arguments[1] == null ? '' : String(arguments[1]);
                el.focus();

                const sel = window.getSelection();
                const range = document.createRange();
                range.selectNodeContents(el);
                sel.removeAllRanges();
                sel.addRange(range);
                try { document.execCommand('selectAll', false, null); } catch (e) {}
                try { document.execCommand('delete', false, null); } catch (e) {}

                const lines = val.replace(/\\r\\n/g, '\\n').replace(/\\r/g, '\\n').split('\\n');

                function insertLineBreak() {
                  // 1) beforeinput kiểu Lexical (Shift+Enter)
                  try {
                    const ev = new InputEvent('beforeinput', {
                      bubbles: true,
                      cancelable: true,
                      inputType: 'insertLineBreak',
                      data: null
                    });
                    if (!el.dispatchEvent(ev)) {
                      // Lexical đã xử lý (preventDefault)
                      return true;
                    }
                  } catch (e) {}
                  // 2) execCommand
                  try {
                    if (document.execCommand('insertLineBreak')) return true;
                  } catch (e) {}
                  try {
                    if (document.execCommand('insertParagraph')) return true;
                  } catch (e) {}
                  // 3) chèn <br> thủ công vào selection
                  try {
                    const br = document.createElement('br');
                    const s = window.getSelection();
                    if (s.rangeCount) {
                      const r = s.getRangeAt(0);
                      r.deleteContents();
                      r.insertNode(br);
                      r.setStartAfter(br);
                      r.collapse(true);
                      s.removeAllRanges();
                      s.addRange(r);
                      el.dispatchEvent(new InputEvent('input', {
                        bubbles: true,
                        inputType: 'insertLineBreak'
                      }));
                      return true;
                    }
                  } catch (e) {}
                  return false;
                }

                for (let i = 0; i < lines.length; i++) {
                  if (i > 0) insertLineBreak();
                  if (lines[i].length) {
                    document.execCommand('insertText', false, lines[i]);
                  }
                }
                return true;
                """,
                composer,
                text,
            )
            time.sleep(0.4)
            return bool(ok)
        except Exception as exc:
            self.logger.debug(f"insertText JS lỗi: {exc}")
            return False

    def _insert_text_with_shift_enter(
        self, driver: WebDriver, composer, text: str
    ) -> bool:
        """
        Chèn từng dòng bằng JS insertText, xuống dòng bằng Shift+Enter.
        An toàn hơn Enter thường (Enter = gửi tin).
        """
        try:
            self._clear_composer(driver, composer)
            self._focus_composer(driver, composer)
            lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
            for i, line in enumerate(lines):
                # Lexical có thể thay node → lấy lại ô đang focus
                try:
                    target = driver.switch_to.active_element
                except Exception:
                    target = composer
                if line:
                    driver.execute_script(
                        """
                        const el = arguments[0];
                        const val = arguments[1];
                        el.focus();
                        document.execCommand('insertText', false, val);
                        """,
                        target,
                        line,
                    )
                    time.sleep(0.08)
                if i < len(lines) - 1:
                    ActionChains(driver).key_down(Keys.SHIFT).send_keys(
                        Keys.ENTER
                    ).key_up(Keys.SHIFT).perform()
                    time.sleep(0.1)
            time.sleep(0.25)
            return True
        except Exception as exc:
            self.logger.debug(f"Shift+Enter insert lỗi: {exc}")
            return False

    def _type_send_and_verify(self, driver: WebDriver, composer, text: str) -> bool:
        self._dismiss_overlays(driver)
        self._focus_composer(driver, composer)
        time.sleep(0.25)

        has_emoji = self._has_non_bmp(text)
        multiline = "\n" in (text or "")

        # Một lần chèn duy nhất
        if multiline:
            # Messenger/Lexical: Shift+Enter giữ xuống dòng ổn định hơn insertLineBreak giả
            self.logger.info(
                "Nội dung nhiều dòng — chèn từng dòng + Shift+Enter"
            )
            if not self._insert_text_with_shift_enter(driver, composer, text):
                self._insert_text_js(driver, composer, text)
        elif has_emoji:
            self.logger.info("Nội dung có emoji — chèn bằng JS insertText")
            self._insert_text_js(driver, composer, text)
        else:
            self._clear_composer(driver, composer)
            typed_ok = False
            try:
                active = driver.switch_to.active_element
                target = active if active is not None else composer
                target.send_keys(text)
                typed_ok = True
            except Exception as exc:
                self.logger.warning(
                    f"send_keys lỗi ({exc}) — thử chèn bằng JS insertText"
                )
            if not typed_ok:
                self._insert_text_js(driver, composer, text)

        fresh = self._wait_composer(driver, timeout=3) or composer

        # Kiểm tra xuống dòng đã được giữ chưa; nếu mất thì chèn lại bằng Shift+Enter
        if multiline and not self._composer_has_newlines(fresh, text):
            self.logger.info(
                "Composer mất xuống dòng — chèn lại bằng Shift+Enter"
            )
            self._focus_composer(driver, fresh)
            self._insert_text_with_shift_enter(driver, fresh, text)
            fresh = self._wait_composer(driver, timeout=2) or fresh

        # Chỉ chèn lại khi composer trống / thiếu hẳn — tránh nhân đôi
        if not self._composer_has_text(fresh, text):
            self.logger.info("Composer chưa có nội dung — chèn lại một lần")
            self._focus_composer(driver, fresh)
            if multiline:
                self._insert_text_with_shift_enter(driver, fresh, text)
            else:
                self._insert_text_js(driver, fresh, text)
            fresh = self._wait_composer(driver, timeout=2) or fresh
            if not self._composer_has_text(fresh, text):
                self.logger.warning("Composer không chứa nội dung sau khi nhập")
                return False
        elif self._composer_text_duplicated(fresh, text):
            self.logger.info("Phát hiện nội dung bị nhân đôi — sửa lại một lần")
            self._focus_composer(driver, fresh)
            if multiline:
                self._insert_text_with_shift_enter(driver, fresh, text)
            else:
                self._insert_text_js(driver, fresh, text)
            fresh = self._wait_composer(driver, timeout=2) or fresh

        # Ưu tiên nút Gửi (ổn định hơn Enter khi có file đính kèm)
        if self._click_send_button(driver):
            if self._wait_composer_cleared(driver, fresh):
                return True

        try:
            fresh.send_keys(Keys.ENTER)
        except Exception:
            try:
                driver.switch_to.active_element.send_keys(Keys.ENTER)
            except Exception:
                pass
        if self._wait_composer_cleared(driver, fresh):
            return True

        # Thử lại nút Gửi
        if self._click_send_button(driver):
            return self._wait_composer_cleared(driver, fresh)
        return False

    def _click_send_button(self, driver: WebDriver) -> bool:
        send_selectors = [
            "div[aria-label='Send']",
            "div[aria-label='Gửi']",
            "div[aria-label='送信']",
            "div[role='button'][aria-label='Send']",
            "div[role='button'][aria-label='Gửi']",
            "div[role='button'][aria-label='送信']",
            "[aria-label='Send'][role='button']",
            "[aria-label='Gửi'][role='button']",
            "[aria-label='送信'][role='button']",
        ]
        for css in send_selectors:
            try:
                for btn in driver.find_elements(By.CSS_SELECTOR, css):
                    if not btn.is_displayed() or not btn.is_enabled():
                        continue
                    try:
                        ActionChains(driver).move_to_element(btn).pause(0.1).click().perform()
                    except Exception:
                        try:
                            btn.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", btn)
                    time.sleep(0.4)
                    return True
            except Exception:
                continue
        # XPath text
        for label in ("Send", "Gửi", "送信"):
            try:
                xpath = (
                    f"//*[@role='button'][.//span[normalize-space()='{label}'] "
                    f"or normalize-space()='{label}']"
                )
                for btn in driver.find_elements(By.XPATH, xpath):
                    if btn.is_displayed():
                        driver.execute_script("arguments[0].click();", btn)
                        time.sleep(0.4)
                        return True
            except Exception:
                continue
        return False

    def _attach_file(
        self,
        driver: WebDriver,
        attachment_path: str,
        *,
        require_preview: bool = True,
    ) -> bool:
        """Đưa file vào composer Messenger và chờ Facebook nhận file."""
        absolute_path = str(Path(attachment_path).resolve())
        filename = Path(absolute_path).name

        def file_inputs():
            return driver.find_elements(By.CSS_SELECTOR, "input[type='file']")

        inputs = file_inputs()
        if not inputs:
            # Một số giao diện chỉ render input sau khi bấm nút đính kèm.
            attach_xpaths = [
                "//*[@role='button' and (@aria-label='Attach a file' or @aria-label='Đính kèm file' or @aria-label='Đính kèm tệp' or @aria-label='ファイルを添付')]",
                "//*[@role='button'][.//span[contains(., 'Attach file') or contains(., 'Đính kèm file') or contains(., 'Đính kèm tệp') or contains(., 'ファイルを添付')]]",
            ]
            for xpath in attach_xpaths:
                try:
                    button = next(
                        (
                            el
                            for el in driver.find_elements(By.XPATH, xpath)
                            if el.is_displayed()
                        ),
                        None,
                    )
                    if button:
                        button.click()
                        time.sleep(0.8)
                        break
                except Exception:
                    continue
            inputs = file_inputs()

        # Ưu tiên input nhận mọi loại file; input ảnh/video để sau.
        inputs.sort(
            key=lambda el: bool((el.get_attribute("accept") or "").strip())
        )
        for input_el in inputs:
            try:
                input_el.send_keys(absolute_path)
                self.logger.info(f"Đã chọn file đính kèm: {filename}")
                if self._wait_attachment_ready(driver, filename):
                    self.logger.info(f"Messenger đã tạo preview file: {filename}")
                    return True
                self.logger.warning(
                    f"Chưa thấy preview file {filename} trong composer"
                )
                if require_preview:
                    continue
                return True
            except Exception as exc:
                self.logger.debug(
                    f"Input file không nhận {filename}: {type(exc).__name__}"
                )
                continue

        self.logger.warning(
            f"Không đính kèm được file vào Messenger: {filename}"
        )
        return False

    def _verify_sent_in_thread(
        self,
        driver: WebDriver,
        text: str,
        attachment_filename: str = "",
    ) -> tuple[bool, str]:
        """
        Xác minh tin đã xuất hiện trong hội thoại (đã gửi).
        Nếu có file: bắt buộc thấy cả nội dung và file; thiếu file → lỗi.
        """
        # Chờ tin xuất hiện trên thread
        time.sleep(1.2)
        text_ok = False
        file_ok = not bool(attachment_filename)
        deadline = time.time() + 12.0
        while time.time() < deadline:
            text_ok = self._thread_has_outgoing_text(driver, text)
            if attachment_filename:
                file_ok = self._thread_has_outgoing_attachment(
                    driver, attachment_filename
                )
            if text_ok and file_ok:
                break
            time.sleep(0.6)

        if text_ok and file_ok:
            if attachment_filename:
                return True, f"đã gửi nội dung + file {attachment_filename}"
            return True, "đã gửi nội dung"

        if text_ok and attachment_filename and not file_ok:
            return (
                False,
                f"Chỉ gửi được nội dung, không gửi được file đính kèm "
                f"{attachment_filename}",
            )

        if (not text_ok) and attachment_filename and file_ok:
            return (
                False,
                f"Thấy file {attachment_filename} nhưng không thấy nội dung đã gửi",
            )

        if not text_ok:
            return False, "Không thấy nội dung đã gửi trong hội thoại"

        return False, "Không xác minh được tin đã gửi"

    def _thread_has_outgoing_text(self, driver: WebDriver, text: str) -> bool:
        """Tìm nội dung vừa gửi trong các tin nhắn (ưu tiên tin đi)."""
        if not (text or "").strip():
            return True
        try:
            found = driver.execute_script(
                """
                const expected = (arguments[0] || '').replace(/\\s+/g, ' ').trim();
                if (!expected) return true;
                const head = expected.slice(0, 24);
                const firstLine = expected.split('\\n')[0].trim();
                const roots = [
                    ...document.querySelectorAll(
                        "div[role='row'], div[data-scope='messages_table'] div, " +
                        "div[aria-label*='You sent'], div[aria-label*='Bạn đã gửi'], " +
                        "div[dir='auto']"
                    )
                ];
                for (const el of roots) {
                    const t = (el.innerText || el.textContent || '')
                        .replace(/\\s+/g, ' ').trim();
                    if (!t || t.length > 2000) continue;
                    if (expected && t.includes(expected.slice(0, Math.min(40, expected.length))))
                        return true;
                    if (firstLine && firstLine.length >= 4 && t.includes(firstLine))
                        return true;
                    if (head && head.length >= 8 && t.includes(head))
                        return true;
                }
                // Fallback: body text
                const body = (document.body.innerText || '').replace(/\\s+/g, ' ');
                if (firstLine && firstLine.length >= 4 && body.includes(firstLine))
                    return true;
                if (head && head.length >= 8 && body.includes(head))
                    return true;
                return false;
                """,
                text,
            )
            return bool(found)
        except Exception as exc:
            self.logger.debug(f"verify outgoing text: {exc}")
            return False

    def _thread_has_outgoing_attachment(
        self, driver: WebDriver, filename: str
    ) -> bool:
        """Tìm dấu hiệu file/ảnh vừa gửi gần cuối hội thoại (tin đi)."""
        marker = Path(filename).stem[:12].lower()
        ext = Path(filename).suffix.lower().lstrip(".")
        try:
            found = driver.execute_script(
                """
                const marker = (arguments[0] || '').toLowerCase();
                const ext = (arguments[1] || '').toLowerCase();
                const composer = document.querySelector(
                    "div[role='textbox'][contenteditable='true']"
                );
                const composerTop = composer
                    ? composer.getBoundingClientRect().top
                    : window.innerHeight;

                // Ưu tiên media nằm ngay trên ô soạn tin (tin vừa gửi)
                const media = document.querySelectorAll(
                    "div[role='main'] img[src*='scontent'], " +
                    "div[role='main'] img[src*='fbcdn'], " +
                    "div[role='main'] video, " +
                    "div[role='main'] a[href*='scontent'], " +
                    "div[role='main'] a[download], " +
                    "div[role='main'] [aria-label*='Open attachment'], " +
                    "div[role='main'] [aria-label*='Open file'], " +
                    "div[role='main'] [aria-label*='Mở tệp'], " +
                    "div[role='main'] [aria-label*='Photo'], " +
                    "div[role='main'] [aria-label*='Ảnh'], " +
                    "div[role='main'] [aria-label*='File'], " +
                    "div[role='main'] [aria-label*='Tệp']"
                );
                let nearest = null;
                let nearestDist = Infinity;
                for (const el of media) {
                    const r = el.getBoundingClientRect();
                    if (r.width < 20 || r.height < 20) continue;
                    if (r.bottom <= 0 || r.top >= composerTop) continue;
                    const dist = composerTop - r.bottom;
                    if (dist >= 0 && dist < nearestDist) {
                        nearestDist = dist;
                        nearest = el;
                    }
                }
                // Media gần composer (trong ~900px) → coi là tin vừa gửi
                if (nearest && nearestDist < 900) return true;

                const body = (document.body.innerText || '').toLowerCase();
                if (marker && marker.length >= 3 && body.includes(marker))
                    return true;
                if (ext && marker && body.includes(marker) && body.includes('.' + ext))
                    return true;
                return false;
                """,
                marker,
                ext,
            )
            return bool(found)
        except Exception as exc:
            self.logger.debug(f"verify outgoing attachment: {exc}")
            return False

    @staticmethod
    def _wait_attachment_ready(driver: WebDriver, filename: str) -> bool:
        """Chờ preview đính kèm thật sự (không chỉ dựa vào nút Gửi)."""
        # Preview có thể rút gọn tên, nên dùng phần đầu của stem.
        filename_marker = Path(filename).stem[:12].lower()

        def preview_ready(current_driver):
            try:
                body_text = (
                    current_driver.find_element(By.TAG_NAME, "body").text or ""
                ).lower()
                if filename_marker and filename_marker in body_text:
                    return True

                remove_selectors = (
                    "[aria-label*='Remove attachment'], "
                    "[aria-label*='Remove'], "
                    "[aria-label*='Gỡ'], "
                    "[aria-label*='Xóa file'], "
                    "[aria-label*='Xóa tệp'], "
                    "[aria-label*='Remove file']"
                )
                if any(
                    el.is_displayed()
                    for el in current_driver.find_elements(
                        By.CSS_SELECTOR, remove_selectors
                    )
                ):
                    return True

                # Thumbnail / chip preview gần ô soạn tin
                preview = current_driver.execute_script(
                    """
                    const composer = document.querySelector(
                        "div[role='textbox'][contenteditable='true']"
                    );
                    if (!composer) return false;
                    let root = composer;
                    for (let i = 0; i < 8 && root.parentElement; i++) {
                        root = root.parentElement;
                    }
                    const imgs = root.querySelectorAll(
                        "img[src*='blob:'], img[src*='scontent'], " +
                        "img[src*='fbcdn'], video, [data-visualcompletion='media-vc-image']"
                    );
                    for (const img of imgs) {
                        const r = img.getBoundingClientRect();
                        if (r.width >= 24 && r.height >= 24) return true;
                    }
                    const chip = root.querySelector(
                        "[aria-label*='attachment'], [aria-label*='đính kèm'], " +
                        "[aria-label*='file'], [aria-label*='tệp']"
                    );
                    return !!(chip && chip.getBoundingClientRect().width > 0);
                    """
                )
                return bool(preview)
            except Exception:
                return False

        try:
            return bool(
                WebDriverWait(driver, 20, poll_frequency=0.5).until(preview_ready)
            )
        except Exception:
            return False

    @staticmethod
    def _composer_has_text(composer, expected: str) -> bool:
        try:
            actual = (
                composer.text
                or composer.get_attribute("textContent")
                or composer.get_attribute("innerText")
                or ""
            )
        except Exception:
            return False

        def _norm(s: str) -> str:
            # Bỏ emoji ngoài BMP + gộp khoảng trắng/xuống dòng để so khớp ổn định
            s = "".join(ch for ch in (s or "") if ord(ch) <= 0xFFFF)
            return " ".join(s.split())

        exp = _norm(expected)
        act = _norm(actual)
        if not exp:
            # Nội dung chỉ toàn emoji → coi như đã nhập nếu composer có ký tự nào đó
            return bool((actual or "").strip())
        if exp in act:
            return True
        # Khớp mềm theo dòng đầu (contenteditable có thể tách newline thành node riêng)
        first_line = _norm(expected.splitlines()[0]) if expected.splitlines() else ""
        if first_line and first_line in act:
            return True
        # Khớp theo phần đầu chuỗi (>=12 ký tự) đề phòng cắt cuối
        head = exp[:12]
        return bool(head) and head in act

    @staticmethod
    def _composer_has_newlines(composer, expected: str) -> bool:
        """
        True nếu composer vẫn giữ cấu trúc xuống dòng (không gộp thành 1 dòng).
        Dùng innerText (giữ \\n) thay vì textContent.
        """
        try:
            actual = (
                composer.get_attribute("innerText")
                or composer.text
                or ""
            )
        except Exception:
            return False
        exp_breaks = max(0, (expected or "").count("\n"))
        if exp_breaks == 0:
            return True
        act_breaks = actual.count("\n")
        # Cho phép thiếu 1-2 break do render, nhưng không được về 0 khi expected có nhiều dòng
        if exp_breaks >= 2:
            return act_breaks >= max(1, exp_breaks // 2)
        return act_breaks >= 1

    @staticmethod
    def _composer_text_duplicated(composer, expected: str) -> bool:
        """True nếu nội dung trong composer bị lặp lại gần như 2 lần expected."""
        try:
            actual = (
                composer.text
                or composer.get_attribute("textContent")
                or composer.get_attribute("innerText")
                or ""
            )
        except Exception:
            return False

        def _norm(s: str) -> str:
            s = "".join(ch for ch in (s or "") if ord(ch) <= 0xFFFF)
            return " ".join(s.split())

        exp = _norm(expected)
        act = _norm(actual)
        if not exp or not act:
            return False
        # Composer dài hơn ~1.6× expected và chứa expected ít nhất 2 lần
        if len(act) < int(len(exp) * 1.6):
            return False
        return act.count(exp) >= 2 or (exp + exp) in act.replace(" ", "")

    def _wait_composer_cleared(self, driver: WebDriver, composer) -> bool:
        def is_cleared(_driver):
            try:
                content = (
                    composer.text
                    or composer.get_attribute("textContent")
                    or composer.get_attribute("innerText")
                    or ""
                )
                return not content.strip()
            except Exception:
                # React có thể thay node composer sau khi gửi; stale cũng là dấu hiệu gửi.
                return True

        try:
            return bool(
                WebDriverWait(driver, 6, poll_frequency=0.25).until(is_cleared)
            )
        except Exception:
            return False

    def _log_visible_textboxes(self, driver: WebDriver) -> None:
        try:
            details = []
            for el in driver.find_elements(
                By.CSS_SELECTOR, "[role='textbox'], [contenteditable='true']"
            ):
                if el.is_displayed():
                    details.append(
                        {
                            "aria": el.get_attribute("aria-label"),
                            "placeholder": el.get_attribute("data-placeholder"),
                            "tag": el.tag_name,
                        }
                    )
            self.logger.warning(
                f"Không thấy composer; URL={driver.current_url[:160]}; "
                f"textbox hiển thị={details[:10]}"
            )
        except Exception as exc:
            self.logger.warning(f"Không đọc được DOM Messenger: {exc}")

    def _save_diagnostic(
        self, driver: WebDriver, page_id: str, reason: str
    ) -> str:
        """Lưu ảnh cục bộ khi lỗi để biết Facebook đang hiển thị màn hình nào."""
        try:
            folder = Path(settings.DATA_DIR) / "diagnostics"
            folder.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            path = folder / f"messenger_{page_id}_{reason}_{stamp}.png"
            driver.save_screenshot(str(path))
            self.logger.warning(f"Đã lưu ảnh chẩn đoán Messenger: {path}")
            return str(path)
        except Exception as exc:
            self.logger.warning(f"Không lưu được ảnh chẩn đoán: {exc}")
            return ""
