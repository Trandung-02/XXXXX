# Auto Login Facebook (Chrome Multi-Thread)

Ứng dụng Desktop tự động đăng nhập Facebook bằng **Access Token** trên Google Chrome, hỗ trợ nhiều luồng song song, mỗi luồng một Chrome profile riêng.

> Chỉ dùng với tài khoản/token mà bạn có quyền hợp pháp. Tự động hóa có thể vi phạm điều khoản dịch vụ của Facebook — tự chịu trách nhiệm khi sử dụng.

---

## 1. Đề xuất công nghệ

| Thành phần | Lựa chọn | Lý do |
|---|---|---|
| Ngôn ngữ | **Python 3.10+** | Hệ sinh thái automation mạnh, dễ bảo trì |
| UI | **CustomTkinter** | Giao diện hiện đại, nhẹ, đủ cho tool nội bộ |
| Browser | **Selenium + Chrome** | Ổn định, dễ gắn profile riêng từng luồng |
| Driver | **webdriver-manager** | Tự tải ChromeDriver đúng phiên bản |
| HTTP check | **requests** | Kiểm tra token qua Graph API trước khi mở Chrome |

**Kiến trúc:** MVC thu gọn

```
View (CustomTkinter)  →  Controller  →  Services (Chrome / Facebook / Worker / Logger)
                              ↓
                           Models (TokenItem, AppState)
```

---

## 2. Cấu trúc dự án

```
autosendtoken/
├── main.py                 # Entry point
├── requirements.txt
├── README.md
├── config/
│   └── settings.py         # Cấu hình trung tâm
├── models/
│   ├── token_item.py       # Model 1 token + trạng thái
│   └── app_state.py        # State Pause/Stop shared
├── services/
│   ├── logger_service.py   # Log file + UI callback
│   ├── chrome_service.py   # Tạo Chrome theo profile
│   ├── facebook_login_service.py
│   └── worker_manager.py   # Thread pool + retry
├── controllers/
│   └── main_controller.py
├── views/
│   └── main_window.py
├── utils/
│   ├── constants.py
│   └── helpers.py
├── data/                   # File token mẫu / import
├── logs/                   # Log theo ngày
└── profiles/               # Chrome user-data-dir từng token
```

---

## 3. Triển khai từng bước

### Bước 1 — Cài Python & Chrome

1. Cài [Python 3.10+](https://www.python.org/downloads/) (tick **Add to PATH**).
2. Cài sẵn **Google Chrome**.
3. Mở PowerShell tại thư mục dự án:

```powershell
cd E:\Code\autosendtoken
```

### Bước 2 — Tạo môi trường ảo

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Nếu PowerShell chặn script:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### Bước 3 — Cài dependency

```powershell
pip install -r requirements.txt
```

### Bước 4 — Chuẩn bị token

- Tạo file `data\tokens.txt`, mỗi dòng một access token.
- Hoặc dán trực tiếp vào ô Token trên giao diện.
- Định dạng hỗ trợ: `token` hoặc `token|uid|name`.

### Bước 5 — Chạy ứng dụng

```powershell
python main.py
```

### Bước 6 — Sử dụng

1. Paste / Import danh sách token.
2. Nhập **Số luồng** (ví dụ `2`–`5`; không nên quá cao nếu máy yếu).
3. Bấm **Start** → Chrome mở theo từng profile.
4. Theo dõi bảng trạng thái + log.
5. **Pause** tạm dừng nhận token mới / **Resume** tiếp tục.
6. **Stop** dừng an toàn, đánh dấu token còn lại là Đã dừng.

---

## 4. Luồng xử lý 1 token

1. Worker lấy token từ queue.
2. `FacebookLoginService.validate_token()` gọi Graph API `/me`.
   - Lỗi OAuth `190` → **Token hết hạn**.
3. `ChromeService` mở Chrome với `--user-data-dir=profiles/fb_<hash>`.
4. Xóa cookie cũ → mở URL login device-based kèm `access_token`.
5. Kiểm tra cookie `c_user` / element trang chủ.
6. Cập nhật UI: Thành công / Thất bại / Checkpoint…
7. Đóng Chrome; retry tối đa `MAX_RETRY` nếu lỗi tạm thời.

---

## 5. Cấu hình mở rộng

Sửa `config/settings.py`:

| Key | Ý nghĩa |
|---|---|
| `DEFAULT_THREAD_COUNT` | Số luồng mặc định |
| `MAX_THREAD_COUNT` | Trần số luồng |
| `MAX_RETRY` | Số lần thử lại |
| `HEADLESS` | `True` chạy ẩn Chrome |
| `CHROME_BINARY_PATH` | Đường dẫn chrome.exe nếu không ở mặc định |
| `WORKER_STAGGER_SECONDS` | Giãn cách mở Chrome giữa các worker |

---

## 6. Hướng mở rộng sau này

- Thêm module `services/actions/` (đăng bài, kết bạn, gửi tin…) tái sử dụng session đã login.
- Export kết quả CSV/Excel.
- Proxy / fingerprint per profile.
- Đóng gói `.exe` bằng PyInstaller:

```powershell
pip install pyinstaller
pyinstaller --noconfirm --windowed --name AutoLoginFB main.py
```

---

## 7. Xử lý lỗi thường gặp

| Hiện tượng | Cách xử lý |
|---|---|
| `chromedriver` lỗi phiên bản | `pip install -U webdriver-manager` — mở lại app |
| Chrome không mở | Kiểm tra Chrome đã cài; set `CHROME_BINARY_PATH` |
| Token hết hạn | Lấy token mới; status sẽ là **Token hết hạn** |
| Checkpoint | Mở profile đó thủ công xác minh, chạy lại |
| Máy chậm / nhiều luồng | Giảm số threads xuống 2–3 |

Log chi tiết nằm trong thư mục `logs/app_YYYYMMDD.log`.
"# XXXXX" 
