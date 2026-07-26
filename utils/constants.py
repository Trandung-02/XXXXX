"""
Hằng số dùng chung trong toàn bộ ứng dụng.
"""

from enum import Enum


class TokenStatus(str, Enum):
    """Trạng thái xử lý của từng token."""

    PENDING = "Chờ xử lý"
    RUNNING = "Đang chạy"
    SUCCESS = "Thành công"
    FAILED = "Thất bại"
    EXPIRED = "Token hết hạn"
    INVALID = "Token không hợp lệ"
    STOPPED = "Đã dừng"
    PAUSED = "Tạm dừng"


class AppMode(str, Enum):
    """Trạng thái điều khiển ứng dụng."""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"


# Màu hiển thị trạng thái trên UI (CustomTkinter / tkinter tags)
STATUS_COLORS = {
    TokenStatus.PENDING: "#94a3b8",
    TokenStatus.RUNNING: "#38bdf8",
    TokenStatus.SUCCESS: "#22c55e",
    TokenStatus.FAILED: "#ef4444",
    TokenStatus.EXPIRED: "#f59e0b",
    TokenStatus.INVALID: "#f87171",
    TokenStatus.STOPPED: "#64748b",
    TokenStatus.PAUSED: "#a78bfa",
}


# Palette giao diện chuyên nghiệp (dark slate)
class UITheme:
    BG = "#0b1220"
    PANEL = "#111827"
    PANEL_ALT = "#0f172a"
    BORDER = "#1e293b"
    TEXT = "#e2e8f0"
    TEXT_MUTED = "#94a3b8"
    ACCENT = "#1877F2"
    ACCENT_HOVER = "#1464d0"
    SUCCESS = "#16a34a"
    SUCCESS_HOVER = "#15803d"
    DANGER = "#dc2626"
    DANGER_HOVER = "#b91c1c"
    WARNING = "#d97706"
    WARNING_HOVER = "#b45309"
    NEUTRAL = "#334155"
    NEUTRAL_HOVER = "#1e293b"
    TABLE_BG = "#0f172a"
    TABLE_FG = "#e2e8f0"
    TABLE_HEAD = "#1e293b"
    TABLE_SELECT = "#1d4ed8"
    TABLE_ROW = "#0f172a"
    TABLE_ROW_ALT = "#111827"
    TABLE_ROW_BORDER = "#1e293b"
