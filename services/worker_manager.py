"""
WorkerManager — quản lý hàng đợi token + thread pool Chrome.
Hỗ trợ Start / Pause / Resume / Stop an toàn.
"""

from __future__ import annotations

import queue
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from config import settings
from models.app_state import AppState
from models.token_item import TokenItem
from services.chrome_service import ChromeService
from services.facebook_login_service import FacebookLoginService
from services.facebook_message_service import FacebookMessageService
from services.facebook_profile_service import FacebookProfileService
from services.logger_service import LoggerService
from utils.constants import TokenStatus
from utils.helpers import is_driver_alive, is_session_dead_error, mask_token

StatusCallback = Callable[[TokenItem], None]
DoneCallback = Callable[[], None]


class WorkerManager:
    """
    Điều phối nhiều worker:
    - Mỗi worker lấy 1 TokenItem từ queue
    - Mở Chrome profile riêng → login → (tuỳ chọn) gửi tin tới Page → cập nhật status
    - Thành công: giữ cửa sổ Chrome (detach) để dùng tiếp
    - Tôn trọng Pause / Stop từ AppState
    """

    def __init__(
        self,
        state: AppState,
        logger: LoggerService | None = None,
        on_status: StatusCallback | None = None,
        on_done: DoneCallback | None = None,
    ) -> None:
        self.state = state
        self.logger = logger or LoggerService()
        self.chrome_service = ChromeService(self.logger)
        self.login_service = FacebookLoginService(self.logger)
        self.message_service = FacebookMessageService(self.logger)
        self.profile_service = FacebookProfileService(self.logger)
        self.on_status = on_status
        self.on_done = on_done

        # Phần tử queue: TokenItem hoặc None (sentinel khi Stop)
        self._queue: queue.Queue[TokenItem | None] = queue.Queue()
        self._executor: ThreadPoolExecutor | None = None
        self._running = False
        self._lock = threading.Lock()
        # Số worker còn trong _worker_loop (chưa thoát thật sự)
        self._active_workers = 0
        # Driver đang dùng theo worker_id — để Stop đóng ngay, bỏ block Selenium
        self._active_drivers: dict[int, object] = {}
        # Giữ tham chiếu driver thành công để GC không làm lạ (detach vẫn giữ cửa sổ)
        self._kept_drivers: list = []
        # Số cửa sổ Chrome đồng thời → dùng để chia lưới màn hình
        self._window_count = 1
        # "pipeline" = login + hồ sơ + nhắn tin | "check_cookies" = chỉ kiểm tra cookie
        self._job_kind = "pipeline"

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def job_kind(self) -> str:
        return self._job_kind

    def start(self, tokens: list[TokenItem], thread_count: int) -> None:
        self._begin_job(tokens, thread_count, job_kind="pipeline")

    def check_cookies(self, tokens: list[TokenItem], thread_count: int) -> None:
        """Chỉ mở Chrome + gắn cookie để kiểm tra còn sống — không gửi tin / đổi hồ sơ."""
        self._begin_job(tokens, thread_count, job_kind="check_cookies")

    def _begin_job(
        self,
        tokens: list[TokenItem],
        thread_count: int,
        *,
        job_kind: str,
    ) -> None:
        with self._lock:
            if self._running or self._active_workers > 0:
                self.logger.warning(
                    "Worker đang chạy / chưa thoát hết — bỏ qua Start trùng"
                )
                return
            self._running = True
            self._active_workers = 0
            self._active_drivers.clear()
            self._job_kind = job_kind

        self.state.request_start()
        self.state.tokens = tokens
        self.state.thread_count = max(1, min(thread_count, settings.MAX_THREAD_COUNT))

        # Đổ queue
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        pending_msg = (
            "Chờ kiểm tra cookie"
            if job_kind == "check_cookies"
            else "Trong hàng đợi"
        )
        for item in tokens:
            item.update_status(TokenStatus.PENDING, pending_msg)
            self._notify(item)
            self._queue.put(item)

        workers = min(self.state.thread_count, len(tokens)) or 1
        self._window_count = workers
        if job_kind == "check_cookies":
            self.logger.info(
                f"Check cookie — {len(tokens)} tài khoản, {workers} luồng"
            )
        else:
            self.logger.info(f"Start — {len(tokens)} token, {workers} luồng")

        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="FBWorker")
        for i in range(workers):
            self._executor.submit(self._worker_loop, i + 1)

        # Theo dõi khi queue xong
        threading.Thread(target=self._watch_completion, daemon=True).start()

    def pause(self) -> None:
        self.state.request_pause()
        self.logger.info(
            "Đã Pause — tạm dừng giữa các bước / trước token tiếp theo"
        )

    def resume(self) -> None:
        self.state.request_resume()
        self.logger.info("Đã Resume — tiếp tục xử lý")

    def stop(self) -> None:
        self.state.request_stop()
        self.logger.info("Đang Stop — chờ worker kết thúc...")

        # Đánh dấu token còn pending
        for item in self.state.tokens:
            if item.status in (TokenStatus.PENDING, TokenStatus.PAUSED, TokenStatus.RUNNING):
                # Chỉ đổi PENDING/PAUSED; RUNNING sẽ tự cập nhật khi worker thoát
                if item.status != TokenStatus.RUNNING:
                    item.update_status(TokenStatus.STOPPED, "Đã dừng bởi người dùng")
                    self._notify(item)

        # Đẩy sentinel để worker thoát nếu đang block get()
        workers = self.state.thread_count
        for _ in range(workers):
            self._queue.put(None)

        # Đóng Chrome đang mở để bỏ block Selenium (login/gửi tin)
        self._force_close_active_drivers()

    def _watch_completion(self) -> None:
        """Chờ worker thoát thật sự rồi mới shutdown / reset cờ."""
        while self._running:
            time.sleep(0.4)

            if self.state.should_stop():
                # Đóng driver lần nữa nếu worker vừa tạo Chrome mới sau Stop
                self._force_close_active_drivers()
                if self._wait_workers_exit(timeout=90.0):
                    break
                # Hết timeout: vẫn shutdown để UI không kẹt
                self.logger.warning(
                    "Stop timeout — vẫn còn worker chưa thoát, buộc kết thúc phiên"
                )
                break

            pending_or_running = any(
                t.status in (TokenStatus.PENDING, TokenStatus.RUNNING, TokenStatus.PAUSED)
                for t in self.state.tokens
            )
            if not pending_or_running and self._queue.empty():
                # Đợi worker thoát vòng lặp (có thể đang log / cleanup)
                if self._wait_workers_exit(timeout=30.0):
                    break

        self._shutdown()

    def _wait_workers_exit(self, timeout: float) -> bool:
        """Trả về True nếu mọi worker đã thoát trong thời gian timeout."""
        deadline = time.time() + max(0.0, timeout)
        while time.time() < deadline:
            with self._lock:
                active = self._active_workers
            if active <= 0:
                return True
            if self.state.should_stop():
                self._force_close_active_drivers()
            time.sleep(0.25)
        with self._lock:
            return self._active_workers <= 0

    def _shutdown(self) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False

        if self._executor:
            # Đã chờ qua _active_workers; không wait=True để tránh treo nếu kẹt
            try:
                self._executor.shutdown(wait=False, cancel_futures=True)
            except TypeError:
                # Python cũ không có cancel_futures
                self._executor.shutdown(wait=False)
            self._executor = None

        # Chỉ xóa stop_event SAU khi worker đã dừng — tránh retry chạy tiếp
        self.state.reset_control_flags()
        self.logger.info("Tất cả worker đã kết thúc")
        if self.on_done:
            try:
                self.on_done()
            except Exception:
                pass

    def _worker_loop(self, worker_id: int) -> None:
        with self._lock:
            self._active_workers += 1

        try:
            # Stagger mở Chrome tránh spike CPU/RAM (có thể bị Stop xen giữa)
            stagger = settings.WORKER_STAGGER_SECONDS * (worker_id - 1)
            if stagger > 0:
                self._sleep_interruptible(stagger)
                if self.state.should_stop():
                    return

            self.logger.info(f"[Worker-{worker_id}] sẵn sàng")

            while not self.state.should_stop():
                if not self.state.wait_if_paused():
                    break

                try:
                    item = self._queue.get(timeout=0.5)
                except queue.Empty:
                    # Hết việc nếu không còn PENDING
                    if not any(t.status == TokenStatus.PENDING for t in self.state.tokens):
                        break
                    continue

                if item is None:
                    break

                if self.state.should_stop():
                    item.update_status(TokenStatus.STOPPED, "Đã dừng")
                    self._notify(item)
                    break

                if self._job_kind == "check_cookies":
                    self._process_cookie_check(worker_id, item)
                else:
                    self._process_item(worker_id, item)

            self.logger.info(f"[Worker-{worker_id}] thoát")
        finally:
            self._unregister_driver(worker_id)
            with self._lock:
                self._active_workers = max(0, self._active_workers - 1)

    def _register_driver(self, worker_id: int, driver) -> None:
        with self._lock:
            self._active_drivers[worker_id] = driver

    def _unregister_driver(self, worker_id: int, driver=None) -> None:
        with self._lock:
            current = self._active_drivers.get(worker_id)
            if driver is None or current is driver:
                self._active_drivers.pop(worker_id, None)

    def _force_close_active_drivers(self) -> None:
        """Đóng mọi Chrome đang chạy để Stop không bị kẹt ở Selenium."""
        with self._lock:
            items = list(self._active_drivers.items())
            self._active_drivers.clear()
        for worker_id, driver in items:
            try:
                self.chrome_service.safe_quit(driver)
                self.logger.info(
                    f"[Worker-{worker_id}] đã đóng Chrome do Stop"
                )
            except Exception:
                pass

    def close_all_browsers(self) -> int:
        """
        Đóng mọi Chrome đang active + đang giữ mở (detach).
        Trả về số cửa sổ đã cố đóng.
        """
        with self._lock:
            active_items = list(self._active_drivers.items())
            kept = list(self._kept_drivers)
            self._active_drivers.clear()
            self._kept_drivers.clear()

        closed = 0
        for worker_id, driver in active_items:
            try:
                self.chrome_service.safe_quit(driver)
                closed += 1
                self.logger.info(f"[Worker-{worker_id}] đã đóng Chrome")
            except Exception:
                pass
        for driver in kept:
            try:
                self.chrome_service.safe_quit(driver)
                closed += 1
            except Exception:
                pass

        if closed:
            self.logger.info(f"Đã đóng {closed} cửa sổ Chrome")
        else:
            self.logger.info("Không có cửa sổ Chrome nào đang mở để đóng")
        return closed

    def _keep_browser(self, driver) -> None:
        """Không gọi quit() — để Chrome tiếp tục mở (cần detach=True)."""
        if driver is None:
            return
        with self._lock:
            self._kept_drivers.append(driver)
        self.logger.info("Giữ cửa sổ Chrome đang mở (không đóng tab)")

    def _close_browser(self, worker_id: int, driver) -> None:
        self._unregister_driver(worker_id, driver)
        self.chrome_service.safe_quit(driver)

    def _checkpoint(self, worker_id: int, item: TokenItem, resume_msg: str = "") -> bool:
        """
        Kiểm tra Pause/Stop giữa các bước xử lý token.
        Trả về False nếu phải hủy (Stop).
        """
        if self.state.should_stop():
            item.update_status(TokenStatus.STOPPED, "Đã dừng")
            self._notify(item)
            return False

        if not self.state.pause_event.is_set():
            item.update_status(TokenStatus.PAUSED, "Đã tạm dừng")
            self._notify(item)
            self.logger.info(
                f"[Worker-{worker_id}] #{item.index} tạm dừng (Pause)"
            )
            if not self.state.wait_if_paused():
                item.update_status(TokenStatus.STOPPED, "Đã dừng khi pause")
                self._notify(item)
                return False
            item.update_status(
                TokenStatus.RUNNING,
                resume_msg or f"Worker-{worker_id} tiếp tục",
            )
            self._notify(item)
            self.logger.info(
                f"[Worker-{worker_id}] #{item.index} tiếp tục sau Resume"
            )

        return not self.state.should_stop()

    def _process_cookie_check(self, worker_id: int, item: TokenItem) -> None:
        """Chỉ gắn cookie và đánh giá còn sống — giữ Chrome mở để xem kết quả."""
        masked = mask_token(item.token)
        driver = None
        keep_open = False

        try:
            if not self._checkpoint(worker_id, item, "Chuẩn bị kiểm tra cookie"):
                return

            item.update_status(
                TokenStatus.RUNNING,
                f"Worker-{worker_id} đang kiểm tra cookie",
            )
            self._notify(item)
            self.logger.info(
                f"[Worker-{worker_id}] check cookie #{item.index} {masked}"
            )

            if not self._checkpoint(worker_id, item, "Đang mở Chrome"):
                return

            driver = self.chrome_service.create_driver(
                item.profile_id,
                window_slot=worker_id - 1,
                window_count=self._window_count,
            )
            self._register_driver(worker_id, driver)

            if self.state.should_stop():
                item.update_status(TokenStatus.STOPPED, "Đã dừng")
                self._notify(item)
                return

            if not self._checkpoint(worker_id, item, "Đang kiểm tra cookie"):
                return

            result = self.login_service.check_cookie(driver, item.token)

            if is_driver_alive(driver):
                self.chrome_service.apply_window_tile(
                    driver,
                    window_slot=worker_id - 1,
                    window_count=self._window_count,
                    retries=2,
                )

            if self.state.should_stop():
                item.update_status(TokenStatus.STOPPED, "Đã dừng")
                self._notify(item)
                return

            item.user_id = result.user_id
            item.user_name = result.user_name
            msg = result.message
            if result.status == TokenStatus.SUCCESS:
                msg = f"{msg} — Chrome đang giữ mở"
                self.logger.info(
                    f"[Worker-{worker_id}] #{item.index} cookie còn sống"
                    + (f" — {item.user_name}" if item.user_name else "")
                )
            else:
                self.logger.warning(
                    f"[Worker-{worker_id}] #{item.index} cookie lỗi: {result.message}"
                )

            item.update_status(result.status, msg)
            self._notify(item)

            # Luôn giữ Chrome sau check để người dùng xem / bấm Đóng Chrome
            keep_open = True
            self._unregister_driver(worker_id, driver)
            self._keep_browser(driver)
            driver = None

        except Exception as exc:
            if self.state.should_stop():
                item.update_status(TokenStatus.STOPPED, "Đã dừng")
                self._notify(item)
            else:
                item.update_status(
                    TokenStatus.FAILED,
                    f"Lỗi kiểm tra cookie: {exc}",
                )
                self._notify(item)
                self.logger.error(
                    f"[Worker-{worker_id}] lỗi check cookie: {exc}"
                )
        finally:
            if driver is not None and not keep_open:
                self._close_browser(worker_id, driver)
            elif driver is not None:
                self._unregister_driver(worker_id, driver)

    def _process_item(self, worker_id: int, item: TokenItem) -> None:
        masked = mask_token(item.token)
        driver = None
        keep_open = False

        try:
            if not self._checkpoint(worker_id, item, "Chuẩn bị xử lý"):
                return

            item.update_status(TokenStatus.RUNNING, f"Worker-{worker_id} đang xử lý")
            self._notify(item)
            self.logger.info(f"[Worker-{worker_id}] xử lý #{item.index} {masked}")

            last_result = None
            for attempt in range(1, settings.MAX_RETRY + 2):  # 1 lần chính + MAX_RETRY
                if not self._checkpoint(
                    worker_id, item, f"Thử lại lần {attempt}"
                ):
                    return

                item.retry_count = attempt - 1
                try:
                    if not self._checkpoint(worker_id, item, "Đang mở Chrome"):
                        return

                    driver = self.chrome_service.create_driver(
                        item.profile_id,
                        window_slot=worker_id - 1,
                        window_count=self._window_count,
                    )
                    self._register_driver(worker_id, driver)

                    # Có thể bị Stop ngay sau khi mở Chrome
                    if self.state.should_stop():
                        item.update_status(TokenStatus.STOPPED, "Đã dừng")
                        self._notify(item)
                        return

                    if not self._checkpoint(worker_id, item, "Đang đăng nhập"):
                        return

                    last_result = self.login_service.login(
                        driver, item.token, item.login_id, item.password
                    )

                    # Facebook / Chrome đôi khi tự phóng to — xếp lại ô
                    if is_driver_alive(driver):
                        self.chrome_service.apply_window_tile(
                            driver,
                            window_slot=worker_id - 1,
                            window_count=self._window_count,
                            retries=2,
                        )

                    if self.state.should_stop():
                        item.update_status(TokenStatus.STOPPED, "Đã dừng")
                        self._notify(item)
                        return

                    if last_result.status == TokenStatus.SUCCESS:
                        item.user_id = last_result.user_id
                        item.user_name = last_result.user_name
                        msg = last_result.message

                        if not self._checkpoint(
                            worker_id, item, "Đang cập nhật hồ sơ"
                        ):
                            return

                        # Sau login → đổi tên + ảnh đại diện (nếu đã cấu hình).
                        # Thất bại chỉ ghi cảnh báo, không chặn các bước sau.
                        msg = self._update_profile_after_login(
                            worker_id, item, driver, msg
                        )

                        if self.state.should_stop():
                            item.update_status(TokenStatus.STOPPED, "Đã dừng")
                            self._notify(item)
                            return

                        # Session chết sau đổi hồ sơ → không cố gửi (tránh spam lỗi)
                        if not is_driver_alive(driver):
                            msg = (
                                f"{msg} — Chrome session đã chết, "
                                "không gửi được tin"
                            )
                            self.logger.error(
                                f"[Worker-{worker_id}] #{item.index} {msg}"
                            )
                            item.update_status(TokenStatus.FAILED, msg)
                            self._notify(item)
                            if settings.KEEP_BROWSER_ON_FAILURE:
                                keep_open = True
                                self._unregister_driver(worker_id, driver)
                                self._keep_browser(driver)
                                driver = None
                            return

                        if not self._checkpoint(
                            worker_id, item, "Đang gửi tin nhắn"
                        ):
                            return

                        # Sau login TK cá nhân → tự gửi tin tới Page (nếu đã cấu hình)
                        dm_ok, msg = self._send_dm_after_login(
                            worker_id, item, driver, msg
                        )

                        if self.state.should_stop():
                            item.update_status(TokenStatus.STOPPED, "Đã dừng")
                            self._notify(item)
                            return

                        if settings.KEEP_BROWSER_ON_SUCCESS:
                            msg = f"{msg} — Chrome đang giữ mở"
                        final_status = (
                            TokenStatus.SUCCESS if dm_ok else TokenStatus.FAILED
                        )
                        item.update_status(final_status, msg)
                        self._notify(item)
                        if dm_ok:
                            self.logger.info(
                                f"[Worker-{worker_id}] #{item.index} thành công — "
                                f"{item.user_name}"
                            )
                        else:
                            self.logger.warning(
                                f"[Worker-{worker_id}] #{item.index} login thành công "
                                "nhưng gửi tin thất bại"
                            )
                        if settings.KEEP_BROWSER_ON_SUCCESS:
                            keep_open = True
                            self._unregister_driver(worker_id, driver)
                            self._keep_browser(driver)
                            driver = None  # không đóng ở finally
                        return

                    # Cookie hết hạn / không vào được: không retry
                    # (login() đã tự bấm Tiếp tục + nhập pass nếu có mật khẩu)
                    if last_result.status in (TokenStatus.EXPIRED, TokenStatus.INVALID):
                        item.user_id = last_result.user_id
                        item.user_name = last_result.user_name
                        item.update_status(last_result.status, last_result.message)
                        self._notify(item)
                        return

                    self.logger.warning(
                        f"[Worker-{worker_id}] #{item.index} thất bại "
                        f"(lần {attempt}): {last_result.message}"
                    )
                except Exception as exc:
                    if self.state.should_stop():
                        item.update_status(TokenStatus.STOPPED, "Đã dừng")
                        self._notify(item)
                        return
                    self.logger.error(
                        f"[Worker-{worker_id}] #{item.index} exception lần {attempt}: {exc}"
                    )
                    last_result = None
                finally:
                    # Đóng Chrome của lần thử thất bại (chuẩn bị retry)
                    if driver is not None and not keep_open:
                        # Giữ lại nếu còn khả năng KEEP_BROWSER_ON_FAILURE ở lần cuối
                        is_last_attempt = attempt >= settings.MAX_RETRY + 1
                        will_keep_fail = (
                            is_last_attempt
                            and settings.KEEP_BROWSER_ON_FAILURE
                            and last_result is not None
                            and last_result.status
                            not in (
                                TokenStatus.EXPIRED,
                                TokenStatus.INVALID,
                            )
                            and not self.state.should_stop()
                        )
                        if will_keep_fail:
                            keep_open = True
                            self._unregister_driver(worker_id, driver)
                            self._keep_browser(driver)
                            driver = None
                        else:
                            self._close_browser(worker_id, driver)
                            driver = None

                if attempt <= settings.MAX_RETRY:
                    if self.state.should_stop():
                        item.update_status(TokenStatus.STOPPED, "Đã dừng")
                        self._notify(item)
                        return
                    self._sleep_interruptible(settings.RETRY_DELAY_SECONDS)
                    if self.state.should_stop():
                        item.update_status(TokenStatus.STOPPED, "Đã dừng")
                        self._notify(item)
                        return

            # Hết retry
            if self.state.should_stop():
                item.update_status(TokenStatus.STOPPED, "Đã dừng")
                self._notify(item)
                return

            if last_result:
                item.user_id = last_result.user_id
                item.user_name = last_result.user_name
                item.update_status(last_result.status, last_result.message)
            else:
                item.update_status(TokenStatus.FAILED, "Lỗi không xác định sau retry")
            self._notify(item)

        except Exception as exc:
            if self.state.should_stop():
                item.update_status(TokenStatus.STOPPED, "Đã dừng")
                self._notify(item)
            else:
                item.update_status(TokenStatus.FAILED, f"Worker error: {exc}")
                self._notify(item)
                self.logger.error(f"[Worker-{worker_id}] lỗi nghiêm trọng: {exc}")
        finally:
            if driver is not None and not keep_open:
                self._close_browser(worker_id, driver)
            elif driver is not None:
                self._unregister_driver(worker_id, driver)

    def _update_profile_after_login(
        self, worker_id: int, item: TokenItem, driver, login_msg: str
    ) -> str:
        """Đổi tên + ảnh đại diện sau login. Lỗi chỉ ghi cảnh báo (không chặn)."""
        if not self.state.enable_update_profile:
            return login_msg

        names = [value for value in self.state.profile_names if value.strip()]
        avatars = [value for value in self.state.profile_avatar_paths if value.strip()]
        if not names and not avatars:
            return login_msg

        new_name = random.choice(names) if names else ""
        avatar_path = random.choice(avatars) if avatars else ""

        item.update_status(
            TokenStatus.RUNNING,
            "Đã login — đang đổi tên / ảnh đại diện",
        )
        self._notify(item)

        result = self.profile_service.update_profile(
            driver,
            item.user_id,
            new_name,
            avatar_path,
            item.password,
        )
        if result.ok:
            if result.new_name:
                item.user_name = result.new_name
            self.logger.info(
                f"[Worker-{worker_id}] #{item.index} {result.message}"
            )
            return f"{login_msg} → {result.message}"

        self.logger.warning(
            f"[Worker-{worker_id}] #{item.index} đổi tên/ảnh lỗi: {result.message}"
        )
        return f"{login_msg} → đổi tên/ảnh lỗi: {result.message}"

    def _send_dm_after_login(
        self, worker_id: int, item: TokenItem, driver, login_msg: str
    ) -> tuple[bool, str]:
        """Gửi tin tới Page sau khi đăng nhập TK cá nhân thành công."""
        if not self.state.enable_send_message:
            return True, login_msg

        dm_messages = self.state.dm_messages or [self.state.dm_message]
        dm_messages = [value for value in dm_messages if value.strip()]
        attachment_paths = self.state.attachment_paths
        group_index = item.index - 1
        if group_index >= len(self.state.page_id_groups):
            return False, f"{login_msg} → Không có nhóm Page ID cho tài khoản"

        page_ids = self.state.page_id_groups[group_index]
        if not page_ids:
            return True, login_msg

        item.update_status(
            TokenStatus.RUNNING,
            f"Đã login — chuẩn bị gửi tới {len(page_ids)} Page",
        )
        self._notify(item)

        sent = 0
        failures: list[str] = []
        relogin_count = 0
        # Chỉ cho đăng nhập lại 1 lần; thất bại → dừng hẳn quá trình gửi
        max_relogin = 1
        for position, page_id in enumerate(page_ids, start=1):
            if self.state.should_stop():
                failures.append("đã dừng bởi người dùng")
                break

            if not self._checkpoint(
                worker_id,
                item,
                f"Đang gửi Page {position}/{len(page_ids)}",
            ):
                failures.append("đã dừng bởi người dùng")
                break

            if not is_driver_alive(driver):
                failures.append("Chrome session đã chết — dừng gửi các Page còn lại")
                self.logger.error(
                    f"[Worker-{worker_id}] #{item.index} Chrome session chết "
                    f"trước Page {position}/{len(page_ids)} — dừng gửi"
                )
                break

            # Kiểm tra còn login không; nếu văng cookie → đăng nhập lại
            ok_session, note = self._ensure_logged_in_for_send(
                worker_id, item, driver, relogin_count, max_relogin
            )
            if note.startswith("relogin:"):
                relogin_count += 1
            if not ok_session:
                self.logger.error(
                    f"[Worker-{worker_id}] #{item.index} đăng nhập lại thất bại "
                    f"— dừng hẳn quá trình gửi ({note})"
                )
                return False, (
                    f"{login_msg} → Đã gửi {sent}/{len(page_ids)} Page; "
                    f"dừng hẳn vì đăng nhập lại thất bại: {note}"
                )

            dm_text = random.choice(dm_messages)
            attachment_path = (
                random.choice(attachment_paths) if attachment_paths else ""
            )
            item.update_status(
                TokenStatus.RUNNING,
                f"Đang gửi Page {position}/{len(page_ids)}: {page_id}",
            )
            self._notify(item)

            result = self.message_service.send_to_page(
                driver,
                page_id,
                dm_text,
                attachment_path,
            )
            if self.state.should_stop():
                failures.append("đã dừng bởi người dùng")
                break

            # Bị văng cookie khi đang gửi → đăng nhập lại rồi gửi lại Page này 1 lần
            if (not result.ok) and getattr(result, "needs_relogin", False):
                self.logger.warning(
                    f"[Worker-{worker_id}] #{item.index} bị văng cookie khi gửi "
                    f"Page {page_id} — đăng nhập lại"
                )
                if relogin_count >= max_relogin:
                    self.logger.error(
                        f"[Worker-{worker_id}] #{item.index} hết lượt đăng nhập lại "
                        "— dừng hẳn quá trình gửi"
                    )
                    return False, (
                        f"{login_msg} → Đã gửi {sent}/{len(page_ids)} Page; "
                        "dừng hẳn vì đăng nhập lại không được"
                    )
                ok_session, note = self._relogin_during_send(worker_id, item, driver)
                relogin_count += 1
                if not ok_session:
                    self.logger.error(
                        f"[Worker-{worker_id}] #{item.index} đăng nhập lại thất bại "
                        f"— dừng hẳn quá trình gửi ({note})"
                    )
                    return False, (
                        f"{login_msg} → Đã gửi {sent}/{len(page_ids)} Page; "
                        f"dừng hẳn vì đăng nhập lại thất bại: {note}"
                    )
                item.update_status(
                    TokenStatus.RUNNING,
                    f"Đã login lại — gửi lại Page {position}/{len(page_ids)}: {page_id}",
                )
                self._notify(item)
                result = self.message_service.send_to_page(
                    driver,
                    page_id,
                    dm_text,
                    attachment_path,
                )
                # Sau khi login lại vẫn bị văng → dừng hẳn, không gửi Page khác
                if (not result.ok) and getattr(result, "needs_relogin", False):
                    self.logger.error(
                        f"[Worker-{worker_id}] #{item.index} vẫn bị văng cookie "
                        "sau khi đăng nhập lại — dừng hẳn"
                    )
                    return False, (
                        f"{login_msg} → Đã gửi {sent}/{len(page_ids)} Page; "
                        "dừng hẳn vì vẫn bị văng cookie sau khi đăng nhập lại"
                    )

            if result.ok:
                sent += 1
                self.logger.info(
                    f"[Worker-{worker_id}] #{item.index} {result.message}"
                )
            else:
                failures.append(f"{page_id}: {result.message}")
                self.logger.warning(
                    f"[Worker-{worker_id}] #{item.index} gửi Page {page_id} "
                    f"thất bại: {result.message}"
                )
                # Chưa xác minh gửi đủ (nội dung + file) / lỗi đính kèm / session chết
                # → tạm dừng, KHÔNG sang Page khác
                if is_session_dead_error(result.message) or not is_driver_alive(
                    driver
                ):
                    failures.append(
                        "Chrome session đã chết — dừng gửi các Page còn lại"
                    )
                    self.logger.error(
                        f"[Worker-{worker_id}] #{item.index} dừng gửi vì "
                        "Chrome session đã chết"
                    )
                else:
                    self.logger.error(
                        f"[Worker-{worker_id}] #{item.index} tạm dừng gửi: "
                        f"chưa xác minh gửi thành công tới Page {page_id} "
                        "— không sang Page khác"
                    )
                break

            if position < len(page_ids) and not self.state.should_stop():
                delay = random.uniform(
                    self.state.message_delay_min,
                    self.state.message_delay_max,
                )
                item.update_status(
                    TokenStatus.RUNNING,
                    f"Chờ {delay:.1f}s trước Page tiếp theo "
                    f"({position}/{len(page_ids)})",
                )
                self._notify(item)
                self.logger.info(
                    f"[Worker-{worker_id}] #{item.index} nghỉ ngẫu nhiên "
                    f"{delay:.1f}s trước khi gửi Page tiếp theo"
                )
                self._sleep_interruptible(delay)

        summary = f"Đã gửi {sent}/{len(page_ids)} Page"
        if failures:
            return False, f"{login_msg} → {summary}; lỗi: {failures[0]}"
        return True, f"{login_msg} → {summary}"

    def _ensure_logged_in_for_send(
        self,
        worker_id: int,
        item: TokenItem,
        driver,
        relogin_count: int,
        max_relogin: int,
    ) -> tuple[bool, str]:
        """Trước mỗi lần gửi: nếu đã logout thì đăng nhập lại."""
        if not is_driver_alive(driver):
            return False, "Chrome session đã chết"
        try:
            logged_out = self.login_service.is_logged_out(driver)
        except Exception:
            logged_out = False
        if not logged_out:
            return True, ""
        if relogin_count >= max_relogin:
            return False, f"Hết số lần đăng nhập lại ({max_relogin})"
        ok, note = self._relogin_during_send(worker_id, item, driver)
        if ok:
            return True, f"relogin:{note}"
        return False, note

    def _relogin_during_send(
        self, worker_id: int, item: TokenItem, driver
    ) -> tuple[bool, str]:
        """Đăng nhập lại khi bị văng cookie giữa lúc gửi tin."""
        item.update_status(
            TokenStatus.RUNNING,
            "Bị văng cookie khi gửi — đang đăng nhập lại…",
        )
        self._notify(item)
        self.logger.warning(
            f"[Worker-{worker_id}] #{item.index} đăng nhập lại do mất cookie khi gửi"
        )
        try:
            result = self.login_service.login(
                driver, item.token, item.login_id, item.password
            )
        except Exception as exc:
            self.logger.error(
                f"[Worker-{worker_id}] #{item.index} lỗi đăng nhập lại: {exc}"
            )
            return False, f"Exception đăng nhập lại: {exc}"

        if result.status == TokenStatus.SUCCESS:
            if result.user_id:
                item.user_id = result.user_id
            if result.user_name:
                item.user_name = result.user_name
            self.logger.info(
                f"[Worker-{worker_id}] #{item.index} đăng nhập lại thành công — "
                "tiếp tục gửi tin"
            )
            return True, result.message
        self.logger.error(
            f"[Worker-{worker_id}] #{item.index} đăng nhập lại thất bại — "
            f"dừng hẳn quá trình: {result.message}"
        )
        return False, result.message

    def _sleep_interruptible(self, seconds: float) -> None:
        """Ngủ theo từng đoạn ngắn để vẫn phản hồi Pause/Stop."""
        end_at = time.time() + max(0.0, seconds)
        while time.time() < end_at:
            if self.state.should_stop():
                return
            if not self.state.wait_if_paused(timeout=0.25):
                return
            remaining = end_at - time.time()
            if remaining <= 0:
                return
            time.sleep(min(0.25, remaining))

    def _notify(self, item: TokenItem) -> None:
        if self.on_status:
            try:
                self.on_status(item)
            except Exception:
                pass
