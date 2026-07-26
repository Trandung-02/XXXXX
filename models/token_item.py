"""
Model biểu diễn một token Facebook trong danh sách xử lý.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from utils.constants import TokenStatus
from utils.helpers import (
    is_access_token,
    is_cookie_string,
    mask_token,
    parse_cookies_from_credential,
    sanitize_profile_id,
    truncate,
)


@dataclass
class TokenItem:
    """Một mục token cần đăng nhập."""

    index: int
    token: str
    status: TokenStatus = TokenStatus.PENDING
    message: str = ""
    user_id: str = ""
    user_name: str = ""
    retry_count: int = 0
    # Đăng nhập dự phòng bằng mật khẩu khi token/cookie lỗi
    login_id: str = ""
    password: str = ""
    # Dòng gốc người dùng nhập (để hiển thị / khôi phục khi import)
    raw_line: str = ""
    # ISO datetime của lần xử lý gần nhất, được lưu trong kho tài khoản.
    last_run_at: str = ""
    # Kết quả lần chạy trước (để Chi tiết + nút Xóa cookie; không ghi đè status hiện tại).
    last_status: TokenStatus | None = None
    # Chỉ tồn tại trong phiên để phân biệt token đã thực sự bắt đầu.
    started_at: str = ""
    profile_id: str = field(init=False)
    updated_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self) -> None:
        # Ưu tiên hash theo credential; nếu không có (chỉ có uid|password) thì
        # dùng login_id để mỗi tài khoản vẫn có profile Chrome riêng.
        self.profile_id = sanitize_profile_id(self.token or self.login_id or "fb")
        if not self.raw_line:
            self.raw_line = self.token

    @property
    def has_password_login(self) -> bool:
        return bool(self.login_id and self.password)

    @property
    def display_token(self) -> str:
        return mask_token(self.token)

    @property
    def display_account(self) -> str:
        """Nhãn gọn để hiển thị trên bảng trạng thái."""
        if self.token:
            if is_cookie_string(self.token):
                cookies = parse_cookies_from_credential(self.token)
                c_user = next(
                    (c["value"] for c in cookies if c["name"] == "c_user"),
                    "",
                )
                if c_user:
                    return f"Cookie · {c_user}"
                return f"Cookie · {mask_token(self.token, 6)}"
            if is_access_token(self.token):
                return f"Token · {mask_token(self.token, 6)}"
            head = self.token.split("|", 1)[0].strip()
            if head.isdigit():
                return f"Session · {head}"
            return mask_token(self.token, 6)
        if self.has_password_login:
            return f"Pass · {self.login_id}"
        return "-"

    @property
    def display_user(self) -> str:
        return self.user_name or self.user_id or "—"

    def update_status(self, status: TokenStatus, message: str = "") -> None:
        self.status = status
        self.message = message
        self.updated_at = datetime.now()

    @property
    def display_last_run(self) -> str:
        if not self.last_run_at:
            return "Chưa chạy"
        try:
            value = datetime.fromisoformat(self.last_run_at)
            return value.strftime("%d/%m/%Y %H:%M")
        except ValueError:
            return self.last_run_at

    @property
    def effective_error_status(self) -> TokenStatus | None:
        """Trạng thái lỗi dùng để hiện nút Xóa cookie (ưu tiên last_status khi đang chờ)."""
        status = self.status
        if status == TokenStatus.PENDING and self.last_status is not None:
            status = self.last_status
        if status in {
            TokenStatus.FAILED,
            TokenStatus.EXPIRED,
            TokenStatus.INVALID,
            TokenStatus.STOPPED,
        }:
            return status
        return None

    @property
    def can_clear_cookie(self) -> bool:
        return self.effective_error_status is not None

    def to_row(self) -> tuple[str, str, str, str, str, str]:
        """Dữ liệu hiển thị trên bảng UI."""
        detail = truncate(self.message, 90) if self.message else ""
        if not detail and self.last_status is not None:
            detail = self.last_status.value
        return (
            str(self.index),
            self.display_account,
            self.status.value,
            self.display_user,
            self.display_last_run,
            detail or "—",
        )
