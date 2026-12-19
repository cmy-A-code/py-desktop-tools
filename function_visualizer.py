"""
============================================================
  📈 函数可视化软件 — Function Visualizer  v4.0
  修复启动死锁 + 字体缓存预构建 + 极速启动
============================================================
"""

# ⚡ 关键：matplotlib backend 必须在 import tkinter 之前设置！
import matplotlib
matplotlib.use("TkAgg")

# 预加载中文字体（仅指定一个，避免扫描）
import matplotlib.pyplot as _plt
_plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
_plt.rcParams["axes.unicode_minus"] = False
_plt.rcParams["figure.dpi"] = 100
_plt.close("all")

import tkinter as tk
from tkinter import ttk, filedialog, colorchooser
import tkinter.messagebox as _mb
import re, os, sys
import numpy as np
import math as _math
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.ticker import AutoMinorLocator


# ============ 表达式引擎 ============
_SAFE = {
    "sin": np.sin, "cos": np.cos, "tan": np.tan,
    "arcsin": np.arcsin, "arccos": np.arccos, "arctan": np.arctan,
    "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh,
    "exp": np.exp, "log": np.log, "log2": np.log2, "log10": np.log10,
    "sqrt": np.sqrt, "abs": np.abs, "floor": np.floor, "ceil": np.ceil,
    "sign": np.sign, "pi": np.pi, "e": np.e,
    "erf": np.vectorize(_math.erf),
    "gamma": np.vectorize(_math.gamma),
    "lgamma": np.vectorize(_math.lgamma),
}


def eval_expr(expr, x):
    """安全求值数学表达式"""
    expr = expr.strip().replace("^", "**")
    expr = re.sub(r"(\d)([a-zA-Z])", r"\1*\2", expr)
    expr = re.sub(r"\)([a-zA-Z\d])", r")*\1", expr)
    loc = _SAFE.copy()
    loc["x"] = x
    try:
        c = compile(expr, "<e>", "eval")
        for n in c.co_names:
            if n not in loc:
                raise NameError(f"不允许: '{n}'")
        r = eval(c, {"__builtins__": {}}, loc)
        r = np.atleast_1d(r)
        if not np.issubdtype(r.dtype, np.number):
            raise ValueError("需返回数值")
        return r.astype(np.float64)
    except Exception as e:
        raise ValueError(str(e))


# ============ 预设函数 ============
PRESETS = [
    ("正弦 sin", "sin(x)", "#1f77b4"),
    ("余弦 cos", "cos(x)", "#ff7f0e"),
    ("正切 tan", "tan(x)", "#2ca02c"),
    ("指数 exp", "exp(x)", "#17becf"),
    ("对数 ln", "log(x)", "#bcbd22"),
    ("平方 x²", "x^2", "#ff7f0e"),
    ("立方 x³", "x^3", "#2ca02c"),
    ("开方 √x", "sqrt(x)", "#1f77b4"),
    ("双曲正弦", "sinh(x)", "#e377c2"),
    ("Sigmoid", "1/(1+exp(-x))", "#17becf"),
    ("高斯", "exp(-x^2)", "#e377c2"),
    ("Sinc", "sin(x)/x", "#7f7f7f"),
    ("x³-3x", "x^3-3*x", "#9467bd"),
    ("x⁴-2x²", "x^4-2*x^2", "#d62728"),
    ("Gamma", "gamma(x)", "#8c564b"),
]


# ============ 函数行构件 ============
class FuncRow(ttk.Frame):
    def __init__(self, parent, color, label, expr, on_change, on_delete):
        super().__init__(parent)
        self.color = color
        self.on_change = on_change
        self.on_delete = on_delete

        # 颜色圆点
        c = tk.Canvas(self, width=16, height=16, highlightthickness=0)
        c.create_oval(2, 2, 14, 14, fill=color, outline="")
        c.pack(side=tk.LEFT, padx=(0, 4))

        # 可见性复选框
        self.visible = tk.BooleanVar(value=True)
        ttk.Checkbutton(self, variable=self.visible, width=2,
                        command=on_change).pack(side=tk.LEFT)

        # 标签
        self.label = tk.StringVar(value=label)
        ttk.Entry(self, textvariable=self.label, width=10).pack(
            side=tk.LEFT, padx=2)

        # 表达式
        self.expr = tk.StringVar(value=expr)
        e = ttk.Entry(self, textvariable=self.expr, width=22)
        e.pack(side=tk.LEFT, padx=2, fill=tk.X, expand=True)
        e.bind("<FocusOut>", lambda ev: on_change())
        e.bind("<Return>", lambda ev: on_change())

        # 删除按钮
        ttk.Button(self, text="✕", width=2,
                   command=lambda: on_delete(self)).pack(side=tk.RIGHT)
        self.pack(fill=tk.X, pady=1)


# ============ 主窗口 ============
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("函数可视化软件 v4.0")
        self.geometry("1280x820")
        self.minsize(900, 600)

        self._palette = [
            "#1f77b4", "#ff7f0e", "#2ca02c", "#d62728",
            "#9467bd", "#8c564b", "#e377c2", "#7f7f7f",
            "#bcbd22", "#17becf",
        ]
        self._ncol = 0
        self._rows = []

        self._build_ui()
        self._add_defaults()
        self._plot()

    # ---------- UI 构建 ----------
    def _build_ui(self):
        paned = tk.PanedWindow(self, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        # ===== 左侧控制面板 =====
        L = ttk.Frame(paned, width=340)
        paned.add(L, minsize=280)

        # 滚动区域
        cv = tk.Canvas(L, highlightthickness=0)
        sb = ttk.Scrollbar(L, orient=tk.VERTICAL, command=cv.yview)
        self._scroll = ttk.Frame(cv)
        self._scroll.bind("<Configure>",
                          lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.create_window((0, 0), window=self._scroll, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.pack(side=tk.RIGHT, fill=tk.Y)

        # -- 坐标范围 --
        self._sec("🎯 坐标范围")
        for lbl, amin, amax, dv in [
            ("X:", "x0", "x1", ("-10", "10")),
            ("Y:", "y0", "y1", ("-10", "10")),
        ]:
            f = ttk.Frame(self._scroll)
            f.pack(fill=tk.X, pady=1)
            ttk.Label(f, text=lbl, width=3).pack(side=tk.LEFT)
            setattr(self, amin, ttk.Entry(f, width=7))
            getattr(self, amin).pack(side=tk.LEFT)
            getattr(self, amin).insert(0, dv[0])
            ttk.Label(f, text="-").pack(side=tk.LEFT)
            setattr(self, amax, ttk.Entry(f, width=7))
            getattr(self, amax).pack(side=tk.LEFT)
            getattr(self, amax).insert(0, dv[1])
        self._yauto = tk.BooleanVar(value=False)
        ttk.Checkbutton(self._scroll, text="Y 轴自动缩放",
                        variable=self._yauto).pack(anchor=tk.W)

        # -- 采样精度 --
        self._sec("🔬 采样精度")
        f = ttk.Frame(self._scroll)
        f.pack(fill=tk.X)
        ttk.Label(f, text="点数:").pack(side=tk.LEFT)
        self._npts = tk.StringVar(value="2000")
        ttk.Entry(f, textvariable=self._npts, width=7).pack(
            side=tk.LEFT, padx=4)
        ttk.Label(f, text="(越大越精确)").pack(side=tk.LEFT)

        # -- 添加函数 --
        self._sec("➕ 添加函数")
        f1 = ttk.Frame(self._scroll)
        f1.pack(fill=tk.X)
        ttk.Label(f1, text="y =").pack(side=tk.LEFT)
        self._expr_in = ttk.Entry(f1, width=22)
        self._expr_in.pack(side=tk.LEFT, padx=3, fill=tk.X, expand=True)
        self._expr_in.bind("<Return>", lambda e: self._add())

        f2 = ttk.Frame(self._scroll)
        f2.pack(fill=tk.X, pady=1)
        ttk.Label(f2, text="标签:").pack(side=tk.LEFT)
        self._lab_in = ttk.Entry(f2, width=22)
        self._lab_in.pack(side=tk.LEFT, padx=3, fill=tk.X, expand=True)

        f3 = ttk.Frame(self._scroll)
        f3.pack(fill=tk.X, pady=2)
        self._col_btn = tk.Button(f3, text="🎨", width=4,
                                  bg=self._palette[0],
                                  command=self._pick_col)
        self._col_btn.pack(side=tk.LEFT, padx=2)
        self._cur_col = self._palette[0]
        ttk.Button(f3, text="✅ 添加", command=self._add).pack(
            side=tk.LEFT, padx=5)

        # -- 预设函数 --
        self._sec("📚 预设函数（双击添加）")
        self._plist = tk.Listbox(self._scroll, height=6, exportselection=False)
        self._plist.pack(fill=tk.X)
        for n, e, _ in PRESETS:
            self._plist.insert(tk.END, f"{n:12s}→ {e}")
        self._plist.bind("<Double-Button-1>", self._add_preset)

        # -- 函数列表 --
        self._sec("📋 当前函数")
        self._row_container = ttk.Frame(self._scroll)
        self._row_container.pack(fill=tk.BOTH, expand=True)

        # -- 操作按钮 --
        self._sec("🛠 操作")
        bf = ttk.Frame(self._scroll)
        bf.pack(fill=tk.X, pady=3)
        ttk.Button(bf, text="🔄 刷新", command=self._plot).pack(
            side=tk.LEFT, padx=2)
        ttk.Button(bf, text="🗑 清空", command=self._clear).pack(
            side=tk.LEFT, padx=2)
        ttk.Button(bf, text="📦 预设集", command=self._load_set).pack(
            side=tk.LEFT, padx=2)

        # 导出
        ef = ttk.Frame(self._scroll)
        ef.pack(fill=tk.X)
        ttk.Label(ef, text="💾 导出:").pack(side=tk.LEFT)
        for fmt, ext in [("PNG", ".png"), ("SVG", ".svg"), ("PDF", ".pdf")]:
            ttk.Button(ef, text=fmt, width=5,
                       command=lambda e=ext: self._export(e)).pack(
                side=tk.LEFT, padx=2)
        self._grid = tk.BooleanVar(value=True)
        ttk.Checkbutton(ef, text="网格", variable=self._grid).pack(side=tk.RIGHT)

        # ===== 右侧绘图区 =====
        R = ttk.Frame(paned)
        paned.add(R, minsize=600)

        self._fig = Figure(figsize=(8, 6), dpi=100, facecolor="#fafafa")
        self._ax = self._fig.add_subplot(111)
        self._ax.set_facecolor("#fff")
        self._ax.axhline(0, color="gray", lw=0.8)
        self._ax.axvline(0, color="gray", lw=0.8)
        self._ax.xaxis.set_minor_locator(AutoMinorLocator(2))
        self._ax.yaxis.set_minor_locator(AutoMinorLocator(2))

        self._canvas = FigureCanvasTkAgg(self._fig, master=R)
        self._canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        # 工具栏
        tf = ttk.Frame(R)
        tf.pack(fill=tk.X)
        self._toolbar = NavigationToolbar2Tk(self._canvas, tf)
        self._toolbar.update()
        self._toolbar.pack(fill=tk.X)

    def _sec(self, title):
        ttk.Separator(self._scroll, orient=tk.HORIZONTAL).pack(
            fill=tk.X, pady=(10, 2))
        ttk.Label(self._scroll, text=title,
                  font=("", 10, "bold")).pack(anchor=tk.W)

    # ---------- 操作 ----------
    def _pick_col(self):
        _, c = colorchooser.askcolor(color=self._cur_col)
        if c:
            self._cur_col = c
            self._col_btn.configure(bg=c)

    def _ncol_next(self):
        c = self._palette[self._ncol % len(self._palette)]
        self._ncol += 1
        return c

    def _add(self):
        e = self._expr_in.get().strip()
        if not e:
            return
        lab = self._lab_in.get().strip() or e
        self._add_row(self._cur_col, lab, e)
        self._cur_col = self._ncol_next()
        self._col_btn.configure(bg=self._cur_col)
        self._expr_in.delete(0, tk.END)
        self._lab_in.delete(0, tk.END)
        self._plot()

    def _add_preset(self, ev):
        s = self._plist.curselection()
        if s:
            n, e, c = PRESETS[s[0]]
            self._add_row(c, n, e)
            self._plot()

    def _add_row(self, color, label, expr):
        row = FuncRow(self._row_container, color, label, expr,
                      self._plot, self._remove)
        self._rows.append(row)

    def _add_defaults(self):
        for c, l, e in [
            ("#1f77b4", "sin(x)", "sin(x)"),
            ("#ff7f0e", "cos(x)", "cos(x)"),
            ("#2ca02c", "x²", "x^2"),
        ]:
            self._add_row(c, l, e)

    def _remove(self, row):
        self._rows.remove(row)
        row.destroy()
        self._plot()

    def _clear(self):
        if self._rows and _mb.askyesno("确认", "清空所有函数？"):
            for r in list(self._rows):
                r.destroy()
            self._rows.clear()
            self._ncol = 0
            self._plot()

    def _load_set(self):
        self._clear()
        for c, l, e in [
            ("#1f77b4", "sin", "sin(x)"),
            ("#ff7f0e", "cos", "cos(x)"),
            ("#2ca02c", "x²", "x^2"),
            ("#d62728", "x³", "x^3"),
            ("#9467bd", "exp", "exp(x)"),
            ("#8c564b", "ln", "log(x)"),
        ]:
            self._add_row(c, l, e)
        self._ncol = 6
        self._plot()

    # ---------- 绘图 ----------
    def _plot(self):
        self._ax.clear()

        # 解析参数
        try:
            ns = int(self._npts.get())
            ns = max(50, min(ns, 100000))
        except ValueError:
            ns = 2000
        try:
            x0 = float(self.x0.get())
            x1 = float(self.x1.get())
        except ValueError:
            x0, x1 = -10, 10
        if x0 >= x1:
            x0, x1 = x1, x0 + 1

        x = np.linspace(x0, x1, ns)

        for row in self._rows:
            if not row.visible.get():
                continue
            ex = row.expr.get().strip()
            if not ex:
                continue
            try:
                y = eval_expr(ex, x)
            except ValueError as e:
                _mb.showerror("表达式错误",
                              f"[{row.label.get() or ex}]:\n{e}")
                continue
            y = np.where(np.isfinite(y), y, np.nan)
            y[np.abs(y) > 1e15] = np.nan
            self._ax.plot(x, y, color=row.color, lw=1.8,
                          label=row.label.get() or ex)

        # 网格和坐标轴
        self._ax.grid(self._grid.get(), ls="--", alpha=0.35)
        self._ax.axhline(0, color="gray", lw=0.8)
        self._ax.axvline(0, color="gray", lw=0.8)
        self._ax.set_xlim(x0, x1)

        if not self._yauto.get():
            try:
                y0 = float(self.y0.get())
                y1 = float(self.y1.get())
                if y0 < y1:
                    self._ax.set_ylim(y0, y1)
            except ValueError:
                pass
        else:
            self._ax.relim()
            self._ax.autoscale_view(scaley=True, scalex=False)

        self._ax.set_xlabel("x")
        self._ax.set_ylabel("y")
        self._ax.xaxis.set_minor_locator(AutoMinorLocator(2))
        self._ax.yaxis.set_minor_locator(AutoMinorLocator(2))

        if self._rows:
            self._ax.legend(loc="best", fontsize=9, framealpha=0.8)

        self._ax.set_title("函数可视化", fontweight="bold")
        self._fig.tight_layout()
        self._canvas.draw()

    # ---------- 导出 ----------
    def _export(self, ext):
        p = filedialog.asksaveasfilename(
            defaultextension=ext,
            filetypes=[(f"{ext.upper()}", f"*{ext}"), ("All", "*.*")],
            initialfile=f"plot{ext}",
        )
        if p:
            try:
                self._fig.savefig(p, dpi=200, bbox_inches="tight")
                _mb.showinfo("完成", f"已保存:\n{p}")
            except Exception as e:
                _mb.showerror("导出失败", str(e))


def main():
    App().mainloop()


if __name__ == "__main__":
    main()
