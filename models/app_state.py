"""
Trạng thái toàn cục của ứng dụng (shared state).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Event, Lock

from models.token_item import TokenItem
from utils.constants import AppMode


@dataclass
class AppState:
    """
    State dùng chung giữa Controller / Worker / UI.
    Dùng Event để Pause/Stop an toàn giữa các luồng.
    """

    mode: AppMode = AppMode.IDLE
    thread_count: int = 2
    tokens: list[TokenItem] = field(default_factory=list)
    # Sau login TK cá nhân → gửi tin tới Page này
    page_id: str = ""
    # Mỗi phần tử là nhóm Page ID theo cột (cột i → tài khoản i).
    page_id_groups: list[list[str]] = field(default_factory=list)
    dm_message: str = ""
    dm_messages: list[str] = field(default_factory=list)
    attachment_path: str = ""
    attachment_paths: list[str] = field(default_factory=list)
    # Sau login → đổi tên hiển thị + ảnh đại diện (chọn ngẫu nhiên trong danh sách)
    profile_names: list[str] = field(default_factory=list)
    profile_avatar_paths: list[str] = field(default_factory=list)
    # Cờ bật/tắt từng bước (UI switch ghi đè mặc định settings)
    enable_update_profile: bool = True
    enable_send_message: bool = True
    # Delay ngẫu nhiên (giây) giữa các lần gửi Page ID
    message_delay_min: float = 2.0
    message_delay_max: float = 6.0

    pause_event: Event = field(default_factory=Event)
    stop_event: Event = field(default_factory=Event)
    _lock: Lock = field(default_factory=Lock)

    def __post_init__(self) -> None:
        # pause_event.set() nghĩa là ĐƯỢC phép chạy (không pause)
        self.pause_event.set()
        self.stop_event.clear()

    def reset_control_flags(self) -> None:
        with self._lock:
            self.stop_event.clear()
            self.pause_event.set()
            self.mode = AppMode.IDLE

    def request_start(self) -> None:
        with self._lock:
            self.stop_event.clear()
            self.pause_event.set()
            self.mode = AppMode.RUNNING

    def request_pause(self) -> None:
        with self._lock:
            if self.mode == AppMode.RUNNING:
                self.pause_event.clear()
                self.mode = AppMode.PAUSED

    def request_resume(self) -> None:
        with self._lock:
            if self.mode == AppMode.PAUSED:
                self.pause_event.set()
                self.mode = AppMode.RUNNING

    def request_stop(self) -> None:
        with self._lock:
            self.stop_event.set()
            self.pause_event.set()  # Mở pause để worker thoát vòng chờ
            self.mode = AppMode.STOPPING

    def wait_if_paused(self, timeout: float = 0.5) -> bool:
        """
        Chờ khi đang pause.
        Trả về False nếu đã nhận lệnh Stop.
        """
        while not self.pause_event.is_set():
            if self.stop_event.is_set():
                return False
            self.pause_event.wait(timeout=timeout)
        return not self.stop_event.is_set()

    def should_stop(self) -> bool:
        return self.stop_event.is_set()
