"""
Cấu hình trung tâm của ứng dụng.
Dễ mở rộng: thêm key mới tại đây thay vì hard-code trong UI/Service.
"""

from pathlib import Path

# Thư mục gốc dự án
BASE_DIR = Path(__file__).resolve().parent.parent

# Thư mục dữ liệu runtime
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
PROFILES_DIR = BASE_DIR / "profiles"

# Tạo thư mục nếu chưa có
for _dir in (DATA_DIR, LOG_DIR, PROFILES_DIR):
    _dir.mkdir(parents=True, exist_ok=True)

# --- Chrome / Selenium ---
CHROME_BINARY_PATH: str | None = None  # None = tự tìm Chrome hệ thống
HEADLESS: bool = False
PAGE_LOAD_TIMEOUT: int = 45
IMPLICIT_WAIT: int = 5
# True = giữ cửa sổ Chrome sau khi login thành công (không đóng tab)
KEEP_BROWSER_ON_SUCCESS: bool = True
# True = giữ Chrome cả khi thất bại cuối (checkpoint / lỗi) để kiểm tra thủ công
KEEP_BROWSER_ON_FAILURE: bool = False

# --- Facebook ---
FACEBOOK_HOME_URL = "https://www.facebook.com/"
FACEBOOK_LOGIN_URL = (
    "https://www.facebook.com/login/device-based/regular/login/"
    "?login_attempt=1&next=https%3A%2F%2Fwww.facebook.com%2F&access_token={token}"
)
# Trang form đăng nhập bằng email/số điện thoại + mật khẩu
FACEBOOK_LOGIN_PAGE_URL = "https://www.facebook.com/login.php"
GRAPH_ME_URL = "https://graph.facebook.com/me?fields=id,name&access_token={token}"
# Messenger thread tới page / user theo ID số
FACEBOOK_MESSENGER_THREAD_URL = "https://www.facebook.com/messages/t/{page_id}"
FACEBOOK_MESSENGER_COMPOSE_URL = "https://www.facebook.com/messages/compose/?ids={page_id}"

# --- Đổi tên / ảnh đại diện (sau login TK cá nhân) ---
# Meta đã chuyển cài đặt tên/ảnh sang Accounts Center
FACEBOOK_ACCOUNTS_CENTER_PROFILES_URL = "https://accountscenter.facebook.com/profiles/"
# Form tên cũ (có thể còn trên một số tài khoản)
FACEBOOK_NAME_SETTINGS_URL = "https://www.facebook.com/settings?tab=account&section=name&view"
# Trang cá nhân www (dùng khi cần fallback). {user_id} = c_user.
FACEBOOK_PROFILE_URL = "https://www.facebook.com/profile.php?id={user_id}"
FACEBOOK_PROFILE_ME_URL = "https://www.facebook.com/me"
# mbasic — UI đơn giản, chỉ có upload ảnh đại diện (không nhầm ảnh bìa)
FACEBOOK_MBASIC_HOME_URL = "https://mbasic.facebook.com/"
FACEBOOK_MBASIC_PROFILE_URL = "https://mbasic.facebook.com/profile.php?id={user_id}"
FACEBOOK_MBASIC_ME_URL = "https://mbasic.facebook.com/me"
# URL upload ảnh đại diện (không đụng ảnh bìa)
FACEBOOK_MBASIC_PROFILE_PICTURE_URL = "https://mbasic.facebook.com/profile_picture/"
FACEBOOK_M_PROFILE_PICTURE_URL = "https://m.facebook.com/profile_picture/"

# --- Auto gửi tin sau login (tài khoản cá nhân → Page) ---
DEFAULT_PAGE_ID = ""
DEFAULT_DM_MESSAGE = "Xin chào"
SEND_MESSAGE_AFTER_LOGIN = True
MESSAGE_SEND_TIMEOUT = 25  # giây chờ ô soạn tin / nút gửi
# Delay ngẫu nhiên giữa các lần gửi Page ID trong cùng một tài khoản
MESSAGE_DELAY_MIN_SECONDS = 2.0
MESSAGE_DELAY_MAX_SECONDS = 6.0
# Giữ alias cũ (trung điểm khoảng delay) để tương thích code cũ nếu còn tham chiếu
MESSAGE_BETWEEN_PAGES_SECONDS = 4.0
MESSAGE_TEMPLATES_FILE = DATA_DIR / "message_templates.json"
TOKEN_STORE_FILE = DATA_DIR / "saved_accounts.json"
# Lưu trạng thái công tắc Bật/Tắt (và tuỳ chọn UI khác)
UI_PREFS_FILE = DATA_DIR / "ui_prefs.json"

# --- Đổi tên / ảnh đại diện ---
# True = sau khi login thành công sẽ vào tài khoản đổi tên + ảnh đại diện
UPDATE_PROFILE_AFTER_LOGIN = True
PROFILE_UPDATE_TIMEOUT = 25  # giây chờ các phần tử trang cài đặt / hộp thoại
PROFILE_TEMPLATES_FILE = DATA_DIR / "profile_templates.json"

# --- Worker ---
DEFAULT_THREAD_COUNT = 2
MAX_THREAD_COUNT = 20
MAX_RETRY = 2
RETRY_DELAY_SECONDS = 3
WORKER_STAGGER_SECONDS = 1.5  # Giãn cách mở Chrome giữa các luồng

# --- UI ---
APP_TITLE = "Auto Login Facebook"
APP_SIZE = "1200x980"
MIN_SIZE = (1040, 820)

# Biểu tượng ứng dụng
ICON_PNG = BASE_DIR / "assets" / "app_icon.png"
ICON_PNG_32 = BASE_DIR / "assets" / "app_icon_32.png"
ICON_PNG_64 = BASE_DIR / "assets" / "app_icon_64.png"
ICON_ICO = BASE_DIR / "assets" / "app_icon.ico"
