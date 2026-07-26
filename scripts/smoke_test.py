"""
Smoke test nhanh — không mở Chrome thật với token.
Chạy: .venv\\Scripts\\python.exe scripts\\smoke_test.py
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def check(name: str, fn) -> bool:
    try:
        fn()
        print(f"[PASS] {name}")
        return True
    except Exception as exc:
        print(f"[FAIL] {name}: {exc}")
        traceback.print_exc()
        return False


def test_paths() -> None:
    from config import settings

    assert settings.ICON_PNG.exists(), f"Thiếu PNG: {settings.ICON_PNG}"
    assert settings.ICON_ICO.exists(), f"Thiếu ICO: {settings.ICON_ICO}"
    assert settings.LOG_DIR.exists()
    assert settings.PROFILES_DIR.exists()
    assert settings.KEEP_BROWSER_ON_SUCCESS is True


def test_parse_tokens() -> None:
    from utils.helpers import parse_token_lines, mask_token

    text = "AAA\n# comment\nBBB|uid|name\nAAA\n"
    tokens = parse_token_lines(text)
    # uid|xs dạng được giữ nguyên cả dòng
    assert tokens == ["AAA", "BBB|uid|name"], tokens
    assert "..." in mask_token("EAAAAU1234567890ABCDEF")


def test_controller_load() -> None:
    from controllers.main_controller import MainController
    from utils.constants import TokenStatus

    ctl = MainController()
    items = ctl.load_tokens_from_text("TOK1\nTOK2\n")
    assert len(items) == 2
    assert items[0].status == TokenStatus.PENDING
    assert items[0].profile_id.startswith("fb_")


def test_parse_cookies() -> None:
    from utils.helpers import parse_cookies_from_credential, parse_token_lines

    cookie_line = "c_user=123; xs=abc%3Adef; fr=zzz"
    cookies = parse_cookies_from_credential(cookie_line)
    names = {c["name"] for c in cookies}
    assert "c_user" in names and "xs" in names, names

    uid_xs = parse_cookies_from_credential("123456|xs_value_here")
    assert uid_xs[0]["name"] == "c_user" and uid_xs[0]["value"] == "123456"
    assert uid_xs[1]["name"] == "xs"

    lines = parse_token_lines(cookie_line + "\n123|xsval\n")
    assert len(lines) == 2
    print("       cookie parse OK")


def test_split_uid_pass_cookie() -> None:
    from utils.helpers import parse_cookies_from_credential, split_credential

    sample = (
        "100000142386053|9085218zaim|"
        "datr=4POzZGcxOh9Ys_1HDDfuUnvy; sb=_MfcZF-JnMmVW5ktOTz8p0mt; "
        "fr=1mowNJZGti0vAgWL7.AWfyHK__UNqm6h4yInlwayofj48V11W89TMy6FHfl5jbseDzW_g"
        ".BlvoLB..AAA.0.0.BqTpDL.AWc5kQ8iIQZ_yB2NgAGYV1id0Fs; ps_l=1; ps_n=1; "
        "c_user=100000142386053; xs=47%3Aq_If2pOb20nWtg%3A2%3A1783533762%3A-1%3A-1"
    )
    cred, login_id, password = split_credential(sample)
    assert login_id == "100000142386053", login_id
    assert password == "9085218zaim", password
    assert "c_user=" in cred and "xs=" in cred, cred
    assert not cred.startswith("100000"), cred

    cookies = parse_cookies_from_credential(cred)
    by_name = {c["name"]: c["value"] for c in cookies}
    assert by_name.get("c_user") == "100000142386053"
    assert by_name.get("xs", "").startswith("47%3A")
    assert "datr" in by_name and "sb" in by_name

    # parse trực tiếp cả dòng gốc cũng ra đúng cookie
    cookies2 = parse_cookies_from_credential(sample)
    assert {c["name"] for c in cookies2} >= {"c_user", "xs", "datr"}

    # Định dạng cũ vẫn giữ
    assert split_credential("123|shortpass") == ("", "123", "shortpass")
    uid_xs = "123|12%3Along_xs_value_here_abc"
    assert split_credential(uid_xs) == (uid_xs, "", "")
    print("       uid|pass|cookie OK")


def test_app_state_pause_stop() -> None:
    from models.app_state import AppState
    from utils.constants import AppMode

    st = AppState()
    st.request_start()
    assert st.mode == AppMode.RUNNING
    st.request_pause()
    assert st.mode == AppMode.PAUSED
    assert not st.pause_event.is_set()
    st.request_resume()
    assert st.mode == AppMode.RUNNING
    st.request_stop()
    assert st.should_stop()


def test_keep_browser_logic_flags() -> None:
    from config import settings
    from services.worker_manager import WorkerManager
    from models.app_state import AppState

    wm = WorkerManager(AppState())
    assert hasattr(wm, "_keep_browser")
    assert hasattr(wm, "_kept_drivers")
    assert hasattr(wm, "_send_dm_after_login")
    assert hasattr(wm, "message_service")
    assert hasattr(wm, "_checkpoint")
    assert hasattr(wm, "_force_close_active_drivers")
    assert hasattr(wm, "_wait_workers_exit")
    assert wm._active_workers == 0
    assert settings.KEEP_BROWSER_ON_SUCCESS is True
    assert settings.SEND_MESSAGE_AFTER_LOGIN is True


def test_stop_keeps_flag_until_workers_exit() -> None:
    """Stop không được clear stop_event khi còn worker đang chạy."""
    import threading
    import time

    from models.app_state import AppState
    from services.worker_manager import WorkerManager
    from utils.constants import AppMode, TokenStatus
    from models.token_item import TokenItem

    state = AppState()
    wm = WorkerManager(state)
    item = TokenItem(index=1, token="FAKE_TOKEN")
    state.tokens = [item]
    state.request_start()
    wm._running = True

    started = threading.Event()
    finished = threading.Event()

    def fake_worker() -> None:
        with wm._lock:
            wm._active_workers += 1
        started.set()
        try:
            # Giả lập worker đang xử lý — chỉ thoát khi should_stop
            while not state.should_stop():
                time.sleep(0.05)
            item.update_status(TokenStatus.STOPPED, "Đã dừng")
        finally:
            with wm._lock:
                wm._active_workers = max(0, wm._active_workers - 1)
            finished.set()

    threading.Thread(target=fake_worker, daemon=True).start()
    assert started.wait(2.0)

    state.request_stop()
    assert state.should_stop()
    assert state.mode == AppMode.STOPPING

    # Trong lúc worker chưa thoát, stop_event phải vẫn còn
    time.sleep(0.1)
    assert state.should_stop(), "stop_event bị xóa quá sớm"

    assert finished.wait(2.0)
    assert wm._wait_workers_exit(timeout=2.0)
    state.reset_control_flags()
    assert not state.should_stop()
    assert state.mode == AppMode.IDLE


def test_window_tile_layouts() -> None:
    from utils.helpers import compute_window_tile, window_grid_shape

    assert window_grid_shape(2) == (1, 2)
    assert window_grid_shape(5) == (2, 3)
    assert window_grid_shape(10) == (2, 5)
    assert window_grid_shape(20) == (4, 5)

    # 2 cửa sổ: cạnh nhau, không chồng
    a = compute_window_tile(0, 2)
    b = compute_window_tile(1, 2)
    assert a[2] > 0 and a[3] > 0
    assert a[0] < b[0], (a, b)

    # 5 cửa sổ: slot 0 và 3 khác hàng
    s0 = compute_window_tile(0, 5)
    s3 = compute_window_tile(3, 5)
    assert s3[1] > s0[1], (s0, s3)


def test_ui_prefs_persist() -> None:
    from tempfile import TemporaryDirectory

    from config import settings
    from controllers.main_controller import MainController

    original = settings.UI_PREFS_FILE
    try:
        with TemporaryDirectory() as temp_dir:
            settings.UI_PREFS_FILE = Path(temp_dir) / "ui_prefs.json"
            ctl = MainController()
            defaults = ctl.load_ui_prefs()
            assert "enable_update_profile" in defaults
            assert "enable_send_message" in defaults

            ctl.save_ui_prefs(
                enable_update_profile=False,
                enable_send_message=True,
                thread_count=7,
            )
            loaded = ctl.load_ui_prefs()
            assert loaded["enable_update_profile"] is False
            assert loaded["enable_send_message"] is True
            assert loaded["thread_count"] == 7

            ctl.save_ui_prefs(
                enable_update_profile=True,
                enable_send_message=False,
                thread_count=3,
            )
            loaded2 = MainController().load_ui_prefs()
            assert loaded2["enable_update_profile"] is True
            assert loaded2["enable_send_message"] is False
            assert loaded2["thread_count"] == 3
            assert "thread_count" in defaults
            assert defaults["thread_count"] == settings.DEFAULT_THREAD_COUNT
    finally:
        settings.UI_PREFS_FILE = original


def test_saved_accounts_and_run_time() -> None:
    from tempfile import TemporaryDirectory

    from config import settings
    from controllers.main_controller import MainController
    from models.token_item import TokenItem
    from utils.constants import TokenStatus
    from views.main_window import MainWindow

    original_path = settings.TOKEN_STORE_FILE
    try:
        with TemporaryDirectory() as temp_dir:
            settings.TOKEN_STORE_FILE = Path(temp_dir) / "accounts.json"
            ctl = MainController()
            assert ctl.save_token_store("TOK1\nTOK2\n") == 2
            assert ctl.load_saved_token_text() == "TOK1\nTOK2"

            item = TokenItem(index=1, token="TOK1", raw_line="TOK1")
            item.started_at = "2026-07-14T20:00:00"
            item.update_status(TokenStatus.EXPIRED, "Cookie hết hạn / checkpoint")
            item.user_id = "123"
            item.user_name = "Test User"
            ctl._record_token_run(item)
            loaded = ctl.load_tokens_from_text("TOK1\nTOK2")
            assert loaded[0].last_run_at
            assert loaded[0].status == TokenStatus.PENDING
            assert loaded[0].last_status == TokenStatus.EXPIRED
            assert "hết hạn" in loaded[0].message.lower() or "checkpoint" in loaded[0].message.lower()
            assert loaded[0].user_name == "Test User"
            assert loaded[1].last_run_at == ""
            assert loaded[1].status == TokenStatus.PENDING
            assert MainWindow._can_clear_cookie(loaded[0])
            assert loaded[0].can_clear_cookie
            assert not MainWindow._can_clear_cookie(loaded[1])
            assert ctl.clear_error_cookies()[0] >= 1
            # Tài khoản lỗi bị gỡ khỏi danh sách + kho
            assert len(ctl.state.tokens) == 1
            assert ctl.state.tokens[0].raw_line == "TOK2"
            assert ctl.load_saved_token_text() == "TOK2"
    finally:
        settings.TOKEN_STORE_FILE = original_path


def test_start_requires_page_id() -> None:
    from controllers.main_controller import MainController

    ctl = MainController()
    groups = ctl._parse_page_id_groups(
        "1001 2001\n1002 2002\n1002 2003\n# ghi chú\n",
        account_count=2,
    )
    assert groups == [["1001", "1002"], ["2001", "2002", "2003"]], groups
    # 1 tài khoản: ID trên cùng dòng không bị tách thành nhiều cột
    one = ctl._parse_page_id_groups("1001 1002\n1003", account_count=1)
    assert one == [["1001", "1002", "1003"]], one
    # Fallback theo dòng khi số cột ≠ số TK
    by_row = ctl._parse_page_id_groups(
        "1001,1002,1003\n2001,2002,2003",
        account_count=2,
    )
    assert by_row == [["1001", "1002", "1003"], ["2001", "2002", "2003"]], by_row
    tab_groups = ctl._parse_page_id_groups(
        "1001\t\t3001\n1002\t\t3002\n",
        account_count=3,
    )
    assert tab_groups == [["1001", "1002"], [], ["3001", "3002"]], tab_groups
    messages = ctl._parse_message_templates(
        "Xin chào\nDòng hai\n---\nMẫu thứ hai\n---\nXin chào\nDòng hai"
    )
    assert messages == ["Xin chào\nDòng hai", "Mẫu thứ hai"], messages
    attachments = ctl._parse_attachment_paths(
        '"C:\\A File.pdf"\nC:\\image.png\nC:\\image.png'
    )
    assert attachments == ["C:\\A File.pdf", "C:\\image.png"], attachments

    try:
        ctl.start("TOK1\n", 1, page_id="", dm_message="hi")
        raise AssertionError("Phải yêu cầu Page ID")
    except ValueError as exc:
        assert "Page ID" in str(exc)

    try:
        ctl.start("TOK1\n", 1, page_id="123", dm_message="")
        raise AssertionError("Phải yêu cầu nội dung tin")
    except ValueError as exc:
        assert "tin nhắn" in str(exc).lower() or "nội dung" in str(exc).lower()

    try:
        ctl.start(
            "TOK1\n",
            1,
            page_id="123",
            dm_message="hi",
            attachment_path="Z:\\file-khong-ton-tai.pdf",
        )
        raise AssertionError("Phải kiểm tra file đính kèm")
    except ValueError as exc:
        assert "đính kèm" in str(exc).lower()

    try:
        ctl.start(
            "TOK1\nTOK2\n",
            1,
            page_id="1001\n1002\n1003",  # 1 cột / 3 dòng ≠ 2 tài khoản
            dm_message="hi",
            enable_update_profile=False,
        )
        raise AssertionError("Phải yêu cầu khớp số cột/nhóm Page ID")
    except ValueError as exc:
        assert "cột" in str(exc).lower() or "nhóm" in str(exc).lower()


def test_ui_boot_and_icon() -> None:
    from controllers.main_controller import MainController
    from views.main_window import MainWindow

    ctl = MainController()
    app = MainWindow(ctl)
    # Icon da gan?
    assert Path(str(getattr(__import__("config").settings, "ICON_ICO"))).exists()
    # Co logo header hoac it nhat khong crash
    app.update_idletasks()
    app.update()
    # Dong sau khi boot OK
    app.after(200, app.destroy)
    app.mainloop()


def test_chrome_available() -> None:
    import shutil
    from pathlib import Path

    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path.home() / r"AppData\Local\Google\Chrome\Application\chrome.exe",
    ]
    found = next((p for p in candidates if p.exists()), None)
    which = shutil.which("chrome") or shutil.which("google-chrome")
    assert found or which, "Khong tim thay Google Chrome tren may"
    print(f"       Chrome: {found or which}")


def main() -> int:
    print("=== Smoke test Auto Login Facebook ===")
    print(f"ROOT = {ROOT}")
    tests = [
        ("Paths / icon / settings", test_paths),
        ("Parse token lines", test_parse_tokens),
        ("Controller load tokens", test_controller_load),
        ("Parse cookies / uid|xs", test_parse_cookies),
        ("Split uid|pass|cookie", test_split_uid_pass_cookie),
        ("AppState pause/stop", test_app_state_pause_stop),
        ("Keep-browser flags", test_keep_browser_logic_flags),
        ("Stop giữ cờ đến khi worker thoát", test_stop_keeps_flag_until_workers_exit),
        ("Window tile 2/5/10/20", test_window_tile_layouts),
        ("UI prefs Bật/Tắt", test_ui_prefs_persist),
        ("Saved accounts / run time", test_saved_accounts_and_run_time),
        ("Start requires page/message", test_start_requires_page_id),
        ("Chrome installed", test_chrome_available),
        ("UI boot + icon", test_ui_boot_and_icon),
    ]
    results = [check(name, fn) for name, fn in tests]
    passed = sum(1 for x in results if x)
    print(f"\n=== Result: {passed}/{len(results)} PASS ===")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
