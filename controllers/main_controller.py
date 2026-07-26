"""
MainController — cầu nối giữa View (UI) và Services (nghiệp vụ).
Kiến trúc gần MVC: View không gọi trực tiếp Selenium / Worker.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Callable

from config import settings
from models.app_state import AppState
from models.token_item import TokenItem
from services.chrome_service import ChromeService
from services.logger_service import LoggerService
from services.worker_manager import WorkerManager
from utils.constants import AppMode, TokenStatus
from utils.helpers import parse_token_lines, split_credential

if TYPE_CHECKING:
    pass

UiLogCallback = Callable[[str], None]
UiStatusCallback = Callable[[TokenItem], None]
UiDoneCallback = Callable[[], None]


class MainController:
    """Điều khiển luồng nghiệp vụ chính của ứng dụng."""

    def __init__(self) -> None:
        self.state = AppState(thread_count=settings.DEFAULT_THREAD_COUNT)
        self.logger = LoggerService()
        self._token_store_lock = Lock()
        self.worker = WorkerManager(
            state=self.state,
            logger=self.logger,
            on_status=self._on_token_status,
            on_done=self._on_all_done,
        )

        self._ui_log: UiLogCallback | None = None
        self._ui_status: UiStatusCallback | None = None
        self._ui_done: UiDoneCallback | None = None

        # Đẩy log service → UI
        self.logger.add_callback(self._forward_log)

    # ----- Đăng ký callback UI -----

    def bind_ui(
        self,
        on_log: UiLogCallback,
        on_status: UiStatusCallback,
        on_done: UiDoneCallback,
    ) -> None:
        self._ui_log = on_log
        self._ui_status = on_status
        self._ui_done = on_done

    def _forward_log(self, line: str) -> None:
        if self._ui_log:
            self._ui_log(line)

    def _on_token_status(self, item: TokenItem) -> None:
        if item.status == TokenStatus.RUNNING and not item.started_at:
            item.started_at = datetime.now().isoformat(timespec="seconds")
        elif item.started_at and item.status in {
            TokenStatus.SUCCESS,
            TokenStatus.FAILED,
            TokenStatus.EXPIRED,
            TokenStatus.INVALID,
            TokenStatus.STOPPED,
        }:
            self._record_token_run(item)
        if self._ui_status:
            self._ui_status(item)

    def _on_all_done(self) -> None:
        self.logger.info("Hoàn tất phiên làm việc")
        if self._ui_done:
            self._ui_done()

    # ----- API cho View -----

    def load_tokens_from_text(self, text: str) -> list[TokenItem]:
        raw_tokens = parse_token_lines(text)
        metadata = {
            record.get("raw_line", ""): record
            for record in self._read_token_store()
            if record.get("raw_line")
        }
        items: list[TokenItem] = []
        for i, raw in enumerate(raw_tokens):
            credential, login_id, password = split_credential(raw)
            meta = metadata.get(raw, {})
            last_status = self._parse_stored_status(meta.get("last_status"))
            items.append(
                TokenItem(
                    index=i + 1,
                    # credential = cookie/token; rỗng nếu chỉ có uid|password
                    token=credential
                    if credential
                    else ("" if (login_id and password) else raw),
                    login_id=login_id,
                    password=password,
                    raw_line=raw,
                    last_run_at=str(meta.get("last_run_at", "") or ""),
                    # Trạng thái luôn về chờ xử lý; Chi tiết lấy từ lần chạy trước.
                    status=TokenStatus.PENDING,
                    message=str(meta.get("last_message", "") or ""),
                    last_status=last_status,
                    user_id=str(meta.get("user_id", "") or ""),
                    user_name=str(meta.get("user_name", "") or ""),
                )
            )
        self.state.tokens = items
        with_pass = sum(1 for it in items if it.has_password_login)
        self.logger.info(f"Đã nạp {len(items)} token ({with_pass} mục có mật khẩu dự phòng)")
        return items

    def import_tokens_from_file(self, file_path: str) -> list[TokenItem]:
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Không tìm thấy file: {file_path}")
        text = path.read_text(encoding="utf-8", errors="ignore")
        self.logger.info(f"Import token từ: {path.name}")
        return self.load_tokens_from_text(text)

    def start(
        self,
        token_text: str,
        thread_count: int,
        page_id: str = "",
        dm_message: str = "",
        attachment_path: str = "",
        token_limit: int = 0,
        profile_names: str = "",
        profile_avatars: str = "",
        enable_update_profile: bool | None = None,
        enable_send_message: bool | None = None,
        message_delay_min: float | str | None = None,
        message_delay_max: float | str | None = None,
    ) -> list[TokenItem]:
        if self.worker.is_running:
            self.logger.warning("Ứng dụng đang chạy — hãy Stop trước khi Start lại")
            return self.state.tokens

        items = self.load_tokens_from_text(token_text)
        if not items:
            self.logger.error("Danh sách token trống")
            raise ValueError("Vui lòng nhập ít nhất 1 token")

        try:
            limit = int(token_limit)
        except (TypeError, ValueError) as exc:
            raise ValueError("Số token cần lấy phải là số nguyên") from exc
        if limit < 0:
            raise ValueError("Số token cần lấy không được âm")
        if limit > 0:
            items = items[:limit]
        if not items:
            raise ValueError("Không có token nào được chọn để chạy")
        self.state.tokens = items

        try:
            threads = int(thread_count)
        except (TypeError, ValueError) as exc:
            raise ValueError("Số luồng phải là số nguyên") from exc

        if threads < 1 or threads > settings.MAX_THREAD_COUNT:
            raise ValueError(f"Số luồng phải trong khoảng 1–{settings.MAX_THREAD_COUNT}")

        do_profile = (
            settings.UPDATE_PROFILE_AFTER_LOGIN
            if enable_update_profile is None
            else bool(enable_update_profile)
        )
        do_message = (
            settings.SEND_MESSAGE_AFTER_LOGIN
            if enable_send_message is None
            else bool(enable_send_message)
        )

        page_id = (page_id or "").strip()
        dm_message = (dm_message or "").strip()
        attachment_path = (attachment_path or "").strip()
        page_id_groups = self._parse_page_id_groups(page_id, account_count=len(items))
        dm_messages = self._parse_message_templates(dm_message)
        attachment_paths = self._parse_attachment_paths(attachment_path)
        if do_message:
            if not page_id_groups or not any(page_id_groups):
                raise ValueError(
                    "Vui lòng nhập danh sách Page ID để gửi tin sau khi đăng nhập"
                )
            if len(page_id_groups) != len(items):
                raise ValueError(
                    f"Có {len(items)} tài khoản nhưng {len(page_id_groups)} cột/nhóm "
                    "Page ID.\n"
                    "• Theo cột: mỗi cột = 1 TK (dán Excel)\n"
                    "• Theo dòng: mỗi dòng = 1 TK (ID cách nhau bởi dấu phẩy/cách)\n"
                    "• 1 TK: liệt kê ID mỗi dòng một ID là đủ"
                )
            if not dm_messages:
                raise ValueError("Vui lòng nhập ít nhất một mẫu nội dung tin nhắn")
            for value in attachment_paths:
                attachment = Path(value)
                if not attachment.exists():
                    raise ValueError(f"Không tìm thấy file đính kèm: {value}")
                if not attachment.is_file():
                    raise ValueError("Đường dẫn đính kèm phải là một file")
            attachment_paths = [
                str(Path(value).resolve()) for value in attachment_paths
            ]

        delay_min, delay_max = self._parse_message_delay_range(
            message_delay_min, message_delay_max
        )

        profile_name_list = self._parse_profile_names(profile_names)
        profile_avatar_list = self._parse_attachment_paths(profile_avatars)
        if do_profile and profile_avatar_list:
            for value in profile_avatar_list:
                avatar = Path(value)
                if not avatar.exists():
                    raise ValueError(f"Không tìm thấy ảnh đại diện: {value}")
                if not avatar.is_file():
                    raise ValueError("Đường dẫn ảnh đại diện phải là một file")
            profile_avatar_list = [
                str(Path(value).resolve()) for value in profile_avatar_list
            ]

        self.state.page_id = page_id
        self.state.page_id_groups = page_id_groups
        self.state.dm_message = dm_messages[0] if dm_messages else ""
        self.state.dm_messages = dm_messages
        self.state.attachment_path = (
            attachment_paths[0] if attachment_paths else ""
        )
        self.state.attachment_paths = attachment_paths
        self.state.profile_names = profile_name_list if do_profile else []
        self.state.profile_avatar_paths = profile_avatar_list if do_profile else []
        self.state.enable_update_profile = do_profile
        self.state.enable_send_message = do_message
        self.state.message_delay_min = delay_min
        self.state.message_delay_max = delay_max

        steps = ["login"]
        if do_profile and (profile_name_list or profile_avatar_list):
            steps.append("đổi tên/ảnh")
            self.logger.info(
                f"Sẽ đổi hồ sơ sau login: {len(profile_name_list)} tên, "
                f"{len(profile_avatar_list)} ảnh đại diện (chọn ngẫu nhiên)"
            )
        elif do_profile:
            self.logger.info(
                "Bật đổi hồ sơ nhưng chưa có tên/ảnh — sẽ bỏ qua bước này"
            )
        if do_message and page_id_groups:
            steps.append("nhắn Page")
            attachment_note = (
                f"; {len(attachment_paths)} mẫu file"
                if attachment_paths
                else ""
            )
            total_pages = sum(len(group) for group in page_id_groups)
            self.logger.info(
                f"Đã chia {total_pages} Page ID thành {len(page_id_groups)} "
                f"cột tài khoản; {len(dm_messages)} mẫu nội dung"
                f"{attachment_note}; delay {delay_min:g}–{delay_max:g}s"
            )
        self.logger.info("Luồng xử lý: " + " → ".join(steps))

        # Tự lưu danh sách đầy đủ khi cấu hình chạy đã hợp lệ.
        self.save_token_store(token_text)
        self.worker.start(items, threads)
        return items

    def check_all_cookies(
        self,
        token_text: str,
        thread_count: int,
        token_limit: int = 0,
    ) -> list[TokenItem]:
        """
        Kiểm tra toàn bộ cookie trong danh sách còn sống hay không.
        Chỉ gắn cookie lên Chrome — không đổi hồ sơ / gửi tin / nhập mật khẩu.
        """
        if self.worker.is_running:
            self.logger.warning("Ứng dụng đang chạy — hãy Stop trước khi Check cookie")
            return self.state.tokens

        items = self.load_tokens_from_text(token_text)
        if not items:
            self.logger.error("Danh sách token trống")
            raise ValueError("Vui lòng nhập ít nhất 1 token")

        try:
            limit = int(token_limit)
        except (TypeError, ValueError) as exc:
            raise ValueError("Số token cần lấy phải là số nguyên") from exc
        if limit < 0:
            raise ValueError("Số token cần lấy không được âm")
        if limit > 0:
            items = items[:limit]
        if not items:
            raise ValueError("Không có token nào được chọn để kiểm tra")
        self.state.tokens = items

        try:
            threads = int(thread_count)
        except (TypeError, ValueError) as exc:
            raise ValueError("Số luồng phải là số nguyên") from exc
        if threads < 1 or threads > settings.MAX_THREAD_COUNT:
            raise ValueError(f"Số luồng phải trong khoảng 1–{settings.MAX_THREAD_COUNT}")

        self.state.enable_update_profile = False
        self.state.enable_send_message = False
        self.logger.info(
            f"Bắt đầu kiểm tra cookie — {len(items)} tài khoản, {threads} luồng"
        )
        self.worker.check_cookies(items, threads)
        return items

    def close_all_chrome(self) -> int:
        """Đóng mọi cửa sổ Chrome đang mở / đang giữ. Trả về số cửa sổ đã đóng."""
        return self.worker.close_all_browsers()

    @staticmethod
    def _split_page_id_row(line: str) -> list[str]:
        """Tách một dòng thành các ô; ưu tiên tab/CSV để giữ ô trống."""
        if "\t" in line:
            cells = line.split("\t")
        elif "," in line or ";" in line:
            cells = re.split(r"[,;]", line)
        else:
            cells = line.split()
        return [cell.strip() for cell in cells]

    @staticmethod
    def _parse_page_id_matrix(text: str) -> list[list[str]]:
        """Đọc text thành ma trận hàng × cột (đã bỏ dòng trống / comment)."""
        rows: list[list[str]] = []
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            cells = MainController._split_page_id_row(line)
            while cells and not cells[-1]:
                cells.pop()
            if not any(cells):
                continue
            rows.append(cells)
        return rows

    @staticmethod
    def _columns_from_matrix(rows: list[list[str]]) -> list[list[str]]:
        """Chuyển vị ma trận → mỗi cột là một nhóm ID (bỏ cột trống cuối)."""
        if not rows:
            return []
        max_cols = max(len(row) for row in rows)
        groups: list[list[str]] = []
        for col in range(max_cols):
            page_ids: list[str] = []
            for row in rows:
                if col < len(row) and row[col]:
                    page_ids.append(row[col])
            groups.append(list(dict.fromkeys(page_ids)))
        while groups and not groups[-1]:
            groups.pop()
        return groups

    @staticmethod
    def _rows_from_matrix(rows: list[list[str]]) -> list[list[str]]:
        """Mỗi hàng là một nhóm ID (format cũ)."""
        groups: list[list[str]] = []
        for row in rows:
            page_ids = [value for value in row if value]
            unique_ids = list(dict.fromkeys(page_ids))
            if unique_ids:
                groups.append(unique_ids)
        return groups

    @staticmethod
    def _parse_page_id_groups(
        text: str, account_count: int | None = None
    ) -> list[list[str]]:
        """
        Gán Page ID cho từng tài khoản.

        Ưu tiên theo cột (Excel). Nếu không khớp số TK thì fallback theo dòng.
        Trường hợp 1 tài khoản: gom mọi ID thành một nhóm (không bị tách cột nhầm).

        Ví dụ 2 TK theo cột:
            1001  2001
            1002  2002
        → TK1 [1001,1002], TK2 [2001,2002]

        Ví dụ 1 TK (mọi cách viết đều được):
            1001
            1002
            hoặc: 1001 1002 1003
        """
        rows = MainController._parse_page_id_matrix(text)
        if not rows:
            return []

        # 1 tài khoản: luôn gom tất cả ID, tránh báo "2 cột" khi ID nằm cùng dòng
        if account_count == 1:
            all_ids = [value for row in rows for value in row if value]
            unique = list(dict.fromkeys(all_ids))
            return [unique] if unique else []

        by_columns = MainController._columns_from_matrix(rows)
        if account_count is None:
            return by_columns

        if len(by_columns) == account_count:
            return by_columns

        # Fallback: format cũ — mỗi dòng = 1 tài khoản
        by_rows = MainController._rows_from_matrix(rows)
        if len(by_rows) == account_count:
            return by_rows

        # Một cột nhiều hàng nhưng số TK khác 1 → trả về theo cột để báo lỗi rõ
        return by_columns

    @staticmethod
    def _parse_message_templates(text: str) -> list[str]:
        """Tách các mẫu bằng một dòng chỉ chứa `---`; giữ nội dung nhiều dòng."""
        templates = [
            part.strip()
            for part in re.split(r"(?m)^\s*---\s*$", text or "")
            if part.strip()
        ]
        return list(dict.fromkeys(templates))

    @staticmethod
    def _parse_attachment_paths(text: str) -> list[str]:
        """Mỗi dòng là một file đính kèm dùng để chọn ngẫu nhiên."""
        paths = [
            line.strip().strip('"')
            for line in (text or "").splitlines()
            if line.strip()
        ]
        return list(dict.fromkeys(paths))

    @staticmethod
    def _parse_message_delay_range(
        delay_min: float | str | None,
        delay_max: float | str | None,
    ) -> tuple[float, float]:
        """Parse và kiểm tra khoảng delay ngẫu nhiên giữa các Page."""
        default_min = float(settings.MESSAGE_DELAY_MIN_SECONDS)
        default_max = float(settings.MESSAGE_DELAY_MAX_SECONDS)

        raw_min = default_min if delay_min is None or delay_min == "" else delay_min
        raw_max = default_max if delay_max is None or delay_max == "" else delay_max
        try:
            min_s = float(raw_min)
            max_s = float(raw_max)
        except (TypeError, ValueError) as exc:
            raise ValueError("Delay Min/Max phải là số (giây)") from exc

        if min_s < 0 or max_s < 0:
            raise ValueError("Delay không được âm")
        if max_s < min_s:
            raise ValueError("Delay Max phải lớn hơn hoặc bằng Delay Min")
        if max_s > 600:
            raise ValueError("Delay Max không được vượt quá 600 giây")
        return min_s, max_s

    @staticmethod
    def _parse_profile_names(text: str) -> list[str]:
        """Mỗi dòng là một tên hiển thị dùng để chọn ngẫu nhiên."""
        names = [
            line.strip()
            for line in (text or "").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        return list(dict.fromkeys(names))

    def load_ui_prefs(self) -> dict:
        """Tải prefs UI (công tắc Bật/Tắt, số luồng…). Thiếu file → mặc định settings."""
        defaults = {
            "enable_update_profile": bool(settings.UPDATE_PROFILE_AFTER_LOGIN),
            "enable_send_message": bool(settings.SEND_MESSAGE_AFTER_LOGIN),
            "thread_count": int(settings.DEFAULT_THREAD_COUNT),
        }
        path = Path(settings.UI_PREFS_FILE)
        if not path.exists():
            return defaults
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return defaults
            try:
                threads = int(data.get("thread_count", defaults["thread_count"]))
            except (TypeError, ValueError):
                threads = defaults["thread_count"]
            threads = max(1, min(threads, settings.MAX_THREAD_COUNT))
            return {
                "enable_update_profile": bool(
                    data.get(
                        "enable_update_profile",
                        defaults["enable_update_profile"],
                    )
                ),
                "enable_send_message": bool(
                    data.get(
                        "enable_send_message",
                        defaults["enable_send_message"],
                    )
                ),
                "thread_count": threads,
            }
        except (OSError, ValueError, TypeError) as exc:
            self.logger.warning(f"Không tải được ui_prefs: {exc}")
            return defaults

    def save_ui_prefs(
        self,
        *,
        enable_update_profile: bool,
        enable_send_message: bool,
        thread_count: int | None = None,
    ) -> None:
        """Lưu prefs UI để lần mở sau giữ nguyên."""
        if thread_count is None:
            thread_count = settings.DEFAULT_THREAD_COUNT
        try:
            threads = int(thread_count)
        except (TypeError, ValueError):
            threads = settings.DEFAULT_THREAD_COUNT
        threads = max(1, min(threads, settings.MAX_THREAD_COUNT))
        payload = {
            "enable_update_profile": bool(enable_update_profile),
            "enable_send_message": bool(enable_send_message),
            "thread_count": threads,
        }
        path = Path(settings.UI_PREFS_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def save_profile_templates(
        self, names_text: str, avatars_text: str
    ) -> None:
        names = self._parse_profile_names(names_text)
        avatars = self._parse_attachment_paths(avatars_text)
        if not names and not avatars:
            raise ValueError("Cần ít nhất một tên hoặc một ảnh để lưu")

        payload = {"names": names, "avatars": avatars}
        path = Path(settings.PROFILE_TEMPLATES_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.logger.info(
            f"Đã lưu {len(names)} tên và {len(avatars)} ảnh đại diện"
        )

    def load_profile_templates(self) -> tuple[str, str]:
        path = Path(settings.PROFILE_TEMPLATES_FILE)
        if not path.exists():
            return "", ""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            names = [
                str(value).strip()
                for value in data.get("names", [])
                if str(value).strip()
            ]
            avatars = [
                str(value).strip()
                for value in data.get("avatars", [])
                if str(value).strip()
            ]
            return "\n".join(names), "\n".join(avatars)
        except (OSError, ValueError, TypeError) as exc:
            self.logger.warning(f"Không tải được mẫu hồ sơ: {exc}")
            return "", ""

    def save_message_templates(
        self,
        message_text: str,
        attachment_text: str,
        delay_min: float | str | None = None,
        delay_max: float | str | None = None,
    ) -> None:
        messages = self._parse_message_templates(message_text)
        attachments = self._parse_attachment_paths(attachment_text)
        if not messages:
            raise ValueError("Cần ít nhất một mẫu nội dung để lưu")

        min_s, max_s = self._parse_message_delay_range(delay_min, delay_max)
        payload = {
            "messages": messages,
            "attachments": attachments,
            "delay_min": min_s,
            "delay_max": max_s,
        }
        path = Path(settings.MESSAGE_TEMPLATES_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.logger.info(
            f"Đã lưu {len(messages)} mẫu nội dung, "
            f"{len(attachments)} mẫu file, delay {min_s:g}–{max_s:g}s"
        )

    def load_message_templates(self) -> tuple[str, str, float, float]:
        default_min = float(settings.MESSAGE_DELAY_MIN_SECONDS)
        default_max = float(settings.MESSAGE_DELAY_MAX_SECONDS)
        path = Path(settings.MESSAGE_TEMPLATES_FILE)
        if not path.exists():
            return "", "", default_min, default_max
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            messages = [
                str(value).strip()
                for value in data.get("messages", [])
                if str(value).strip()
            ]
            attachments = [
                str(value).strip()
                for value in data.get("attachments", [])
                if str(value).strip()
            ]
            try:
                delay_min, delay_max = self._parse_message_delay_range(
                    data.get("delay_min", default_min),
                    data.get("delay_max", default_max),
                )
            except ValueError:
                delay_min, delay_max = default_min, default_max
            return (
                "\n---\n".join(messages),
                "\n".join(attachments),
                delay_min,
                delay_max,
            )
        except (OSError, ValueError, TypeError) as exc:
            self.logger.warning(f"Không tải được thư viện mẫu: {exc}")
            return "", "", default_min, default_max

    def save_token_store(self, token_text: str) -> int:
        """Lưu danh sách tài khoản, giữ lại lịch sử chạy của token đã có."""
        raw_tokens = parse_token_lines(token_text)
        if not raw_tokens:
            raise ValueError("Danh sách đăng nhập trống, không có gì để lưu")

        with self._token_store_lock:
            existing = {
                record.get("raw_line", ""): record
                for record in self._read_token_store_unlocked()
                if record.get("raw_line")
            }
            records = []
            for raw in raw_tokens:
                old = existing.get(raw, {})
                records.append(
                    {
                        "raw_line": raw,
                        "last_run_at": str(old.get("last_run_at", "") or ""),
                        "run_count": int(old.get("run_count", 0) or 0),
                        "last_status": str(old.get("last_status", "") or ""),
                        "last_message": str(old.get("last_message", "") or ""),
                        "user_id": str(old.get("user_id", "") or ""),
                        "user_name": str(old.get("user_name", "") or ""),
                    }
                )
            self._write_token_store_unlocked(records)

        self.logger.info(f"Đã lưu {len(records)} tài khoản vào kho")
        return len(records)

    def load_saved_token_text(self) -> str:
        records = self._read_token_store()
        return "\n".join(
            str(record.get("raw_line", ""))
            for record in records
            if record.get("raw_line")
        )

    def _record_token_run(self, item: TokenItem) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._token_store_lock:
            records = self._read_token_store_unlocked()
            found = False
            for record in records:
                if record.get("raw_line") == item.raw_line:
                    record["last_run_at"] = now
                    record["run_count"] = int(record.get("run_count", 0) or 0) + 1
                    self._apply_result_to_store_record(record, item)
                    found = True
                    break
            if not found:
                record = {
                    "raw_line": item.raw_line,
                    "last_run_at": now,
                    "run_count": 1,
                }
                self._apply_result_to_store_record(record, item)
                records.append(record)
            self._write_token_store_unlocked(records)

        item.last_run_at = now
        item.last_status = item.status
        item.started_at = ""
        self.logger.info(
            f"Đã lưu kết quả tài khoản #{item.index}: "
            f"{item.status.value} — {item.display_last_run}"
        )

    @staticmethod
    def _apply_result_to_store_record(record: dict, item: TokenItem) -> None:
        record["last_status"] = item.status.value
        record["last_message"] = item.message or ""
        record["user_id"] = item.user_id or ""
        record["user_name"] = item.user_name or ""

    @staticmethod
    def _parse_stored_status(value: object) -> TokenStatus | None:
        text = str(value or "").strip()
        if not text:
            return None
        for status in TokenStatus:
            if status.value == text or status.name == text:
                # Không khôi phục trạng thái giữa chừng của phiên cũ
                if status in {
                    TokenStatus.RUNNING,
                    TokenStatus.PAUSED,
                    TokenStatus.PENDING,
                }:
                    return None
                return status
        return None

    def _persist_token_result(self, item: TokenItem) -> None:
        """Cập nhật last_status/message trong kho (không tăng run_count)."""
        with self._token_store_lock:
            records = self._read_token_store_unlocked()
            for record in records:
                if record.get("raw_line") == item.raw_line:
                    self._apply_result_to_store_record(record, item)
                    if item.last_run_at:
                        record["last_run_at"] = item.last_run_at
                    self._write_token_store_unlocked(records)
                    return
            record = {
                "raw_line": item.raw_line,
                "last_run_at": item.last_run_at or "",
                "run_count": 0,
            }
            self._apply_result_to_store_record(record, item)
            records.append(record)
            self._write_token_store_unlocked(records)

    def _read_token_store(self) -> list[dict]:
        with self._token_store_lock:
            return self._read_token_store_unlocked()

    @staticmethod
    def _read_token_store_unlocked() -> list[dict]:
        path = Path(settings.TOKEN_STORE_FILE)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            records = data.get("accounts", [])
            return records if isinstance(records, list) else []
        except (OSError, ValueError, TypeError):
            return []

    @staticmethod
    def _write_token_store_unlocked(records: list[dict]) -> None:
        path = Path(settings.TOKEN_STORE_FILE)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "accounts": records,
        }
        temp_path = path.with_suffix(path.suffix + ".tmp")
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp_path.replace(path)

    def pause_or_resume(self) -> AppMode:
        """Toggle Pause / Resume. Trả về mode sau khi đổi."""
        if self.state.mode == AppMode.RUNNING:
            self.worker.pause()
        elif self.state.mode == AppMode.PAUSED:
            self.worker.resume()
        else:
            self.logger.warning("Chỉ Pause/Resume khi đang Running")
        return self.state.mode

    def stop(self) -> None:
        if not self.worker.is_running and self.state.mode == AppMode.IDLE:
            self.logger.warning("Không có phiên nào đang chạy")
            return
        self.worker.stop()

    @property
    def mode(self) -> AppMode:
        return self.state.mode

    def get_summary(self) -> dict[str, int]:
        """Thống kê nhanh theo trạng thái."""
        counts: dict[str, int] = {}
        for item in self.state.tokens:
            key = item.status.value
            counts[key] = counts.get(key, 0) + 1
        return counts

    def clear_account_cookies(self, index: int) -> tuple[bool, str]:
        """
        Xóa Chrome profile (cookie/session) của 1 tài khoản khi lỗi.
        Không xóa credential trong danh sách — chỉ dọn profile cục bộ.
        """
        if self.worker.is_running:
            return False, "Đang chạy — Stop trước khi xóa cookie"

        item = next((t for t in self.state.tokens if t.index == index), None)
        if item is None:
            return False, f"Không tìm thấy tài khoản #{index}"
        return self._clear_one_account_cookies(item)

    def clear_error_cookies(self) -> tuple[int, int, str]:
        """
        Xóa cookie của mọi tài khoản lỗi và gỡ chúng khỏi danh sách + kho lưu.
        Trả về (số thành công, số thất bại, thông báo).
        """
        if self.worker.is_running:
            return 0, 0, "Đang chạy — Stop trước khi xóa cookie"

        targets = [item for item in self.state.tokens if item.can_clear_cookie]
        if not targets:
            return 0, 0, "Không có tài khoản lỗi nào cần xóa"

        chrome = ChromeService(self.logger)
        removed: list[TokenItem] = []
        fail_count = 0
        last_error = ""
        for item in targets:
            ok, message = chrome.delete_profile(item.profile_id)
            if ok:
                removed.append(item)
                self.logger.info(f"#{item.index} {message} — gỡ khỏi danh sách")
            else:
                fail_count += 1
                last_error = message
                self.logger.warning(f"#{item.index} {message}")

        if removed:
            removed_lines = {item.raw_line for item in removed}
            self.state.tokens = [
                t for t in self.state.tokens if t.raw_line not in removed_lines
            ]
            for i, token in enumerate(self.state.tokens, start=1):
                token.index = i
            self._remove_token_store_lines(removed_lines)

        ok_count = len(removed)
        if fail_count == 0:
            return (
                ok_count,
                0,
                f"Đã xóa cookie và gỡ {ok_count} tài khoản lỗi khỏi danh sách",
            )
        if ok_count == 0:
            return 0, fail_count, last_error or "Không xóa được cookie lỗi"
        return (
            ok_count,
            fail_count,
            f"Đã gỡ {ok_count} tài khoản, {fail_count} lỗi"
            + (f" ({last_error})" if last_error else ""),
        )

    def _remove_token_store_lines(self, raw_lines: set[str]) -> None:
        """Xóa các dòng credential khỏi kho tài khoản đã lưu."""
        if not raw_lines:
            return
        with self._token_store_lock:
            records = self._read_token_store_unlocked()
            filtered = [
                record
                for record in records
                if record.get("raw_line") not in raw_lines
            ]
            self._write_token_store_unlocked(filtered)
            self.logger.info(
                f"Đã gỡ {len(records) - len(filtered)} tài khoản khỏi kho lưu"
            )

    def _clear_one_account_cookies(self, item: TokenItem) -> tuple[bool, str]:
        error_ref = item.effective_error_status or item.status
        ok, message = ChromeService(self.logger).delete_profile(item.profile_id)
        if ok:
            note = "Đã xóa cookie — sẵn sàng chạy lại"
            base = (
                item.message.split(" — ")[0]
                if item.message
                else error_ref.value
            )
            # Giữ trạng thái chờ xử lý nếu đang ở PENDING; vẫn nhớ lỗi lần trước.
            item.update_status(item.status, f"{base} — {note}")
            if item.status == TokenStatus.PENDING:
                item.last_status = error_ref if error_ref != TokenStatus.PENDING else item.last_status
            else:
                item.last_status = item.status
            self._persist_token_result(item)
            if self._ui_status:
                self._ui_status(item)
            self.logger.info(f"#{item.index} {message}")
            return True, note
        self.logger.warning(f"#{item.index} {message}")
        return False, message
