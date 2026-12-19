#!/usr/bin/env python3
"""
离线翻译器 - 支持截图自动翻译
Offline Translator with Screenshot Auto-Translation

功能:
  1. 离线文本翻译（基于 Argos Translate）
  2. 截图区域选择 + OCR 文字提取
  3. 截图自动翻译
  4. 翻译历史记录

依赖安装:
  pip install argostranslate pillow pytesseract

Tesseract OCR 需单独安装:
  Windows: https://github.com/UB-Mannheim/tesseract/wiki
  macOS:   brew install tesseract
  Linux:   sudo apt install tesseract-ocr
"""

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext, filedialog
import threading
import os
import sys
import json
import time
from pathlib import Path
from datetime import datetime
import traceback

# ── 可选导入（带友好报错） ──────────────────────────────────────────
try:
    from PIL import Image, ImageGrab, ImageTk
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

try:
    import pytesseract
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False

try:
    import argostranslate.package
    import argostranslate.translate
    ARGOS_AVAILABLE = True

    # Monkey-patch: 替换 Stanza 分句器为简易正则分句（避免 HuggingFace 下载超时）
    import argostranslate.sbd as _sbd
    import re as _re
    _original_stanza_split = _sbd.StanzaSentencizer.split_sentences
    def _patched_split(self, text):
        try:
            return _original_stanza_split(self, text)
        except Exception:
            if not text or not text.strip():
                return [text] if text else []
            text = text.strip()
            parts = _re.split(r'(?<=[.!?])\s+', text)
            result = []
            for part in parts:
                sub = _re.split(r'(?<=[。！？])', part)
                result.extend([s for s in sub if s.strip()])
            final = []
            for s in result:
                lines = s.split('\n')
                final.extend([l.strip() for l in lines if l.strip()])
            return final if final else [text]
    _sbd.StanzaSentencizer.split_sentences = _patched_split

except ImportError:
    ARGOS_AVAILABLE = False


# ══════════════════════════════════════════════════════════════════════
# 配置管理
# ══════════════════════════════════════════════════════════════════════
CONFIG_DIR = Path.home() / ".offline_translator"
CONFIG_FILE = CONFIG_DIR / "config.json"
HISTORY_FILE = CONFIG_DIR / "history.json"

# 语言代码 → 显示名称（Argos Translate 语言代码）
LANG_MAP = {
    "zh": "中文 (Chinese)",
    "en": "English (英语)",
    "ja": "日本語 (Japanese)",
    "ko": "한국어 (Korean)",
    "fr": "Français (French)",
    "de": "Deutsch (German)",
    "es": "Español (Spanish)",
    "ru": "Русский (Russian)",
    "pt": "Português (Portuguese)",
    "it": "Italiano (Italian)",
    "ar": "العربية (Arabic)",
    "th": "ไทย (Thai)",
    "vi": "Tiếng Việt (Vietnamese)",
    "id": "Bahasa Indonesia",
    "tr": "Türkçe (Turkish)",
    "nl": "Nederlands (Dutch)",
    "pl": "Polski (Polish)",
    "uk": "Українська (Ukrainian)",
}

# 语言代码 → OCR 语言代码（Tesseract）
OCR_LANG_MAP = {
    "zh": "chi_sim+chi_tra",
    "en": "eng",
    "ja": "jpn",
    "ko": "kor",
    "fr": "fra",
    "de": "deu",
    "es": "spa",
    "ru": "rus",
    "pt": "por",
    "it": "ita",
    "ar": "ara",
    "th": "tha",
    "vi": "vie",
}


class Config:
    """配置管理器"""
    def __init__(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self.data = self._load()

    def _load(self):
        defaults = {
            "source_lang": "en",
            "target_lang": "zh",
            "tesseract_path": "C:\\Program Files\\Tesseract-OCR\\tesseract.exe",
            "theme": "light",
            "auto_copy_result": False,
            "history_limit": 100,
        }
        if CONFIG_FILE.exists():
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                defaults.update(loaded)
            except Exception:
                pass
        return defaults

    def save(self):
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, ensure_ascii=False)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.save()


# ══════════════════════════════════════════════════════════════════════
# 翻译引擎
# ══════════════════════════════════════════════════════════════════════
class TranslationEngine:
    """离线翻译引擎（基于 Argos Translate）"""

    def __init__(self, status_callback=None):
        self.status = status_callback or (lambda msg: None)
        self.available_pairs = []
        self._trans_cache = {}
        self._init_argos()

    def _init_argos(self):
        """初始化 Argos Translate"""
        if not ARGOS_AVAILABLE:
            self.status("⚠ argostranslate 未安装，请运行: pip install argostranslate")
            return

        # 检查已安装的语言包
        try:
            self.available_pairs = argostranslate.translate.get_installed_languages(); self._ic = None
            if self.available_pairs:
                self.status(f"✅ 翻译引擎就绪（{len(self.available_pairs)} 种语言可用）")
            else:
                self.status("⚠ 尚未下载语言包，请在设置中下载")
        except Exception as e:
            self.status(f"⚠ 翻译引擎初始化失败: {e}")

    def preload(self, source_code, target_code):
        """预加载语言对模型到缓存（后台调用，加速首次翻译）"""
        try:
            installed = getattr(self, "_ic", None) or argostranslate.translate.get_installed_languages()
            self._ic = installed
            from_lang = to_lang = None
            for lang in installed:
                if lang.code == source_code:
                    from_lang = lang
                if lang.code == target_code:
                    to_lang = lang
            if from_lang and to_lang:
                key = (source_code, target_code)
                self._trans_cache[key] = from_lang.get_translation(to_lang)
                self.status(f"preloaded {source_code}-{target_code}")
                return True
        except Exception:
            pass
        return False

    def get_available_languages(self):
        """返回已安装的语言代码列表"""
        if not ARGOS_AVAILABLE:
            return []
        try:
            langs = argostranslate.translate.get_installed_languages()
            return [(l.code, getattr(l, 'name', l.code)) for l in langs]
        except Exception:
            return []

    def download_language_pair(self, source_code: str, target_code: str):
        """下载语言对模型"""
        if not ARGOS_AVAILABLE:
            raise RuntimeError("argostranslate 未安装")

        self.status(f"正在下载语言包 {source_code} → {target_code} ...")

        # 更新包索引
        argostranslate.package.update_package_index()
        available_packages = argostranslate.package.get_available_packages()
        pass
        # 查找匹配的包
        package_to_install = None
        for pkg in available_packages:
            if pkg.from_code == source_code and pkg.to_code == target_code:
                package_to_install = pkg
                break

        if package_to_install is None:
            raise RuntimeError(
                f"未找到 {source_code} → {target_code} 的语言包\n"
                f"请确认 Argos Translate 支持该语言对"
            )

        # 下载并安装
        download_path = package_to_install.download()
        argostranslate.package.install_from_path(download_path)
        self.status(f"✅ 语言包安装完成: {source_code} → {target_code}")

        # 刷新可用语言
        self.available_pairs = argostranslate.translate.get_installed_languages(); self._ic = None

    def translate(self, text: str, source_code: str, target_code: str) -> str:
        """执行翻译（同步，请在子线程中调用）"""
        if not ARGOS_AVAILABLE:
            raise RuntimeError("argostranslate 未安装")

        if not text or not text.strip():
            return ""

        # 获取语言对象(缓存)
        installed = getattr(self, "_ic", None) or argostranslate.translate.get_installed_languages()
        self._ic = installed
        from_lang = None
        to_lang = None

        for lang in installed:
            if lang.code == source_code:
                from_lang = lang
            if lang.code == target_code:
                to_lang = lang

        if from_lang is None:
            raise RuntimeError(f"源语言 '{source_code}' 未安装，请先下载语言包")
        if to_lang is None:
            raise RuntimeError(f"目标语言 '{target_code}' 未安装，请先下载语言包")

        # 获取翻译
        cache_key = (source_code, target_code)
        if cache_key not in self._trans_cache:
            self._trans_cache[cache_key] = from_lang.get_translation(to_lang)
        translation_obj = self._trans_cache[cache_key]
        result = translation_obj.translate(text)
        return result


# ══════════════════════════════════════════════════════════════════════
# OCR 引擎
# ══════════════════════════════════════════════════════════════════════
class OCREngine:
    """OCR 文字提取引擎"""

    def __init__(self, status_callback=None):
        self.status = status_callback or (lambda msg: None)
        self._check_tesseract()

    def _check_tesseract(self):
        if not TESSERACT_AVAILABLE:
            self.status("⚠ pytesseract 未安装，请运行: pip install pytesseract")
            return False

        # 尝试查找 Tesseract
        try:
            version = pytesseract.get_tesseract_version()
            self.status(f"✅ OCR 引擎就绪（Tesseract {version}）")
            return True
        except pytesseract.TesseractNotFoundError:
            self.status("⚠ 未找到 Tesseract OCR，请在设置中指定路径")
            return False
        except Exception as e:
            self.status(f"⚠ OCR 检查失败: {e}")
            return False

    def set_tesseract_path(self, path: str):
        """设置 Tesseract 可执行文件路径"""
        if path and os.path.exists(path):
            pytesseract.pytesseract.tesseract_cmd = path
            self.status(f"✅ Tesseract 路径已设置: {path}")
            return True
        return False

    def extract_text(self, image: Image.Image, lang_codes: str = "eng+chi_sim") -> str:
        """从图片中提取文字"""
        if not TESSERACT_AVAILABLE:
            raise RuntimeError("pytesseract 未安装")

        try:
            text = pytesseract.image_to_string(image, lang=lang_codes)
            return text.strip()
        except pytesseract.TesseractNotFoundError:
            raise RuntimeError(
                "Tesseract OCR 未找到。\n"
                "Windows: 从 https://github.com/UB-Mannheim/tesseract/wiki 下载安装\n"
                "macOS: brew install tesseract\n"
                "Linux: sudo apt install tesseract-ocr"
            )


# ══════════════════════════════════════════════════════════════════════
# 截图区域选择器
# ══════════════════════════════════════════════════════════════════════
class ScreenshotOverlay:
    """
    全屏半透明遮罩，允许用户拖拽选择截图区域。
    使用方式:
        overlay = ScreenshotOverlay(master)
        master.withdraw()          # 隐藏主窗口
        region = overlay.run()     # 阻塞等待用户选择
        master.deiconify()         # 恢复主窗口
    """

    def __init__(self, master):
        self.master = master
        self.region = None  # (x1, y1, x2, y2)

        self.top = tk.Toplevel(master)
        self.top.attributes("-fullscreen", True)
        self.top.attributes("-topmost", True)
        self.top.attributes("-alpha", 0.35)
        self.top.configure(bg="black")
        # 移除窗口装饰
        self.top.overrideredirect(True)

        # 用 Canvas 画选择框
        self.canvas = tk.Canvas(
            self.top, bg="black", highlightthickness=0,
            cursor="cross"
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)

        # 绑定鼠标事件
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)

        # 绑定键盘
        self.top.bind("<Escape>", self._on_cancel)
        self.top.bind("<Return>", self._confirm)

        self.start_x = None
        self.start_y = None
        self.rect_id = None

        # 提示文字
        self.canvas.create_text(
            self.top.winfo_screenwidth() // 2,
            40,
            text="🖱 拖拽选择翻译区域 ｜ ESC 取消 ｜ Enter 确认",
            fill="white",
            font=("Microsoft YaHei", 14, "bold"),
            anchor="center",
            tags="hint",
        )

        self._running = False

    def _on_press(self, event):
        self.start_x = event.x
        self.start_y = event.y
        if self.rect_id:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y,
            outline="#00FF00", width=2, dash=(5, 3),
        )

    def _on_drag(self, event):
        if self.rect_id and self.start_x is not None:
            self.canvas.coords(
                self.rect_id,
                self.start_x, self.start_y, event.x, event.y,
            )

    def _on_release(self, event):
        if self.start_x is None:
            return
        x1, y1 = min(self.start_x, event.x), min(self.start_y, event.y)
        x2, y2 = max(self.start_x, event.x), max(self.start_y, event.y)

        if x2 - x1 < 10 or y2 - y1 < 10:
            messagebox.showinfo("提示", "选择区域太小，请重新选择", parent=self.top)
            return

        self.region = (x1, y1, x2, y2)
        self._close()

    def _on_cancel(self, event=None):
        self.region = None
        self._close()

    def _confirm(self, event=None):
        if self.rect_id:
            coords = self.canvas.coords(self.rect_id)
            if len(coords) == 4 and (coords[2] - coords[0] > 10):
                self.region = tuple(coords)
        self._close()

    def _close(self):
        self.top.destroy()
        self._running = False

    def run(self):
        """阻塞运行，返回 (x1, y1, x2, y2) 或 None"""
        self._running = True
        self.top.focus_force()
        self.top.grab_set()
        self.master.wait_window(self.top)
        return self.region


# ══════════════════════════════════════════════════════════════════════
# 翻译历史
# ══════════════════════════════════════════════════════════════════════
class TranslationHistory:
    def __init__(self, limit=100):
        self.limit = limit
        self.entries = self._load()

    def _load(self):
        if HISTORY_FILE.exists():
            try:
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return []

    def _save(self):
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(self.entries, f, indent=2, ensure_ascii=False)

    def add(self, source_text, translated_text, source_lang, target_lang, mode="text"):
        entry = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source_text": source_text[:500],
            "translated_text": translated_text[:500],
            "source_lang": source_lang,
            "target_lang": target_lang,
            "mode": mode,
        }
        self.entries.insert(0, entry)
        if len(self.entries) > self.limit:
            self.entries = self.entries[: self.limit]
        self._save()

    def clear(self):
        self.entries = []
        self._save()

    def get_all(self):
        return self.entries


# ══════════════════════════════════════════════════════════════════════
# 设置对话框
# ══════════════════════════════════════════════════════════════════════
class SettingsDialog(tk.Toplevel):
    def __init__(self, master, config, on_download_lang=None):
        super().__init__(master)
        self.config = config
        self.on_download_lang = on_download_lang
        self.title("设置")
        self.geometry("520x480")
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        self._build_ui()

    def _build_ui(self):
        notebook = ttk.Notebook(self)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # ── 通用设置 ──
        gen_frame = ttk.Frame(notebook)
        notebook.add(gen_frame, text="通用")

        ttk.Label(gen_frame, text="Tesseract OCR 路径:", font=("", 10)).pack(
            anchor=tk.W, pady=(15, 5), padx=10
        )
        tesseract_frame = ttk.Frame(gen_frame)
        tesseract_frame.pack(fill=tk.X, padx=10)
        self.tesseract_var = tk.StringVar(
            value=self.config.get("tesseract_path", "")
        )
        ttk.Entry(tesseract_frame, textvariable=self.tesseract_var, width=40).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(
            tesseract_frame, text="浏览...", command=self._browse_tesseract
        ).pack(side=tk.LEFT, padx=(5, 0))

        # 常见路径提示
        ttk.Label(
            gen_frame,
            text="💡 Windows 常见路径: C:\\Program Files\\Tesseract-OCR\\tesseract.exe",
            foreground="gray",
            font=("", 9),
        ).pack(anchor=tk.W, padx=10, pady=(3, 10))

        self.auto_copy_var = tk.BooleanVar(
            value=self.config.get("auto_copy_result", False)
        )
        ttk.Checkbutton(
            gen_frame, text="翻译后自动复制结果到剪贴板", variable=self.auto_copy_var
        ).pack(anchor=tk.W, padx=10, pady=5)

        # ── 语言包管理 ──
        lang_frame = ttk.Frame(notebook)
        notebook.add(lang_frame, text="语言包")

        ttk.Label(
            lang_frame,
            text="下载翻译语言对（需要网络连接，下载后即可离线使用）",
            font=("", 10),
        ).pack(pady=(15, 10), padx=10)

        # 语言对选择
        select_frame = ttk.Frame(lang_frame)
        select_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(select_frame, text="源语言:").pack(side=tk.LEFT)
        self.dl_src_var = tk.StringVar(value="en")
        src_cb = ttk.Combobox(
            select_frame, textvariable=self.dl_src_var,
            values=[f"  {c} - {n}" for c, n in LANG_MAP.items()], width=8, state="readonly"
        )
        src_cb.pack(side=tk.LEFT, padx=5)

        ttk.Label(select_frame, text="→ 目标语言:").pack(side=tk.LEFT)
        self.dl_tgt_var = tk.StringVar(value="zh")
        tgt_cb = ttk.Combobox(
            select_frame, textvariable=self.dl_tgt_var,
            values=[f"  {c} - {n}" for c, n in LANG_MAP.items()], width=8, state="readonly"
        )
        tgt_cb.pack(side=tk.LEFT, padx=5)

        ttk.Button(
            select_frame, text="下载语言包", command=self._download_pair
        ).pack(side=tk.LEFT, padx=(10, 0))

        # 常用快捷下载
        ttk.Label(lang_frame, text="常用语言对（一键下载）:", font=("", 10)).pack(
            pady=(15, 5), padx=10
        )

        quick_frame = ttk.Frame(lang_frame)
        quick_frame.pack(padx=10)

        quick_pairs = [
            ("英文 → 中文", "en", "zh"),
            ("中文 → 英文", "zh", "en"),
            ("日文 → 中文", "ja", "zh"),
            ("韩文 → 中文", "ko", "zh"),
            ("英文 → 日文", "en", "ja"),
            ("中文 → 日文", "zh", "ja"),
        ]
        for i, (label, src, tgt) in enumerate(quick_pairs):
            btn = ttk.Button(
                quick_frame, text=label,
                command=lambda s=src, t=tgt: self._quick_download(s, t),
            )
            btn.grid(row=i // 2, column=i % 2, padx=5, pady=3, sticky="ew")

        # ── 按钮 ──
        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill=tk.X, padx=10, pady=(10, 15))

        ttk.Button(btn_frame, text="保存", command=self._save).pack(side=tk.RIGHT)
        ttk.Button(btn_frame, text="取消", command=self.destroy).pack(
            side=tk.RIGHT, padx=5
        )

    def _browse_tesseract(self):
        path = filedialog.askopenfilename(
            title="选择 Tesseract 可执行文件",
            filetypes=[("tesseract.exe", "tesseract.exe"), ("所有文件", "*.*")],
        )
        if path:
            self.tesseract_var.set(path)

    def _download_pair(self):
        src = self.dl_src_var.get()
        tgt = self.dl_tgt_var.get()
        if src == tgt:
            messagebox.showwarning("警告", "源语言和目标语言不能相同")
            return
        if self.on_download_lang:
            self.on_download_lang(src, tgt)

    def _quick_download(self, src, tgt):
        if self.on_download_lang:
            self.on_download_lang(src, tgt)

    def _save(self):
        self.config.set("tesseract_path", self.tesseract_var.get())
        self.config.set("auto_copy_result", self.auto_copy_var.get())
        messagebox.showinfo("提示", "设置已保存")
        self.destroy()


# ══════════════════════════════════════════════════════════════════════
# 主窗口
# ══════════════════════════════════════════════════════════════════════
class TranslatorApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("离线翻译器 - Offline Translator")
        self.root.geometry("800x650")
        self.root.minsize(600, 500)

        # 设置图标（如果有）
        try:
            self.root.iconbitmap(default="")
        except Exception:
            pass

        # 初始化模块
        self.status_var = tk.StringVar(value="init...")
        self.config = Config()
        self.history = TranslationHistory(limit=self.config.get("history_limit", 100))
        self.engine = TranslationEngine(status_callback=self._set_status)
        self.ocr = OCREngine(status_callback=self._set_status)

        # 设置 Tesseract 路径
        tess_path = self.config.get("tesseract_path", "")
        if tess_path:
            self.ocr.set_tesseract_path(tess_path)

        self._build_ui()
        self._load_available_langs()
        # Set initial combo values to display format
        src_code = self.config.get("source_lang", "en")
        tgt_code = self.config.get("target_lang", "zh")
        for v in self.src_combo["values"]:
            if self._get_lang_code(v) == src_code:
                self.src_lang_var.set(v)
                break
        else:
            self.src_lang_var.set(f"  {src_code} - {LANG_MAP.get(src_code, src_code)}")
        for v in self.tgt_combo["values"]:
            if self._get_lang_code(v) == tgt_code:
                self.tgt_lang_var.set(v)
                break
        else:
            self.tgt_lang_var.set(f"  {tgt_code} - {LANG_MAP.get(tgt_code, tgt_code)}")

                # 后台预加载常用语言对（加速首次翻译）
        self.root.after(500, lambda: self.engine.preload(
            self._get_lang_code(self.src_lang_var.get()),
            self._get_lang_code(self.tgt_lang_var.get())
        ))

        # 居中
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        self.root.geometry(f"+{(sw - w) // 2}+{(sh - h) // 2}")

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        """构建主界面"""
        # ── 顶部菜单栏 ──
        menubar = tk.Menu(self.root, font=("", 10))
        self.root.config(menu=menubar)

        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="设置...", command=self._open_settings)
        file_menu.add_separator()
        file_menu.add_command(label="清除历史", command=self._clear_history)
        file_menu.add_separator()
        file_menu.add_command(label="退出", command=self._on_close)
        menubar.add_cascade(label="文件", menu=file_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="检查依赖", command=self._check_deps)
        help_menu.add_command(label="关于", command=self._about)
        menubar.add_cascade(label="帮助", menu=help_menu)

        # ── 语言选择栏 ──
        lang_bar = ttk.Frame(self.root)
        lang_bar.pack(fill=tk.X, padx=10, pady=(10, 0))

        ttk.Label(lang_bar, text="源语言:", font=("", 10)).pack(side=tk.LEFT)
        self.src_lang_var = tk.StringVar(value="")
        self.src_combo = None  # placeholder
        self.src_combo = ttk.Combobox(
            lang_bar, textvariable=self.src_lang_var,
            values=[f"  {c} - {n}" for c, n in LANG_MAP.items()], state="readonly", width=10,
            font=("", 10),
        )
        self.src_combo.pack(side=tk.LEFT, padx=5)
        self.src_combo.bind("<<ComboboxSelected>>", lambda e: self._update_lang_labels())

        # 交换按钮
        swap_btn = ttk.Button(lang_bar, text="⇄", width=3, command=self._swap_langs)
        swap_btn.pack(side=tk.LEFT, padx=10)

        ttk.Label(lang_bar, text="目标语言:", font=("", 10)).pack(side=tk.LEFT)
        self.tgt_lang_var = tk.StringVar(value="")
        self.tgt_combo = ttk.Combobox(
            lang_bar, textvariable=self.tgt_lang_var,
            values=[f"  {c} - {n}" for c, n in LANG_MAP.items()], state="readonly", width=10,
            font=("", 10),
        )
        self.tgt_combo.pack(side=tk.LEFT, padx=5)
        self.tgt_combo.bind("<<ComboboxSelected>>", lambda e: self._update_lang_labels())

        # ── 翻译模式标签 ──
        self.mode_notebook = ttk.Notebook(self.root)
        self.mode_notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # ===== 标签页1: 文本翻译 =====
        self.text_tab = ttk.Frame(self.mode_notebook)
        self.mode_notebook.add(self.text_tab, text="📝 文本翻译")

        # 输入区
        input_label = ttk.Label(self.text_tab, text="输入文本:", font=("", 10, "bold"))
        input_label.pack(anchor=tk.W, padx=5, pady=(10, 2))

        self.input_text = scrolledtext.ScrolledText(
            self.text_tab, height=8, font=("", 11), wrap=tk.WORD,
        )
        self.input_text.pack(fill=tk.BOTH, expand=True, padx=5)
        self.input_text.bind("<Control-Return>", lambda e: self._translate_text())
        self.input_text.bind("<Control-v>", lambda e: None)  # 保留默认粘贴

        # 按钮行
        btn_row = ttk.Frame(self.text_tab)
        btn_row.pack(fill=tk.X, padx=5, pady=(8, 2))

        self.translate_btn = ttk.Button(
            btn_row, text="翻译 (Ctrl+Enter)", command=self._translate_text,
        )
        self.translate_btn.pack(side=tk.LEFT)

        self.clear_input_btn = ttk.Button(
            btn_row, text="清空", command=lambda: self.input_text.delete("1.0", tk.END),
        )
        self.clear_input_btn.pack(side=tk.LEFT, padx=5)

        self.copy_btn = ttk.Button(
            btn_row, text="复制结果", command=self._copy_result,
        )
        self.copy_btn.pack(side=tk.RIGHT)

        # 输出区
        output_label = ttk.Label(
            self.text_tab, text="翻译结果:", font=("", 10, "bold"),
        )
        output_label.pack(anchor=tk.W, padx=5, pady=(10, 2))

        self.output_text = scrolledtext.ScrolledText(
            self.text_tab, height=8, font=("", 11), wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.output_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=(0, 10))

        # ===== 标签页2: 截图翻译 =====
        self.screen_tab = ttk.Frame(self.mode_notebook)
        self.mode_notebook.add(self.screen_tab, text="📸 截图翻译")

        # 截图预览区
        preview_frame = ttk.LabelFrame(self.screen_tab, text="截图预览")
        preview_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=(10, 5))

        self.preview_label = ttk.Label(
            preview_frame,
            text="点击下方按钮选择屏幕区域\n或拖拽图片到此处",
            anchor=tk.CENTER,
            font=("", 11),
            foreground="gray",
        )
        self.preview_label.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        self._preview_image = None  # 保存 PIL Image 引用防止被 GC

        # 截图按钮
        screen_btn_row = ttk.Frame(self.screen_tab)
        screen_btn_row.pack(fill=tk.X, padx=5, pady=5)

        self.screenshot_btn = ttk.Button(
            screen_btn_row, text="🖼 选择屏幕区域截图",
            command=self._capture_screenshot,
        )
        self.screenshot_btn.pack(side=tk.LEFT)

        self.fullscreen_btn = ttk.Button(
            screen_btn_row, text="全屏截图",
            command=self._capture_fullscreen,
        )
        self.fullscreen_btn.pack(side=tk.LEFT, padx=5)

        self.load_image_btn = ttk.Button(
            screen_btn_row, text="加载图片文件",
            command=self._load_image_file,
        )
        self.load_image_btn.pack(side=tk.LEFT)

        # OCR 提取结果
        ocr_label = ttk.Label(
            self.screen_tab, text="OCR 识别结果:", font=("", 10, "bold"),
        )
        ocr_label.pack(anchor=tk.W, padx=5, pady=(10, 2))

        self.ocr_text = scrolledtext.ScrolledText(
            self.screen_tab, height=5, font=("", 11), wrap=tk.WORD,
        )
        self.ocr_text.pack(fill=tk.X, padx=5)

        # OCR + 翻译按钮
        ocr_btn_row = ttk.Frame(self.screen_tab)
        ocr_btn_row.pack(fill=tk.X, padx=5, pady=5)

        self.ocr_btn = ttk.Button(
            ocr_btn_row, text="🔍 提取文字并翻译",
            command=self._ocr_and_translate,
        )
        self.ocr_btn.pack(side=tk.LEFT)

        self.ocr_only_btn = ttk.Button(
            ocr_btn_row, text="仅提取文字",
            command=self._ocr_only,
        )
        self.ocr_only_btn.pack(side=tk.LEFT, padx=5)

        # 翻译结果
        ocr_result_label = ttk.Label(
            self.screen_tab, text="翻译结果:", font=("", 10, "bold"),
        )
        ocr_result_label.pack(anchor=tk.W, padx=5, pady=(10, 2))

        self.ocr_result_text = scrolledtext.ScrolledText(
            self.screen_tab, height=5, font=("", 11), wrap=tk.WORD,
            state=tk.DISABLED,
        )
        self.ocr_result_text.pack(fill=tk.X, padx=5, pady=(0, 10))

        # ===== 标签页3: 历史记录 =====
        self.history_tab = ttk.Frame(self.mode_notebook)
        self.mode_notebook.add(self.history_tab, text="📋 历史记录")

        history_tree_frame = ttk.Frame(self.history_tab)
        history_tree_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=10)

        columns = ("time", "mode", "source", "target")
        self.history_tree = ttk.Treeview(
            history_tree_frame, columns=columns, show="headings",
            height=15,
        )
        self.history_tree.heading("time", text="时间")
        self.history_tree.heading("mode", text="模式")
        self.history_tree.heading("source", text="原文")
        self.history_tree.heading("target", text="译文")

        self.history_tree.column("time", width=140, minwidth=100)
        self.history_tree.column("mode", width=60, minwidth=50)
        self.history_tree.column("source", width=280, minwidth=150)
        self.history_tree.column("target", width=280, minwidth=150)

        scrollbar = ttk.Scrollbar(
            history_tree_frame, orient=tk.VERTICAL, command=self.history_tree.yview,
        )
        self.history_tree.configure(yscrollcommand=scrollbar.set)

        self.history_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # 双击历史记录可查看详情
        self.history_tree.bind("<Double-1>", self._on_history_double_click)

        # ── 状态栏 ──
        self.status_var = tk.StringVar(value="就绪")
        status_bar = ttk.Label(
            self.root, textvariable=self.status_var,
            relief=tk.SUNKEN, anchor=tk.W, font=("", 9),
        )
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)

        self._refresh_history()
        self._update_lang_labels()

    # ── 语言相关 ──
    def _load_available_langs(self):
        """加载已安装的语言到下拉框提示"""
        avail = self.engine.get_available_languages()
        if avail:
            codes = [c for c, _ in avail]
            # 在下拉框中标注已安装的语言（加 ✓ 前缀）
            display_values = []
            for code in LANG_MAP.keys():
                name = LANG_MAP.get(code, code)
                if code in codes:
                    display_values.append(f"✓ {code} - {name}")
                else:
                    display_values.append(f"  {code} - {name}")
            self.src_combo["values"] = display_values
            self.tgt_combo["values"] = display_values

    def _get_lang_code(self, display_value: str) -> str:
        """从下拉框显示文本中提取语言代码
        格式: '✓ en - English' → 'en', '  zh - 中文' → 'zh'
        """
        val = display_value.lstrip("✓ ").strip()
        code = val.split(" ")[0].split("-")[0].strip()
        return code if code in LANG_MAP else val

    def _update_lang_labels(self):
        """更新语言标签显示"""
        src = self._get_lang_code(self.src_lang_var.get())
        tgt = self._get_lang_code(self.tgt_lang_var.get())
        self.config.set("source_lang", src)
        self.config.set("target_lang", tgt)

    def _swap_langs(self):
        """交换源语言和目标语言"""
        src = self.src_lang_var.get()
        tgt = self.tgt_lang_var.get()
        self.src_lang_var.set(tgt)
        self.tgt_lang_var.set(src)
        self._update_lang_labels()

    # ── 文本翻译 ──
    def _translate_text(self):
        """执行文本翻译"""
        text = self.input_text.get("1.0", tk.END).strip()
        if not text:
            messagebox.showwarning("提示", "请输入要翻译的文本")
            return

        src = self._get_lang_code(self.src_lang_var.get())
        tgt = self._get_lang_code(self.tgt_lang_var.get())

        if src == tgt:
            messagebox.showwarning("提示", "源语言和目标语言不能相同")
            return

        self.translate_btn.config(state=tk.DISABLED, text="翻译中...")
        self._set_status("正在翻译...")

        def _worker():
            try:
                result = self.engine.translate(text, src, tgt)
                self.root.after(0, lambda: self._on_translate_done(result, src, tgt))
            except Exception as e:
                self.root.after(0, lambda: self._on_translate_error(str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_translate_done(self, result, src_code, tgt_code):
        self.output_text.config(state=tk.NORMAL)
        self.output_text.delete("1.0", tk.END)
        self.output_text.insert("1.0", result)
        self.output_text.config(state=tk.DISABLED)
        self.translate_btn.config(state=tk.NORMAL, text="翻译 (Ctrl+Enter)")
        self._set_status("✅ 翻译完成")

        # 保存历史
        src_text = self.input_text.get("1.0", tk.END).strip()
        self.history.add(
            src_text, result,
            src_code, tgt_code, "文本",
        )
        self._refresh_history()

        # 自动复制
        if self.config.get("auto_copy_result", False):
            self._copy_result()

    def _on_translate_error(self, error_msg):
        self.translate_btn.config(state=tk.NORMAL, text="翻译 (Ctrl+Enter)")
        self._set_status(f"❌ 翻译失败: {error_msg}")
        messagebox.showerror("翻译失败", error_msg)

    def _copy_result(self):
        text = self.output_text.get("1.0", tk.END).strip()
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self._set_status("📋 已复制到剪贴板")

    # ── 截图 ──
    def _capture_screenshot(self):
        """选择区域截图"""
        self._set_status("正在启动截图模式...")
        self.root.update()

        # 隐藏主窗口
        self.root.withdraw()
        time.sleep(0.3)  # 让窗口完全隐藏

        try:
            overlay = ScreenshotOverlay(self.root)
            region = overlay.run()

            if region is None:
                self._set_status("已取消截图")
                return

            x1, y1, x2, y2 = [int(v) for v in region]
            screenshot = ImageGrab.grab(bbox=(x1, y1, x2, y2))
            self._screenshot_captured(screenshot)
            self._set_status(f"✅ 截图完成 ({x2 - x1}×{y2 - y1})")
        except Exception as e:
            self._set_status(f"❌ 截图失败: {e}")
            messagebox.showerror("截图失败", str(e))
        finally:
            self.root.deiconify()
            self.root.lift()

    def _capture_fullscreen(self):
        """全屏截图"""
        self._set_status("正在截取全屏...")
        self.root.withdraw()
        time.sleep(0.3)

        try:
            screenshot = ImageGrab.grab()
            self._screenshot_captured(screenshot)
            self._set_status(f"✅ 全屏截图完成 ({screenshot.width}×{screenshot.height})")
        except Exception as e:
            self._set_status(f"❌ 截图失败: {e}")
            messagebox.showerror("截图失败", str(e))
        finally:
            self.root.deiconify()
            self.root.lift()

    def _load_image_file(self):
        """加载图片文件"""
        path = filedialog.askopenfilename(
            title="选择图片文件",
            filetypes=[
                ("图片文件", "*.png *.jpg *.jpeg *.bmp *.tiff"),
                ("所有文件", "*.*"),
            ],
        )
        if path:
            try:
                img = Image.open(path)
                self._screenshot_captured(img)
                self._set_status(f"✅ 已加载: {os.path.basename(path)}")
            except Exception as e:
                messagebox.showerror("加载失败", str(e))

    def _screenshot_captured(self, image: Image.Image):
        """处理捕获的截图"""
        self._preview_image = image

        # 缩放预览
        preview_w = 400
        ratio = preview_w / image.width
        preview_h = int(image.height * ratio)
        preview_img = image.resize((preview_w, preview_h), Image.Resampling.LANCZOS)

        tk_img = ImageTk.PhotoImage(preview_img)
        self.preview_label.config(image=tk_img, text="")
        self.preview_label.image = tk_img  # 保持引用

        # 切换到截图标签页
        self.mode_notebook.select(self.screen_tab)

    # ── OCR + 翻译 ──
    def _ocr_only(self):
        """仅执行 OCR"""
        if self._preview_image is None:
            messagebox.showwarning("提示", "请先截图或加载图片")
            return
        self._run_ocr(translate_after=False)

    def _ocr_and_translate(self):
        """OCR 提取文字后自动翻译"""
        if self._preview_image is None:
            messagebox.showwarning("提示", "请先截图或加载图片")
            return
        self._run_ocr(translate_after=True)

    def _run_ocr(self, translate_after: bool):
        """在后台线程执行 OCR"""
        self.ocr_btn.config(state=tk.DISABLED, text="识别中...")
        self.ocr_only_btn.config(state=tk.DISABLED)
        self._set_status("🔍 正在识别文字...")

        src_code = self._get_lang_code(self.src_lang_var.get())
        ocr_lang = OCR_LANG_MAP.get(src_code, "eng")

        image = self._preview_image

        def _worker():
            try:
                text = self.ocr.extract_text(image, lang_codes=ocr_lang)
                self.root.after(0, lambda: self._on_ocr_done(text, translate_after))
            except Exception as e:
                self.root.after(0, lambda: self._on_ocr_error(str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_ocr_done(self, text, translate_after):
        """OCR 完成回调"""
        self.ocr_text.delete("1.0", tk.END)
        self.ocr_text.insert("1.0", text)

        self.ocr_btn.config(state=tk.NORMAL, text="🔍 提取文字并翻译")
        self.ocr_only_btn.config(state=tk.NORMAL)
        self._set_status("✅ 文字识别完成" if text else "⚠ 未识别到文字")

        if not text:
            return

        if translate_after:
            # 自动翻译 OCR 文本
            src = self._get_lang_code(self.src_lang_var.get())
            tgt = self._get_lang_code(self.tgt_lang_var.get())

            if src == tgt:
                messagebox.showwarning("提示", "源语言和目标语言相同，跳过翻译")
                return

            self._set_status("正在翻译...")

            def _translate_worker():
                try:
                    result = self.engine.translate(text, src, tgt)
                    self.root.after(0, lambda: self._on_ocr_translate_done(result, text, src, tgt))
                except Exception as e:
                    self.root.after(0, lambda: self._on_translate_error(str(e)))

            threading.Thread(target=_translate_worker, daemon=True).start()

    def _on_ocr_translate_done(self, result, source_text, src_code, tgt_code):
        """OCR 翻译完成"""
        self.ocr_result_text.config(state=tk.NORMAL)
        self.ocr_result_text.delete("1.0", tk.END)
        self.ocr_result_text.insert("1.0", result)
        self.ocr_result_text.config(state=tk.DISABLED)
        self._set_status("✅ 翻译完成")

        self.history.add(
            source_text, result,
            src_code, tgt_code, "截图",
        )
        self._refresh_history()

    def _on_ocr_error(self, error_msg):
        self.ocr_btn.config(state=tk.NORMAL, text="🔍 提取文字并翻译")
        self.ocr_only_btn.config(state=tk.NORMAL)
        self._set_status(f"❌ OCR 失败: {error_msg}")
        messagebox.showerror("OCR 失败", error_msg)

    # ── 历史记录 ──
    def _refresh_history(self):
        """刷新历史记录列表"""
        self.history_tree.delete(*self.history_tree.get_children())
        for entry in self.history.get_all():
            source_preview = entry["source_text"][:80].replace("\n", " ")
            target_preview = entry["translated_text"][:80].replace("\n", " ")
            self.history_tree.insert(
                "", tk.END,
                values=(entry["timestamp"], entry["mode"], source_preview, target_preview),
                tags=(json.dumps(entry, ensure_ascii=False),),
            )

    def _on_history_double_click(self, event):
        """双击历史记录查看详情"""
        sel = self.history_tree.selection()
        if not sel:
            return
        item = self.history_tree.item(sel[0])
        tags = item.get("tags", [])
        if tags:
            try:
                entry = json.loads(tags[0])
                detail = (
                    f"=== 翻译详情 ===\n\n"
                    f"时间: {entry['timestamp']}\n"
                    f"模式: {entry['mode']}翻译\n"
                    f"方向: {entry['source_lang']} → {entry['target_lang']}\n"
                    f"\n--- 原文 ---\n{entry['source_text']}\n"
                    f"\n--- 译文 ---\n{entry['translated_text']}"
                )
                detail_win = tk.Toplevel(self.root)
                detail_win.title("翻译详情")
                detail_win.geometry("600x400")
                text = scrolledtext.ScrolledText(
                    detail_win, font=("", 11), wrap=tk.WORD,
                )
                text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
                text.insert("1.0", detail)
                text.config(state=tk.DISABLED)
            except Exception:
                pass

    def _clear_history(self):
        if messagebox.askyesno("确认", "确定要清除所有翻译历史吗？"):
            self.history.clear()
            self._refresh_history()
            self._set_status("历史记录已清除")

    # ── 设置 & 工具 ──
    def _open_settings(self):
        SettingsDialog(self.root, self.config, on_download_lang=self._download_lang)

    def _download_lang(self, src, tgt):
        """下载语言对（在后台线程中）"""
        self._set_status(f"正在下载语言包 {src} → {tgt}（需要网络...）")

        def _worker():
            try:
                self.engine.download_language_pair(src, tgt)
                self.root.after(0, lambda: self._on_download_done(src, tgt))
            except Exception as e:
                self.root.after(0, lambda: self._on_download_error(str(e)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_download_done(self, src, tgt):
        self._set_status(f"✅ 语言包下载完成: {src} → {tgt}")
        messagebox.showinfo("下载完成", f"语言包 {src} → {tgt} 已安装，可以离线使用了！")
        self._load_available_langs()

    def _on_download_error(self, error_msg):
        self._set_status(f"❌ 下载失败: {error_msg}")
        messagebox.showerror("下载失败", error_msg)

    def _check_deps(self):
        """检查依赖状态"""
        info = []
        info.append("=== 依赖检查 ===\n")

        # PIL
        info.append(f"Pillow (PIL): {'✅ 已安装' if PIL_AVAILABLE else '❌ 未安装'}")

        # Tesseract
        if TESSERACT_AVAILABLE:
            try:
                ver = pytesseract.get_tesseract_version()
                info.append(f"Tesseract OCR: ✅ v{ver}")
            except Exception:
                info.append(f"Tesseract OCR: ⚠ 库已安装但未找到可执行文件")
        else:
            info.append(f"Tesseract OCR: ❌ pytesseract 未安装")

        # Argos Translate
        if ARGOS_AVAILABLE:
            langs = self.engine.get_available_languages()
            info.append(f"Argos Translate: ✅ 已安装（{len(langs)} 种语言）")
            if langs:
                for code, name in langs:
                    info.append(f"  - {code}: {name}")
        else:
            info.append(f"Argos Translate: ❌ 未安装")

        info.append(f"\nPython: {sys.version}")
        info.append(f"系统: {sys.platform}")

        detail = "\n".join(info)
        messagebox.showinfo("依赖检查", detail)

    def _about(self):
        messagebox.showinfo(
            "关于",
            "离线翻译器 v1.0\n\n"
            "功能:\n"
            "• 离线文本翻译（基于 Argos Translate）\n"
            "• 截图区域选择 + OCR 文字提取\n"
            "• 截图自动翻译\n"
            "• 翻译历史记录\n\n"
            "技术栈: Python + Tkinter + Tesseract + Argos Translate",
        )

    # ── 状态栏 ──
    def _set_status(self, msg):
        self.status_var.set(msg)

    def _on_close(self):
        self.config.save()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# ══════════════════════════════════════════════════════════════════════
# 入口
# ══════════════════════════════════════════════════════════════════════
def main():
    app = TranslatorApp()
    app.run()


if __name__ == "__main__":
    main()
