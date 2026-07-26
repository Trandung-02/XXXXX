"""
Giao diện chính (View) — CustomTkinter.
Chỉ chịu trách nhiệm hiển thị & nhận input; nghiệp vụ nằm ở Controller.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Callable

import customtkinter as ctk
from PIL import Image

from config import settings
from controllers.main_controller import MainController
from models.token_item import TokenItem
from utils.constants import AppMode, STATUS_COLORS, TokenStatus, UITheme


class MainWindow(ctk.CTk):
    """Cửa sổ chính của ứng dụng Auto Login Facebook."""

    def __init__(self, controller: MainController) -> None:
        super().__init__()
        self.controller = controller

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.configure(fg_color=UITheme.BG)
        self.title(settings.APP_TITLE)
        self.geometry(settings.APP_SIZE)
        self.minsize(*settings.MIN_SIZE)

        self._row_map: dict[int, dict] = {}  # index token -> widgets hàng
        self._build_ui()
        self._restore_ui_prefs()
        self._load_saved_accounts()
        self._load_saved_templates()
        self._load_saved_profile_templates()
        self._bind_controller()
        self._set_controls_idle()
        self._apply_app_icon()
        # Gắn lại icon sau khi cửa sổ map (Windows đôi khi bỏ icon lúc init sớm)
        self.after(50, self._apply_app_icon)
        self.after(300, self._apply_app_icon)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_app_icon(self) -> None:
        """Gắn biểu tượng cửa sổ / title bar / taskbar."""
        try:
            ico = settings.ICON_ICO.resolve()
            if ico.exists():
                ico_path = str(ico)
                # Windows title bar + Alt-Tab ưu tiên .ico
                self.iconbitmap(ico_path)
                self.wm_iconbitmap(ico_path)
                try:
                    self.iconbitmap(default=ico_path)
                except Exception:
                    pass

            # iconphoto dùng PNG nhỏ (PhotoImage không chịu ảnh 1024px)
            photos: list[tk.PhotoImage] = []
            for candidate in (settings.ICON_PNG_64, settings.ICON_PNG_32, settings.ICON_PNG):
                if not candidate.exists():
                    continue
                try:
                    photos.append(tk.PhotoImage(file=str(candidate.resolve())))
                except Exception:
                    continue
            if photos:
                self._icon_photos = photos  # giữ ref tránh GC
                self.iconphoto(True, *photos)
        except Exception:
            pass

    # ------------------------------------------------------------------ UI

    def _section(
        self, parent: ctk.CTk | ctk.CTkFrame, title: str, subtitle: str = ""
    ) -> tuple[ctk.CTkFrame, ctk.CTkFrame]:
        """Khung section chuẩn: tiêu đề + nội dung (chưa place — caller tự grid)."""
        wrap = ctk.CTkFrame(
            parent,
            fg_color=UITheme.PANEL,
            corner_radius=12,
            border_width=1,
            border_color=UITheme.BORDER,
        )
        head = ctk.CTkFrame(wrap, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(10, 4))

        ctk.CTkLabel(
            head,
            text=title,
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=UITheme.TEXT,
            anchor="w",
        ).pack(side="left")

        if subtitle:
            ctk.CTkLabel(
                head,
                text=subtitle,
                font=ctk.CTkFont(size=12),
                text_color=UITheme.TEXT_MUTED,
                anchor="e",
            ).pack(side="right")

        body = ctk.CTkFrame(wrap, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        return wrap, body

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        # Bảng trạng thái là vùng chính — luôn giữ tối thiểu ~6 hàng
        self.grid_rowconfigure(3, weight=1, minsize=300)

        self._build_header()          # row 0
        self._build_input_panel()     # row 1
        self._build_config_row()      # row 2 — 2 panel cấu hình cạnh nhau
        self._build_status_table()    # row 3
        self._build_log_panel()       # row 4
        self._build_footer()          # row 5

    def _build_config_row(self) -> None:
        """Hàng cấu hình theo đúng pipeline: Đổi hồ sơ → Nhắn Page."""
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=2, column=0, padx=8, pady=0, sticky="ew")
        row.grid_columnconfigure(0, weight=1, uniform="config")
        row.grid_columnconfigure(1, weight=1, uniform="config")

        self._build_profile_panel(row, 0)
        self._build_message_panel(row, 1)

    def _build_header(self) -> None:
        header = ctk.CTkFrame(
            self,
            fg_color=UITheme.PANEL,
            corner_radius=12,
            border_width=1,
            border_color=UITheme.BORDER,
            height=72,
        )
        header.grid(row=0, column=0, padx=16, pady=(12, 6), sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(1, weight=1)

        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.grid(row=0, column=0, padx=14, pady=8, sticky="w")

        if settings.ICON_PNG.exists():
            try:
                logo = Image.open(settings.ICON_PNG)
                self._logo_image = ctk.CTkImage(light_image=logo, dark_image=logo, size=(40, 40))
                ctk.CTkLabel(brand, image=self._logo_image, text="").pack(side="left", padx=(0, 12))
            except Exception:
                pass

        titles = ctk.CTkFrame(brand, fg_color="transparent")
        titles.pack(side="left")
        ctk.CTkLabel(
            titles,
            text="Auto Login Facebook",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=UITheme.TEXT,
            anchor="w",
        ).pack(anchor="w")

        pipeline = ctk.CTkFrame(titles, fg_color="transparent")
        pipeline.pack(anchor="w", pady=(4, 0))
        steps = [
            ("1", "Login"),
            ("2", "Đổi tên & ảnh"),
            ("3", "Nhắn Page"),
        ]
        for i, (num, label) in enumerate(steps):
            chip = ctk.CTkFrame(
                pipeline,
                fg_color=UITheme.PANEL_ALT,
                corner_radius=8,
                border_width=1,
                border_color=UITheme.BORDER,
            )
            chip.pack(side="left")
            ctk.CTkLabel(
                chip,
                text=f"  {num}  {label}  ",
                font=ctk.CTkFont(size=11),
                text_color=UITheme.TEXT_MUTED,
            ).pack(padx=2, pady=2)
            if i < len(steps) - 1:
                ctk.CTkLabel(
                    pipeline,
                    text=" → ",
                    font=ctk.CTkFont(size=12),
                    text_color=UITheme.BORDER,
                ).pack(side="left", padx=4)

        self.lbl_mode = ctk.CTkLabel(
            header,
            text="●  Nhàn rỗi",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=UITheme.TEXT_MUTED,
            width=140,
            anchor="e",
        )
        self.lbl_mode.grid(row=0, column=1, padx=18, sticky="e")

    def _build_input_panel(self) -> None:
        panel, body = self._section(
            self,
            "1 · Danh sách đăng nhập",
            "uid|pass|cookie · cookie lỗi thì tự nhập mật khẩu",
        )
        panel.grid(row=1, column=0, padx=16, pady=6, sticky="ew")
        body.grid_columnconfigure(0, weight=1)

        self.token_textbox = ctk.CTkTextbox(
            body,
            height=48,
            font=ctk.CTkFont(family="Consolas", size=12),
            fg_color=UITheme.PANEL_ALT,
            border_width=1,
            border_color=UITheme.BORDER,
            corner_radius=8,
        )
        self.token_textbox.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        toolbar = ctk.CTkFrame(body, fg_color="transparent")
        toolbar.grid(row=1, column=0, sticky="ew")
        toolbar.grid_columnconfigure(8, weight=1)

        self.btn_import = ctk.CTkButton(
            toolbar,
            text="Import .txt",
            width=96,
            height=34,
            fg_color=UITheme.ACCENT,
            hover_color=UITheme.ACCENT_HOVER,
            command=self._on_import,
        )
        self.btn_import.grid(row=0, column=0, padx=(0, 8))

        self.btn_save_accounts = ctk.CTkButton(
            toolbar,
            text="Lưu TK",
            width=82,
            height=34,
            fg_color=UITheme.SUCCESS,
            hover_color=UITheme.SUCCESS_HOVER,
            command=self._on_save_accounts,
        )
        self.btn_save_accounts.grid(row=0, column=1, padx=(0, 8))

        self.btn_load_accounts = ctk.CTkButton(
            toolbar,
            text="Tải TK",
            width=82,
            height=34,
            fg_color=UITheme.ACCENT,
            hover_color=UITheme.ACCENT_HOVER,
            command=lambda: self._load_saved_accounts(notify=True),
        )
        self.btn_load_accounts.grid(row=0, column=2, padx=(0, 8))

        self.btn_clear = ctk.CTkButton(
            toolbar,
            text="Xóa danh sách",
            width=104,
            height=34,
            fg_color=UITheme.NEUTRAL,
            hover_color=UITheme.NEUTRAL_HOVER,
            command=self._on_clear,
        )
        self.btn_clear.grid(row=0, column=3, padx=(0, 14))

        ctk.CTkLabel(
            toolbar,
            text="Số luồng",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        ).grid(row=0, column=4, padx=(0, 6))

        self.thread_entry = ctk.CTkEntry(
            toolbar,
            width=64,
            height=34,
            justify="center",
            border_color=UITheme.BORDER,
            fg_color=UITheme.PANEL_ALT,
        )
        self.thread_entry.insert(0, str(settings.DEFAULT_THREAD_COUNT))
        self.thread_entry.bind("<FocusOut>", self._on_thread_count_changed)
        self.thread_entry.bind("<Return>", self._on_thread_count_changed)
        self.thread_entry.grid(row=0, column=5, padx=(0, 12))

        ctk.CTkLabel(
            toolbar,
            text="Lấy token",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        ).grid(row=0, column=6, padx=(0, 6))

        self.token_limit_entry = ctk.CTkEntry(
            toolbar,
            width=64,
            height=34,
            justify="center",
            placeholder_text="0 = tất cả",
            border_color=UITheme.BORDER,
            fg_color=UITheme.PANEL_ALT,
        )
        self.token_limit_entry.insert(0, "0")
        self.token_limit_entry.grid(row=0, column=7, padx=(0, 12))

        actions = ctk.CTkFrame(toolbar, fg_color="transparent")
        actions.grid(row=0, column=9, sticky="e")

        self.btn_check_cookies = ctk.CTkButton(
            actions,
            text="Check all cookie",
            width=128,
            height=34,
            fg_color=UITheme.ACCENT,
            hover_color=UITheme.ACCENT_HOVER,
            command=self._on_check_all_cookies,
        )
        self.btn_check_cookies.pack(side="left", padx=(0, 8))

        self.btn_close_chrome = ctk.CTkButton(
            actions,
            text="Đóng Chrome",
            width=108,
            height=34,
            fg_color=UITheme.NEUTRAL,
            hover_color=UITheme.NEUTRAL_HOVER,
            command=self._on_close_chrome,
        )
        self.btn_close_chrome.pack(side="left", padx=(0, 12))

        self.btn_start = ctk.CTkButton(
            actions,
            text="Start",
            width=96,
            height=34,
            fg_color=UITheme.SUCCESS,
            hover_color=UITheme.SUCCESS_HOVER,
            font=ctk.CTkFont(weight="bold"),
            command=self._on_start,
        )
        self.btn_start.pack(side="left", padx=(0, 8))

        self.btn_pause = ctk.CTkButton(
            actions,
            text="Pause",
            width=96,
            height=34,
            fg_color=UITheme.WARNING,
            hover_color=UITheme.WARNING_HOVER,
            command=self._on_pause,
        )
        self.btn_pause.pack(side="left", padx=(0, 8))

        self.btn_stop = ctk.CTkButton(
            actions,
            text="Stop",
            width=96,
            height=34,
            fg_color=UITheme.DANGER,
            hover_color=UITheme.DANGER_HOVER,
            command=self._on_stop,
        )
        self.btn_stop.pack(side="left")

    def _build_message_panel(self, parent: ctk.CTkFrame, column: int) -> None:
        panel = ctk.CTkFrame(
            parent,
            fg_color=UITheme.PANEL,
            corner_radius=12,
            border_width=1,
            border_color=UITheme.BORDER,
        )
        panel.grid(row=0, column=column, padx=8, pady=4, sticky="new")

        head = ctk.CTkFrame(panel, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(6, 2))
        ctk.CTkLabel(
            head,
            text="3 · Nhắn tin tới Page",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=UITheme.TEXT,
            anchor="w",
        ).pack(side="left")
        self.switch_send_message = ctk.CTkSwitch(
            head,
            text="Bật",
            width=70,
            font=ctk.CTkFont(size=12),
            progress_color=UITheme.ACCENT,
            command=self._on_toggle_message,
        )
        if settings.SEND_MESSAGE_AFTER_LOGIN:
            self.switch_send_message.select()
        self.switch_send_message.pack(side="right")

        body = ctk.CTkFrame(panel, fg_color="transparent")
        body.pack(fill="x", padx=12, pady=(0, 8))
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)
        self._message_body = body

        ctk.CTkLabel(
            body,
            text="Page ID · 1 cột = 1 TK  (hoặc mỗi dòng = 1 TK)",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).grid(row=0, column=0, columnspan=2, sticky="w")

        self.page_id_entry = ctk.CTkTextbox(
            body,
            height=52,
            font=ctk.CTkFont(family="Consolas", size=12),
            border_color=UITheme.BORDER,
            fg_color=UITheme.PANEL_ALT,
            border_width=1,
            corner_radius=8,
        )
        if settings.DEFAULT_PAGE_ID:
            self.page_id_entry.insert("1.0", settings.DEFAULT_PAGE_ID)
        self.page_id_entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(2, 4))

        ctk.CTkLabel(
            body,
            text="Nội dung · ---",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).grid(row=2, column=0, sticky="w", padx=(0, 4))
        ctk.CTkLabel(
            body,
            text="Đính kèm · mỗi dòng 1 file",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).grid(row=2, column=1, sticky="w", padx=(4, 0))

        self.dm_message_box = ctk.CTkTextbox(
            body,
            height=48,
            font=ctk.CTkFont(size=12),
            fg_color=UITheme.PANEL_ALT,
            border_width=1,
            border_color=UITheme.BORDER,
            corner_radius=8,
        )
        self.dm_message_box.grid(row=3, column=0, sticky="nsew", padx=(0, 4), pady=(2, 4))
        if settings.DEFAULT_DM_MESSAGE:
            self.dm_message_box.insert("1.0", settings.DEFAULT_DM_MESSAGE)

        self.attachment_entry = ctk.CTkTextbox(
            body,
            height=48,
            font=ctk.CTkFont(family="Consolas", size=11),
            border_color=UITheme.BORDER,
            fg_color=UITheme.PANEL_ALT,
            border_width=1,
            corner_radius=8,
        )
        self.attachment_entry.grid(row=3, column=1, sticky="nsew", padx=(4, 0), pady=(2, 4))

        footer = ctk.CTkFrame(body, fg_color="transparent")
        footer.grid(row=4, column=0, columnspan=2, sticky="ew")
        footer.grid_columnconfigure(1, weight=1)

        delay = ctk.CTkFrame(footer, fg_color="transparent")
        delay.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            delay, text="Delay", text_color=UITheme.TEXT_MUTED, font=ctk.CTkFont(size=11)
        ).pack(side="left", padx=(0, 4))
        self.delay_min_entry = ctk.CTkEntry(
            delay,
            width=48,
            height=28,
            justify="center",
            border_color=UITheme.BORDER,
            fg_color=UITheme.PANEL_ALT,
        )
        self.delay_min_entry.insert(0, str(settings.MESSAGE_DELAY_MIN_SECONDS))
        self.delay_min_entry.pack(side="left", padx=(0, 4))
        ctk.CTkLabel(
            delay, text="–", text_color=UITheme.TEXT_MUTED, font=ctk.CTkFont(size=11)
        ).pack(side="left", padx=(0, 4))
        self.delay_max_entry = ctk.CTkEntry(
            delay,
            width=48,
            height=28,
            justify="center",
            border_color=UITheme.BORDER,
            fg_color=UITheme.PANEL_ALT,
        )
        self.delay_max_entry.insert(0, str(settings.MESSAGE_DELAY_MAX_SECONDS))
        self.delay_max_entry.pack(side="left", padx=(0, 4))
        ctk.CTkLabel(
            delay, text="s", text_color=UITheme.TEXT_MUTED, font=ctk.CTkFont(size=11)
        ).pack(side="left")

        btns = ctk.CTkFrame(footer, fg_color="transparent")
        btns.grid(row=0, column=2, sticky="e")
        self.btn_attachment = ctk.CTkButton(
            btns,
            text="Chọn file",
            width=84,
            height=28,
            fg_color=UITheme.NEUTRAL,
            hover_color=UITheme.NEUTRAL_HOVER,
            command=self._on_choose_attachment,
        )
        self.btn_attachment.pack(side="left", padx=(0, 6))
        self.btn_save_templates = ctk.CTkButton(
            btns,
            text="Lưu",
            width=64,
            height=28,
            fg_color=UITheme.SUCCESS,
            hover_color=UITheme.SUCCESS_HOVER,
            command=self._on_save_templates,
        )
        self.btn_save_templates.pack(side="left", padx=(0, 6))
        self.btn_load_templates = ctk.CTkButton(
            btns,
            text="Tải",
            width=64,
            height=28,
            fg_color=UITheme.ACCENT,
            hover_color=UITheme.ACCENT_HOVER,
            command=lambda: self._load_saved_templates(notify=True),
        )
        self.btn_load_templates.pack(side="left")

        # Dữ liệu luôn hiển thị; Bật/Tắt chỉ quyết định có chạy bước này khi Start.

    def _build_profile_panel(self, parent: ctk.CTkFrame, column: int) -> None:
        panel = ctk.CTkFrame(
            parent,
            fg_color=UITheme.PANEL,
            corner_radius=12,
            border_width=1,
            border_color=UITheme.BORDER,
        )
        panel.grid(row=0, column=column, padx=8, pady=4, sticky="new")

        head = ctk.CTkFrame(panel, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(6, 2))
        ctk.CTkLabel(
            head,
            text="2 · Đổi tên & ảnh đại diện",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=UITheme.TEXT,
            anchor="w",
        ).pack(side="left")
        self.switch_update_profile = ctk.CTkSwitch(
            head,
            text="Bật",
            width=70,
            font=ctk.CTkFont(size=12),
            progress_color=UITheme.ACCENT,
            command=self._on_toggle_profile,
        )
        if settings.UPDATE_PROFILE_AFTER_LOGIN:
            self.switch_update_profile.select()
        self.switch_update_profile.pack(side="right")

        body = ctk.CTkFrame(panel, fg_color="transparent")
        body.pack(fill="x", padx=12, pady=(0, 8))
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)
        self._profile_body = body

        ctk.CTkLabel(
            body,
            text="Tên · mỗi dòng 1 tên",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=(0, 4))
        ctk.CTkLabel(
            body,
            text="Ảnh · mỗi dòng 1 file",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=11),
            anchor="w",
        ).grid(row=0, column=1, sticky="w", padx=(4, 0))

        self.profile_name_box = ctk.CTkTextbox(
            body,
            height=88,
            font=ctk.CTkFont(size=12),
            fg_color=UITheme.PANEL_ALT,
            border_width=1,
            border_color=UITheme.BORDER,
            corner_radius=8,
        )
        self.profile_name_box.grid(row=1, column=0, sticky="nsew", padx=(0, 4), pady=(2, 4))

        self.profile_avatar_box = ctk.CTkTextbox(
            body,
            height=88,
            font=ctk.CTkFont(family="Consolas", size=11),
            border_color=UITheme.BORDER,
            fg_color=UITheme.PANEL_ALT,
            border_width=1,
            corner_radius=8,
        )
        self.profile_avatar_box.grid(row=1, column=1, sticky="nsew", padx=(4, 0), pady=(2, 4))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.grid(row=2, column=0, columnspan=2, sticky="ew")
        btns.grid_columnconfigure(0, weight=1)
        self.btn_choose_avatar = ctk.CTkButton(
            btns,
            text="Chọn ảnh",
            width=84,
            height=28,
            fg_color=UITheme.NEUTRAL,
            hover_color=UITheme.NEUTRAL_HOVER,
            command=self._on_choose_avatar,
        )
        self.btn_choose_avatar.grid(row=0, column=1, padx=(0, 6))
        self.btn_save_profile = ctk.CTkButton(
            btns,
            text="Lưu",
            width=64,
            height=28,
            fg_color=UITheme.SUCCESS,
            hover_color=UITheme.SUCCESS_HOVER,
            command=self._on_save_profile_templates,
        )
        self.btn_save_profile.grid(row=0, column=2, padx=(0, 6))
        self.btn_load_profile = ctk.CTkButton(
            btns,
            text="Tải",
            width=64,
            height=28,
            fg_color=UITheme.ACCENT,
            hover_color=UITheme.ACCENT_HOVER,
            command=lambda: self._load_saved_profile_templates(notify=True),
        )
        self.btn_load_profile.grid(row=0, column=3)

        # Dữ liệu luôn hiển thị; Bật/Tắt chỉ quyết định có chạy bước này khi Start.

    def _build_status_table(self) -> None:
        panel = ctk.CTkFrame(
            self,
            fg_color=UITheme.PANEL,
            corner_radius=12,
            border_width=1,
            border_color=UITheme.BORDER,
        )
        panel.grid(row=3, column=0, padx=16, pady=6, sticky="nsew")
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(panel, fg_color="transparent")
        head.grid(row=0, column=0, padx=14, pady=(8, 4), sticky="ew")
        head.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            head,
            text="4 · Trạng thái từng tài khoản",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=UITheme.TEXT,
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.status_chips = ctk.CTkFrame(head, fg_color="transparent")
        self.status_chips.grid(row=0, column=1, sticky="e")
        self.lbl_status_total = self._make_status_chip(
            self.status_chips, "Tổng", "0", UITheme.TEXT_MUTED
        )
        self.lbl_status_ok = self._make_status_chip(
            self.status_chips, "OK", "0", UITheme.SUCCESS
        )
        self.lbl_status_fail = self._make_status_chip(
            self.status_chips, "Lỗi", "0", UITheme.DANGER
        )
        self.lbl_status_run = self._make_status_chip(
            self.status_chips, "Chạy", "0", "#38bdf8"
        )
        self.btn_clear_error_cookies = ctk.CTkButton(
            self.status_chips,
            text="Xóa cookie lỗi",
            width=118,
            height=28,
            font=ctk.CTkFont(size=11),
            fg_color=UITheme.DANGER,
            hover_color=UITheme.DANGER_HOVER,
            command=self._on_clear_error_cookies,
        )
        self.btn_clear_error_cookies.pack(side="left", padx=(10, 0))

        # Header cột
        cols = ctk.CTkFrame(
            panel,
            fg_color=UITheme.TABLE_HEAD,
            corner_radius=8,
            height=30,
        )
        cols.grid(row=1, column=0, padx=14, pady=(0, 4), sticky="ew")
        cols.grid_propagate(False)
        self._configure_status_columns(cols)

        headers = (
            ("#", "center"),
            ("Tài khoản", "w"),
            ("Trạng thái", "center"),
            ("User", "w"),
            ("Lần chạy", "center"),
            ("Chi tiết", "w"),
            ("", "center"),
        )
        for i, (text, anchor) in enumerate(headers):
            ctk.CTkLabel(
                cols,
                text=text,
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=UITheme.TEXT_MUTED,
                anchor=anchor,
            ).grid(row=0, column=i, padx=(10 if i == 0 else 6, 6), sticky="ew")

        self.status_list = ctk.CTkScrollableFrame(
            panel,
            fg_color=UITheme.TABLE_BG,
            corner_radius=8,
            border_width=1,
            border_color=UITheme.BORDER,
            scrollbar_button_color=UITheme.NEUTRAL,
            scrollbar_button_hover_color=UITheme.BORDER,
            height=220,
        )
        self.status_list.grid(row=2, column=0, padx=14, pady=(0, 10), sticky="nsew")
        self.status_list.grid_columnconfigure(0, weight=1)

        self.lbl_status_empty = ctk.CTkLabel(
            self.status_list,
            text="Chưa có tài khoản — Import / Tải TK để bắt đầu",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=12),
            anchor="center",
        )
        self.lbl_status_empty.grid(row=0, column=0, pady=28, sticky="ew")

    def _make_status_chip(
        self, parent: ctk.CTkFrame, label: str, value: str, color: str
    ) -> ctk.CTkLabel:
        chip = ctk.CTkFrame(
            parent,
            fg_color=UITheme.PANEL_ALT,
            corner_radius=8,
            border_width=1,
            border_color=UITheme.BORDER,
        )
        chip.pack(side="left", padx=(8, 0))
        ctk.CTkLabel(
            chip,
            text=label,
            font=ctk.CTkFont(size=10),
            text_color=UITheme.TEXT_MUTED,
        ).pack(side="left", padx=(8, 4), pady=4)
        value_lbl = ctk.CTkLabel(
            chip,
            text=value,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=color,
        )
        value_lbl.pack(side="left", padx=(0, 8), pady=4)
        return value_lbl

    @staticmethod
    def _configure_status_columns(frame: ctk.CTkFrame) -> None:
        frame.grid_columnconfigure(0, weight=0, minsize=44)   # #
        frame.grid_columnconfigure(1, weight=2, minsize=150)  # Tài khoản
        frame.grid_columnconfigure(2, weight=0, minsize=120)  # Trạng thái
        frame.grid_columnconfigure(3, weight=1, minsize=100)  # User
        frame.grid_columnconfigure(4, weight=0, minsize=110)  # Lần chạy
        frame.grid_columnconfigure(5, weight=3, minsize=160)  # Chi tiết
        frame.grid_columnconfigure(6, weight=0, minsize=100)  # Thao tác

    @staticmethod
    def _can_clear_cookie(item: TokenItem) -> bool:
        """Hiện nút Xóa cookie khi lần chạy trước / hiện tại bị lỗi."""
        return item.can_clear_cookie

    def _clear_status_rows(self) -> None:
        for widgets in self._row_map.values():
            widgets["row"].destroy()
        self._row_map.clear()
        if hasattr(self, "lbl_status_empty"):
            self.lbl_status_empty.grid(row=0, column=0, pady=28, sticky="ew")

    def _upsert_status_row(self, item: TokenItem) -> None:
        if hasattr(self, "lbl_status_empty"):
            self.lbl_status_empty.grid_forget()

        values = item.to_row()
        color = STATUS_COLORS.get(item.status, UITheme.TEXT_MUTED)
        can_clear = self._can_clear_cookie(item)
        error_ref = item.effective_error_status or item.status
        detail_color = (
            STATUS_COLORS.get(error_ref, UITheme.TEXT_MUTED)
            if item.can_clear_cookie
            or item.status
            in {
                TokenStatus.FAILED,
                TokenStatus.EXPIRED,
                TokenStatus.INVALID,
                TokenStatus.STOPPED,
            }
            else UITheme.TEXT_MUTED
        )
        existing = self._row_map.get(item.index)

        if existing:
            existing["stt"].configure(text=values[0])
            existing["account"].configure(text=values[1])
            existing["status"].configure(text=f"●  {values[2]}", text_color=color)
            existing["user"].configure(text=values[3])
            existing["last_run"].configure(text=values[4])
            existing["message"].configure(text=values[5], text_color=detail_color)
            self._set_clear_button_visible(existing["btn_clear"], can_clear)
            return

        row_index = len(self._row_map)
        bg = UITheme.TABLE_ROW_ALT if row_index % 2 else UITheme.TABLE_ROW
        row = ctk.CTkFrame(
            self.status_list,
            fg_color=bg,
            corner_radius=6,
        )
        row.grid(row=row_index, column=0, sticky="ew", pady=1, ipady=4)
        self._configure_status_columns(row)

        stt = ctk.CTkLabel(
            row,
            text=values[0],
            font=ctk.CTkFont(size=11),
            text_color=UITheme.TEXT_MUTED,
            anchor="center",
        )
        stt.grid(row=0, column=0, padx=(10, 6), sticky="ew")

        account = ctk.CTkLabel(
            row,
            text=values[1],
            font=ctk.CTkFont(family="Consolas", size=11),
            text_color=UITheme.TEXT,
            anchor="w",
        )
        account.grid(row=0, column=1, padx=6, sticky="ew")

        status = ctk.CTkLabel(
            row,
            text=f"●  {values[2]}",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=color,
            anchor="center",
        )
        status.grid(row=0, column=2, padx=6, sticky="ew")

        user = ctk.CTkLabel(
            row,
            text=values[3],
            font=ctk.CTkFont(size=11),
            text_color=UITheme.TEXT,
            anchor="w",
        )
        user.grid(row=0, column=3, padx=6, sticky="ew")

        last_run = ctk.CTkLabel(
            row,
            text=values[4],
            font=ctk.CTkFont(size=11),
            text_color=UITheme.TEXT_MUTED,
            anchor="center",
        )
        last_run.grid(row=0, column=4, padx=6, sticky="ew")

        message = ctk.CTkLabel(
            row,
            text=values[5],
            font=ctk.CTkFont(size=11),
            text_color=detail_color,
            anchor="w",
        )
        message.grid(row=0, column=5, padx=6, sticky="ew")

        btn_clear = ctk.CTkButton(
            row,
            text="Xóa cookie",
            width=92,
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color=UITheme.DANGER,
            hover_color=UITheme.DANGER_HOVER,
            text_color="#ffffff",
            command=lambda idx=item.index: self._on_clear_cookie(idx),
        )
        self._set_clear_button_visible(btn_clear, can_clear)

        self._row_map[item.index] = {
            "row": row,
            "stt": stt,
            "account": account,
            "status": status,
            "user": user,
            "last_run": last_run,
            "message": message,
            "btn_clear": btn_clear,
        }

    @staticmethod
    def _set_clear_button_visible(button: ctk.CTkButton, visible: bool) -> None:
        if visible:
            button.grid(row=0, column=6, padx=(6, 10), sticky="e")
        else:
            button.grid_forget()

    def _on_clear_cookie(self, index: int) -> None:
        item = next((t for t in self.controller.state.tokens if t.index == index), None)
        label = item.display_account if item else f"#{index}"
        if not messagebox.askyesno(
            "Xóa cookie",
            f"Xóa cookie/profile Chrome của {label}?\n"
            "Credential trong danh sách vẫn giữ — chỉ dọn session cục bộ.",
        ):
            return
        ok, message = self.controller.clear_account_cookies(index)
        if ok:
            messagebox.showinfo("Đã xóa cookie", message)
        else:
            messagebox.showwarning("Không xóa được", message)

    def _on_clear_error_cookies(self) -> None:
        targets = [
            item for item in self.controller.state.tokens if item.can_clear_cookie
        ]
        if not targets:
            messagebox.showinfo(
                "Xóa cookie lỗi",
                "Không có tài khoản lỗi nào cần xóa.",
            )
            return
        if not messagebox.askyesno(
            "Xóa cookie lỗi",
            f"Gỡ {len(targets)} tài khoản lỗi khỏi danh sách và xóa cookie?\n"
            "Danh sách sẽ được làm mới ngay sau đó.",
        ):
            return

        ok_count, fail_count, message = self.controller.clear_error_cookies()
        self._reload_account_list_ui()
        self.append_log(message)

        if fail_count == 0 and ok_count > 0:
            messagebox.showinfo("Đã xóa cookie lỗi", message)
        elif ok_count == 0:
            messagebox.showwarning("Không xóa được", message)
        else:
            messagebox.showwarning("Xóa một phần", message)

    def _reload_account_list_ui(self) -> None:
        """Làm mới textbox + bảng trạng thái theo danh sách / kho hiện tại."""
        remaining = self.controller.state.tokens
        text = "\n".join(item.raw_line for item in remaining if item.raw_line)

        was_disabled = str(self.token_textbox.cget("state")) == "disabled"
        self.token_textbox.configure(state="normal")
        self.token_textbox.delete("1.0", "end")
        if text:
            self.token_textbox.insert("1.0", text)
        if was_disabled:
            self.token_textbox.configure(state="disabled")

        # Nạp lại để đánh số / bảng sạch; giữ metadata từ kho đã cập nhật
        items = self.controller.load_tokens_from_text(text) if text else []
        if not text:
            self.controller.state.tokens = []
        self._refresh_table(items)
        self._update_summary()

    def _build_log_panel(self) -> None:
        panel = ctk.CTkFrame(
            self,
            fg_color=UITheme.PANEL,
            corner_radius=12,
            border_width=1,
            border_color=UITheme.BORDER,
        )
        panel.grid(row=4, column=0, padx=16, pady=6, sticky="ew")
        panel.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(panel, fg_color="transparent")
        head.grid(row=0, column=0, padx=14, pady=(8, 4), sticky="ew")
        ctk.CTkLabel(
            head,
            text="Nhật ký chạy",
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color=UITheme.TEXT,
            anchor="w",
        ).pack(side="left")
        ctk.CTkButton(
            head,
            text="Xóa log",
            width=88,
            height=26,
            fg_color=UITheme.NEUTRAL,
            hover_color=UITheme.NEUTRAL_HOVER,
            command=self._clear_log,
        ).pack(side="right")

        self.log_box = ctk.CTkTextbox(
            panel,
            height=70,
            font=ctk.CTkFont(family="Consolas", size=11),
            fg_color=UITheme.PANEL_ALT,
            border_width=1,
            border_color=UITheme.BORDER,
            corner_radius=8,
        )
        self.log_box.grid(row=1, column=0, padx=14, pady=(0, 10), sticky="ew")
        self.log_box.configure(state="disabled")

    def _build_footer(self) -> None:
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=5, column=0, padx=20, pady=(0, 14), sticky="ew")
        footer.grid_columnconfigure(0, weight=1)

        self.lbl_summary = ctk.CTkLabel(
            footer,
            text="Tổng: 0",
            anchor="w",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=12),
        )
        self.lbl_summary.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            footer,
            text="Pipeline: Login → Đổi hồ sơ → Nhắn Page  ·  Giữ Chrome sau thành công",
            anchor="e",
            text_color=UITheme.TEXT_MUTED,
            font=ctk.CTkFont(size=11),
        ).grid(row=0, column=1, sticky="e")

    def _bind_controller(self) -> None:
        self.controller.bind_ui(
            on_log=self._safe_ui(self.append_log),
            on_status=self._safe_ui(self.update_token_row),
            on_done=self._safe_ui(self._on_done),
        )

    def _safe_ui(self, fn: Callable) -> Callable:
        """Bọc callback để luôn chạy trên main thread Tk."""

        def wrapper(*args, **kwargs):
            self.after(0, lambda: fn(*args, **kwargs))

        return wrapper

    # ----------------------------------------------------------- Actions

    def _on_import(self) -> None:
        path = filedialog.askopenfilename(
            title="Chọn file cookie / token",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            items = self.controller.import_tokens_from_file(path)
            self.token_textbox.delete("1.0", "end")
            self.token_textbox.insert("1.0", "\n".join(i.raw_line for i in items))
            self._refresh_table(items)
        except Exception as exc:
            messagebox.showerror("Lỗi import", str(exc))

    def _on_save_accounts(self) -> None:
        try:
            count = self.controller.save_token_store(
                self.token_textbox.get("1.0", "end")
            )
            items = self.controller.load_tokens_from_text(
                self.token_textbox.get("1.0", "end")
            )
            self._refresh_table(items)
            messagebox.showinfo(
                "Đã lưu tài khoản",
                f"Đã lưu {count} tài khoản và giữ nguyên lịch sử chạy.",
            )
        except ValueError as exc:
            messagebox.showwarning("Không thể lưu", str(exc))
        except Exception as exc:
            messagebox.showerror("Lỗi lưu tài khoản", str(exc))

    def _load_saved_accounts(self, notify: bool = False) -> None:
        text = self.controller.load_saved_token_text()
        if not text:
            if notify:
                messagebox.showwarning("Chưa có tài khoản", "Kho tài khoản đang trống.")
            return
        self.token_textbox.delete("1.0", "end")
        self.token_textbox.insert("1.0", text)
        items = self.controller.load_tokens_from_text(text)
        self._refresh_table(items)
        if notify:
            messagebox.showinfo(
                "Đã tải tài khoản",
                f"Đã tải {len(items)} tài khoản cùng lịch sử chạy.",
            )

    def _on_clear(self) -> None:
        self.token_textbox.delete("1.0", "end")
        self._clear_status_rows()
        self._update_summary()
        self.append_log("Đã xóa danh sách token.")

    def _on_choose_attachment(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Chọn các file mẫu gửi qua Messenger",
            filetypes=[
                ("Tất cả file", "*.*"),
                ("Ảnh", "*.jpg *.jpeg *.png *.gif *.webp"),
                ("Video", "*.mp4 *.mov *.avi *.mkv"),
                ("Tài liệu", "*.pdf *.doc *.docx *.xls *.xlsx *.txt *.zip"),
            ],
        )
        if not paths:
            return
        existing = self.attachment_entry.get("1.0", "end").strip()
        values = [value for value in existing.splitlines() if value.strip()]
        values.extend(str(path) for path in paths)
        values = list(dict.fromkeys(values))
        self.attachment_entry.delete("1.0", "end")
        self.attachment_entry.insert("1.0", "\n".join(values))

    def _on_save_templates(self) -> None:
        try:
            self.controller.save_message_templates(
                self.dm_message_box.get("1.0", "end"),
                self.attachment_entry.get("1.0", "end"),
                self.delay_min_entry.get().strip(),
                self.delay_max_entry.get().strip(),
            )
            messagebox.showinfo(
                "Đã lưu mẫu",
                "Đã lưu thư viện nội dung, file đính kèm và Delay.",
            )
        except ValueError as exc:
            messagebox.showwarning("Không thể lưu mẫu", str(exc))
        except Exception as exc:
            messagebox.showerror("Lỗi lưu mẫu", str(exc))

    def _on_choose_avatar(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Chọn các ảnh đại diện",
            filetypes=[
                ("Ảnh", "*.jpg *.jpeg *.png *.gif *.webp"),
                ("Tất cả file", "*.*"),
            ],
        )
        if not paths:
            return
        existing = self.profile_avatar_box.get("1.0", "end").strip()
        values = [value for value in existing.splitlines() if value.strip()]
        values.extend(str(path) for path in paths)
        values = list(dict.fromkeys(values))
        self.profile_avatar_box.delete("1.0", "end")
        self.profile_avatar_box.insert("1.0", "\n".join(values))

    def _on_save_profile_templates(self) -> None:
        try:
            self.controller.save_profile_templates(
                self.profile_name_box.get("1.0", "end"),
                self.profile_avatar_box.get("1.0", "end"),
            )
            messagebox.showinfo(
                "Đã lưu mẫu",
                "Đã lưu danh sách tên và ảnh đại diện.",
            )
        except ValueError as exc:
            messagebox.showwarning("Không thể lưu mẫu", str(exc))
        except Exception as exc:
            messagebox.showerror("Lỗi lưu mẫu", str(exc))

    def _load_saved_profile_templates(self, notify: bool = False) -> None:
        names_text, avatars_text = self.controller.load_profile_templates()
        if not names_text and not avatars_text:
            if notify:
                messagebox.showwarning("Chưa có mẫu", "Chưa có mẫu tên/ảnh đã lưu.")
            return
        self.profile_name_box.delete("1.0", "end")
        self.profile_name_box.insert("1.0", names_text)
        self.profile_avatar_box.delete("1.0", "end")
        self.profile_avatar_box.insert("1.0", avatars_text)
        if notify:
            messagebox.showinfo("Đã tải mẫu", "Đã tải danh sách tên/ảnh đã lưu.")

    def _load_saved_templates(self, notify: bool = False) -> None:
        (
            message_text,
            attachment_text,
            delay_min,
            delay_max,
        ) = self.controller.load_message_templates()
        if not message_text and not attachment_text:
            if notify:
                messagebox.showwarning("Chưa có mẫu", "Chưa có thư viện mẫu đã lưu.")
            return
        self.dm_message_box.delete("1.0", "end")
        self.dm_message_box.insert("1.0", message_text)
        self.attachment_entry.delete("1.0", "end")
        self.attachment_entry.insert("1.0", attachment_text)
        self.delay_min_entry.delete(0, "end")
        self.delay_min_entry.insert(0, f"{delay_min:g}")
        self.delay_max_entry.delete(0, "end")
        self.delay_max_entry.insert(0, f"{delay_max:g}")
        if notify:
            messagebox.showinfo(
                "Đã tải mẫu",
                "Đã tải thư viện mẫu và Delay đã lưu.",
            )

    def _on_start(self) -> None:
        text = self.token_textbox.get("1.0", "end")
        threads = self.thread_entry.get().strip()
        page_id = self.page_id_entry.get("1.0", "end").strip()
        dm_message = self.dm_message_box.get("1.0", "end").strip()
        attachment_path = self.attachment_entry.get("1.0", "end").strip()
        token_limit = self.token_limit_entry.get().strip() or "0"
        profile_names = self.profile_name_box.get("1.0", "end").strip()
        profile_avatars = self.profile_avatar_box.get("1.0", "end").strip()
        try:
            items = self.controller.start(
                text,
                int(threads),
                page_id,
                dm_message,
                attachment_path,
                int(token_limit),
                profile_names,
                profile_avatars,
                enable_update_profile=bool(self.switch_update_profile.get()),
                enable_send_message=bool(self.switch_send_message.get()),
                message_delay_min=self.delay_min_entry.get().strip(),
                message_delay_max=self.delay_max_entry.get().strip(),
            )
            self._refresh_table(items)
            self._set_controls_running()
            self._save_ui_prefs()
            self._set_mode_label(AppMode.RUNNING)
        except ValueError as exc:
            messagebox.showwarning("Thiếu thông tin", str(exc))
        except Exception as exc:
            messagebox.showerror("Lỗi Start", str(exc))

    def _on_check_all_cookies(self) -> None:
        text = self.token_textbox.get("1.0", "end")
        threads = self.thread_entry.get().strip()
        token_limit = self.token_limit_entry.get().strip() or "0"
        try:
            items = self.controller.check_all_cookies(
                text,
                int(threads),
                int(token_limit),
            )
            self._refresh_table(items)
            self._set_controls_running()
            self._set_mode_label(AppMode.RUNNING)
        except ValueError as exc:
            messagebox.showwarning("Thiếu thông tin", str(exc))
        except Exception as exc:
            messagebox.showerror("Lỗi Check cookie", str(exc))

    def _on_close_chrome(self) -> None:
        if self.controller.worker.is_running:
            messagebox.showwarning(
                "Đang chạy",
                "Hãy Stop trước khi đóng toàn bộ Chrome.",
            )
            return
        closed = self.controller.close_all_chrome()
        if closed:
            messagebox.showinfo(
                "Đóng Chrome",
                f"Đã đóng {closed} cửa sổ Chrome.",
            )
        else:
            messagebox.showinfo(
                "Đóng Chrome",
                "Không có cửa sổ Chrome nào đang mở.",
            )

    def _on_pause(self) -> None:
        mode = self.controller.pause_or_resume()
        self._set_mode_label(mode)
        if mode == AppMode.PAUSED:
            self.btn_pause.configure(text="Resume")
        elif mode == AppMode.RUNNING:
            self.btn_pause.configure(text="Pause")

    def _on_stop(self) -> None:
        self.controller.stop()
        self._set_mode_label(AppMode.STOPPING)
        self.btn_stop.configure(state="disabled")

    def _on_done(self) -> None:
        self._set_controls_idle()
        self._set_mode_label(AppMode.IDLE)
        self._update_summary()
        summary = self.controller.get_summary()
        ok = summary.get(TokenStatus.SUCCESS.value, 0)
        expired = summary.get(TokenStatus.EXPIRED.value, 0)
        total = sum(summary.values())
        if self.controller.worker.job_kind == "check_cookies":
            messagebox.showinfo(
                "Hoàn tất kiểm tra cookie",
                f"Đã kiểm tra {total} tài khoản.\n"
                f"Còn sống: {ok} · Hết hạn/lỗi: {expired}.\n"
                "Chrome vẫn giữ mở — bấm «Đóng Chrome» khi xong.",
            )
            return
        messagebox.showinfo(
            "Hoàn tất",
            f"Đã xử lý xong {total} tài khoản ({ok} thành công).\n"
            "Pipeline: Login → Đổi tên/ảnh → Nhắn Page (theo cấu hình).",
        )

    def _on_close(self) -> None:
        if self.controller.worker.is_running:
            if not messagebox.askyesno("Thoát", "Đang chạy — Stop và thoát?"):
                return
            self.controller.stop()
        self._save_ui_prefs()
        self.destroy()

    # ----------------------------------------------------------- UI helpers

    def _set_controls_idle(self) -> None:
        self.btn_start.configure(state="normal")
        self.btn_check_cookies.configure(state="normal")
        self.btn_close_chrome.configure(state="normal")
        self.btn_pause.configure(state="disabled", text="Pause")
        self.btn_stop.configure(state="disabled")
        self.btn_import.configure(state="normal")
        self.btn_save_accounts.configure(state="normal")
        self.btn_load_accounts.configure(state="normal")
        self.btn_clear.configure(state="normal")
        self.btn_clear_error_cookies.configure(state="normal")
        self.thread_entry.configure(state="normal")
        self.token_limit_entry.configure(state="normal")
        self.token_textbox.configure(state="normal")
        self.switch_update_profile.configure(state="normal")
        self.switch_send_message.configure(state="normal")
        # Phần 2/3 luôn xem/sửa được khi idle — kể cả đang Tắt
        self._set_profile_inputs_enabled(True)
        self._set_message_inputs_enabled(True)

    def _set_controls_running(self) -> None:
        self.btn_start.configure(state="disabled")
        self.btn_check_cookies.configure(state="disabled")
        self.btn_close_chrome.configure(state="disabled")
        self.btn_pause.configure(state="normal", text="Pause")
        self.btn_stop.configure(state="normal")
        self.btn_import.configure(state="disabled")
        self.btn_save_accounts.configure(state="disabled")
        self.btn_load_accounts.configure(state="disabled")
        self.btn_clear.configure(state="disabled")
        self.btn_clear_error_cookies.configure(state="disabled")
        self.thread_entry.configure(state="disabled")
        self.token_limit_entry.configure(state="disabled")
        self.token_textbox.configure(state="disabled")
        self.switch_update_profile.configure(state="disabled")
        self.switch_send_message.configure(state="disabled")
        self._set_profile_inputs_enabled(False)
        self._set_message_inputs_enabled(False)

    def _restore_ui_prefs(self) -> None:
        """Khôi phục công tắc Bật/Tắt và số luồng từ lần chạy trước."""
        prefs = self.controller.load_ui_prefs()
        profile_on = bool(prefs.get("enable_update_profile", True))
        message_on = bool(prefs.get("enable_send_message", True))
        threads = int(prefs.get("thread_count", settings.DEFAULT_THREAD_COUNT))
        self._apply_switch(self.switch_update_profile, profile_on)
        self._apply_switch(self.switch_send_message, message_on)
        self.thread_entry.delete(0, "end")
        self.thread_entry.insert(0, str(threads))

    @staticmethod
    def _apply_switch(switch: ctk.CTkSwitch, enabled: bool) -> None:
        if enabled:
            switch.select()
        else:
            switch.deselect()
        switch.configure(text="Bật" if enabled else "Tắt")

    def _parse_thread_count(self) -> int:
        raw = self.thread_entry.get().strip()
        try:
            value = int(raw)
        except ValueError:
            value = settings.DEFAULT_THREAD_COUNT
        return max(1, min(value, settings.MAX_THREAD_COUNT))

    def _on_thread_count_changed(self, _event=None) -> None:
        threads = self._parse_thread_count()
        current = self.thread_entry.get().strip()
        if current != str(threads):
            self.thread_entry.delete(0, "end")
            self.thread_entry.insert(0, str(threads))
        self._save_ui_prefs()

    def _save_ui_prefs(self) -> None:
        self.controller.save_ui_prefs(
            enable_update_profile=bool(self.switch_update_profile.get()),
            enable_send_message=bool(self.switch_send_message.get()),
            thread_count=self._parse_thread_count(),
        )

    def _on_toggle_profile(self) -> None:
        enabled = bool(self.switch_update_profile.get())
        self.switch_update_profile.configure(text="Bật" if enabled else "Tắt")
        self._save_ui_prefs()

    def _on_toggle_message(self) -> None:
        enabled = bool(self.switch_send_message.get())
        self.switch_send_message.configure(text="Bật" if enabled else "Tắt")
        self._save_ui_prefs()

    def _set_profile_inputs_enabled(self, enabled: bool) -> None:
        """Khóa/mở ô nhập phần 2 — không phụ thuộc Bật/Tắt (để vẫn xem dữ liệu đã lưu)."""
        state = "normal" if enabled else "disabled"
        self.profile_name_box.configure(state=state)
        self.profile_avatar_box.configure(state=state)
        self.btn_choose_avatar.configure(state=state)
        self.btn_save_profile.configure(state=state)
        self.btn_load_profile.configure(state=state)

    def _set_message_inputs_enabled(self, enabled: bool) -> None:
        """Khóa/mở ô nhập phần 3 — không phụ thuộc Bật/Tắt (để vẫn xem dữ liệu đã lưu)."""
        state = "normal" if enabled else "disabled"
        self.page_id_entry.configure(state=state)
        self.dm_message_box.configure(state=state)
        self.attachment_entry.configure(state=state)
        self.btn_attachment.configure(state=state)
        self.btn_save_templates.configure(state=state)
        self.btn_load_templates.configure(state=state)
        self.delay_min_entry.configure(state=state)
        self.delay_max_entry.configure(state=state)

    def _set_mode_label(self, mode: AppMode) -> None:
        mapping = {
            AppMode.IDLE: ("●  Nhàn rỗi", UITheme.TEXT_MUTED),
            AppMode.RUNNING: ("●  Đang chạy", UITheme.SUCCESS),
            AppMode.PAUSED: ("●  Tạm dừng", UITheme.WARNING),
            AppMode.STOPPING: ("●  Đang dừng…", "#f59e0b"),
        }
        text, color = mapping.get(mode, ("●  ?", UITheme.TEXT_MUTED))
        self.lbl_mode.configure(text=text, text_color=color)

    def _refresh_table(self, items: list[TokenItem]) -> None:
        self._clear_status_rows()
        for item in items:
            self._upsert_status_row(item)
        self._update_summary()

    def update_token_row(self, item: TokenItem) -> None:
        self._upsert_status_row(item)
        self._update_summary()

    def _update_summary(self) -> None:
        summary = self.controller.get_summary()
        total = sum(summary.values())
        ok = summary.get(TokenStatus.SUCCESS.value, 0)
        fail = (
            summary.get(TokenStatus.FAILED.value, 0)
            + summary.get(TokenStatus.EXPIRED.value, 0)
            + summary.get(TokenStatus.INVALID.value, 0)
        )
        running = (
            summary.get(TokenStatus.RUNNING.value, 0)
            + summary.get(TokenStatus.PAUSED.value, 0)
        )

        self.lbl_status_total.configure(text=str(total))
        self.lbl_status_ok.configure(text=str(ok))
        self.lbl_status_fail.configure(text=str(fail))
        self.lbl_status_run.configure(text=str(running))

        if not summary:
            self.lbl_summary.configure(text="Tổng: 0")
            return
        parts = [f"{k}: {v}" for k, v in summary.items()]
        self.lbl_summary.configure(text=f"Tổng: {total}    " + "  ·  ".join(parts))

    def append_log(self, line: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
