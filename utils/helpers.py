"""
Các hàm tiện ích nhỏ, không phụ thuộc UI.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path


def mask_token(token: str, keep: int = 8) -> str:
    """Ẩn phần giữa token/cookie để log/an toàn hiển thị."""
    token = (token or "").strip()
    if len(token) <= keep * 2:
        return token[:4] + "****" if token else ""
    return f"{token[:keep]}...{token[-keep:]}"


def sanitize_profile_id(raw: str) -> str:
    """Tạo id profile Chrome an toàn từ token (hash ngắn)."""
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    return f"fb_{digest}"


def is_access_token(value: str) -> bool:
    """Access token Graph thường bắt đầu bằng EAAA..."""
    return bool(re.match(r"^EAAA[A-Za-z0-9]+", (value or "").strip()))


def is_cookie_string(value: str) -> bool:
    """Chuỗi cookie đầy đủ (có c_user= / xs= và dấu ;)."""
    lower = (value or "").lower()
    return ("c_user=" in lower or "xs=" in lower) and ("=" in value)


def parse_token_lines(text: str) -> list[str]:
    """
    Parse danh sách credential từ text (mỗi dòng 1 mục).

    Hỗ trợ:
    - uid|password|cookie  (ưu tiên)
    - Cookie đầy đủ: c_user=...; xs=...; fr=...
    - uid|xs  hoặc  uid|xs|fr
    - Access token: EAAA...
    - EAAA...|uid|name  (chỉ lấy token)
    """
    items: list[str] = []
    seen: set[str] = set()

    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue

        # Giữ nguyên cả dòng (kể cả phần |login|password nếu có) để
        # split_credential() tách chi tiết ở bước sau.
        credential = line

        if not credential or credential in seen:
            continue
        seen.add(credential)
        items.append(credential)

    return items


def _looks_like_xs(value: str) -> bool:
    """Đoán một chuỗi có phải giá trị cookie 'xs' hay không (để không nhầm với password)."""
    value = value or ""
    return len(value) > 20 or "%" in value or ":" in value


def _split_uid_pass_cookie(raw: str) -> tuple[str, str, str] | None:
    """
    Tách dạng uid|password|cookie.
    VD: 100000142386053|9085218zaim|datr=...; c_user=...; xs=...
    Trả về (cookie, uid, password) hoặc None nếu không khớp.
    """
    first = raw.find("|")
    if first <= 0:
        return None
    second = raw.find("|", first + 1)
    if second <= first:
        return None

    uid = raw[:first].strip()
    password = raw[first + 1 : second].strip()
    cookie = raw[second + 1 :].strip()

    if not uid.isdigit() or not password or not cookie:
        return None
    if not is_cookie_string(cookie):
        return None
    # Tránh nhầm uid|xs|... khi field 2 trông như giá trị xs
    if _looks_like_xs(password):
        return None
    return cookie, uid, password


def split_credential(raw: str) -> tuple[str, str, str]:
    """
    Tách 1 dòng thành (credential, login_id, password).

    - credential: cookie / uid|xs / access token EAAA — dùng đăng nhập bằng session.
    - login_id + password: dùng đăng nhập lại bằng mật khẩu khi token/cookie lỗi.
      login_id sẽ được điền thẳng vào ô "Email/số điện thoại" của Facebook
      (chấp nhận cả email, số điện thoại hoặc uid).

    Định dạng hỗ trợ:
        uid|password|cookie              (ưu tiên — cookie login, pass dự phòng)
        EAAA...|login_id|password
        c_user=..; xs=..|login_id|password
        uid|xs|fr|login_id|password      (>=4 field: 2 field cuối là login|password)
        uid|password                     (không có session, chỉ đăng nhập mật khẩu)

    Các định dạng cũ vẫn giữ nguyên: cookie đầy đủ, uid|xs, uid|xs|fr, EAAA...
    """
    raw = (raw or "").strip()
    if not raw:
        return "", "", ""

    # Ưu tiên: uid|password|cookie (cookie có thể chứa c_user=/xs= → không dùng
    # is_cookie_string trên cả dòng vì sẽ nhầm UID thành credential).
    uid_pass_cookie = _split_uid_pass_cookie(raw)
    if uid_pass_cookie is not None:
        return uid_pass_cookie

    head = raw.split("|", 1)[0].strip()

    # Cookie đầy đủ ở đầu dòng (có thể kèm |login_id|password phía sau)
    if is_cookie_string(head) or ("|" not in raw and is_cookie_string(raw)):
        parts = raw.split("|")
        cred = parts[0].strip()
        login_id = parts[1].strip() if len(parts) >= 2 else ""
        password = parts[2].strip() if len(parts) >= 3 else ""
        return cred, login_id, password

    # Access token EAAA: EAAA|login_id|password
    if is_access_token(head):
        parts = [p.strip() for p in raw.split("|")]
        cred = parts[0]
        login_id = parts[1] if len(parts) >= 2 else ""
        password = parts[2] if len(parts) >= 3 else ""
        return cred, login_id, password

    if "|" in raw:
        parts = [p.strip() for p in raw.split("|") if p.strip()]
        # uid|xs [|fr] |login_id|password  → 2 field cuối là login|password
        if len(parts) >= 4 and parts[0].isdigit():
            cred = "|".join(parts[:-2])
            return cred, parts[-2], parts[-1]
        # uid|password (không đủ dựng cookie → chỉ đăng nhập mật khẩu)
        if len(parts) == 2 and parts[0].isdigit() and not _looks_like_xs(parts[1]):
            return "", parts[0], parts[1]
        # Còn lại: uid|xs hoặc uid|xs|fr → giữ nguyên làm credential
        return raw, "", ""

    return raw, "", ""


def parse_cookies_from_credential(raw: str) -> list[dict]:
    """
    Chuyển credential → list cookie Selenium.
    Trả về [] nếu là access token thuần (xử lý riêng ở service).
    """
    raw = (raw or "").strip()
    if not raw:
        return []

    # Nếu còn nguyên dòng uid|pass|cookie thì tách cookie ra trước
    uid_pass_cookie = _split_uid_pass_cookie(raw)
    if uid_pass_cookie is not None:
        raw = uid_pass_cookie[0]

    # Access token thuần / EAAA|uid|name → không parse cookie ở đây
    head = raw.split("|", 1)[0].strip()
    if is_access_token(head) and not is_cookie_string(raw):
        return []

    cookies: list[dict] = []

    # Dạng cookie đầy đủ: c_user=...; xs=...  (hoặc datr=...; c_user=...; xs=...)
    if is_cookie_string(raw) and not (head.isdigit() and "|" in raw):
        for part in raw.split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            name, value = part.split("=", 1)
            name, value = name.strip(), value.strip()
            if not name:
                continue
            cookies.append(_cookie_dict(name, value))
        return cookies

    # Dạng uid|xs  hoặc uid|xs|fr
    if "|" in raw:
        parts = [p.strip() for p in raw.split("|") if p.strip()]
        if len(parts) >= 2 and parts[0].isdigit():
            cookies.append(_cookie_dict("c_user", parts[0]))
            cookies.append(_cookie_dict("xs", parts[1]))
            if (
                len(parts) >= 3
                and len(parts[2]) > 10
                and not is_access_token(parts[2])
                and not is_cookie_string(parts[2])
            ):
                cookies.append(_cookie_dict("fr", parts[2]))
            return cookies

    return cookies


def _cookie_dict(name: str, value: str) -> dict:
    return {
        "name": name,
        "value": value,
        "domain": ".facebook.com",
        "path": "/",
        "secure": True,
    }


def ensure_dir(path: Path) -> Path:
    """Tạo thư mục nếu chưa tồn tại."""
    path.mkdir(parents=True, exist_ok=True)
    return path


def truncate(text: str, max_len: int = 120) -> str:
    """Cắt chuỗi dài để hiển thị gọn trên UI."""
    text = (text or "").replace("\n", " ").strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 3] + "..."


def is_driver_alive(driver) -> bool:
    """True nếu WebDriver còn session và còn ít nhất 1 cửa sổ."""
    if driver is None:
        return False
    try:
        handles = driver.window_handles
        if not handles:
            return False
        # Ép ping session (current_url cũng fail khi session chết)
        _ = driver.current_url
        return True
    except Exception:
        return False


def is_session_dead_error(message: str) -> bool:
    """Nhận diện lỗi Selenium khi Chrome/session đã chết."""
    text = (message or "").lower()
    markers = (
        "invalid session id",
        "no such window",
        "target window already closed",
        "chrome not reachable",
        "disconnected",
        "web view not found",
        "session deleted",
        "browser has closed",
    )
    return any(m in text for m in markers)


def get_screen_work_area() -> tuple[int, int, int, int]:
    """
    Vùng làm việc màn hình chính (trừ taskbar).
    Trả về (x, y, width, height). Fallback 1920x1080 nếu không lấy được.
    """
    try:
        import ctypes
        from ctypes import wintypes

        # Đồng bộ DPI với Chrome (tránh lệch tọa độ khi scale 125%/150%)
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", wintypes.LONG),
                ("top", wintypes.LONG),
                ("right", wintypes.LONG),
                ("bottom", wintypes.LONG),
            ]

        SPI_GETWORKAREA = 0x0030
        rect = RECT()
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETWORKAREA, 0, ctypes.byref(rect), 0
        )
        if ok:
            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
            if width >= 640 and height >= 480:
                return int(rect.left), int(rect.top), width, height
    except Exception:
        pass
    return 0, 0, 1920, 1080


def window_grid_shape(count: int) -> tuple[int, int]:
    """
    (rows, cols) để xếp cửa sổ Chrome cho đẹp trên màn ngang.
    Ưu tiên layout cố định cho 2 / 5 / 10 / 20.
    """
    import math

    n = max(1, int(count))
    presets = {
        1: (1, 1),
        2: (1, 2),
        3: (1, 3),
        4: (2, 2),
        5: (2, 3),
        6: (2, 3),
        7: (2, 4),
        8: (2, 4),
        9: (3, 3),
        10: (2, 5),
        12: (3, 4),
        15: (3, 5),
        16: (4, 4),
        20: (4, 5),
    }
    if n in presets:
        return presets[n]

    cols = max(1, math.ceil(math.sqrt(n * 1.6)))
    rows = max(1, math.ceil(n / cols))
    return rows, cols


def compute_window_tile(
    slot: int,
    count: int,
    *,
    margin: int = 2,
) -> tuple[int, int, int, int]:
    """
    Tọa độ 1 ô trong lưới chia màn hình cho nhiều Chrome.
    slot: chỉ số 0-based. Trả về (x, y, width, height).
    Chia hết phần dư pixel vào các ô cuối để phủ kín màn hình.
    """
    n = max(1, int(count))
    slot = max(0, min(int(slot), n - 1))
    origin_x, origin_y, screen_w, screen_h = get_screen_work_area()
    rows, cols = window_grid_shape(n)

    row = slot // cols
    col = slot % cols

    # Chia width/height có phần dư — ô cuối nhận phần còn lại
    base_w = screen_w // cols
    extra_w = screen_w % cols
    base_h = screen_h // rows
    extra_h = screen_h % rows

    x = origin_x + col * base_w + min(col, extra_w)
    y = origin_y + row * base_h + min(row, extra_h)
    cell_w = base_w + (1 if col < extra_w else 0)
    cell_h = base_h + (1 if row < extra_h else 0)

    width = max(280, cell_w - margin * 2)
    height = max(200, cell_h - margin * 2)
    x += margin
    y += margin
    return x, y, width, height
