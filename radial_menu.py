# -*- coding: utf-8 -*-
"""
Radial Menu — круговое меню по нажатию колёсика мыши (Windows), стиль снежного барса.

Как работает:
  * 1-й клик колёсиком  -> клик "проглатывается", в центре курсора появляется круговое меню
  * 2-й клик колёсиком  -> меню скрывается, а клик колёсиком уходит в приложение под курсором
                           (можно отключить в меню трея)
  * ЛКМ по сектору      -> выполнить действие
  * ПКМ по сектору      -> изменить название / иконку / действие
  * ПКМ по центру       -> общие настройки (количество секций 2-10, список пунктов)
  * Esc или клик мимо   -> закрыть меню; клавиши 1-9 и 0 (десятый) -> быстрый выбор
Иконка секции: встроенная, своя картинка (PNG/ICO/JPG...) или иконка файла/программы.
Настройки хранятся в %APPDATA%\\RadialMenu\\config.json
"""
import copy
import ctypes
import json
import math
import os
import random
import shutil
import subprocess
import sys
import threading
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QFileInfo, QObject, QPointF,
                            QPropertyAnimation, QRectF, QSize, Qt, QTimer,
                            Signal, Slot)
from PySide6.QtGui import (QAction, QBrush, QColor, QCursor, QFont,
                           QFontMetrics, QGuiApplication, QIcon, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF,
                           QRadialGradient)
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFileIconProvider,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu,
                               QPushButton, QSpinBox, QSystemTrayIcon,
                               QVBoxLayout, QWidget)

APP_NAME = "RadialMenu"
MIN_SECTORS = 2
MAX_SECTORS = 10
DEFAULT_COUNT = 6

# ----------------------------------------------------------------------------
#  WinAPI
# ----------------------------------------------------------------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

WH_MOUSE_LL = 14
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_QUIT = 0x0012
LLMHF_INJECTED = 0x01
LLMHF_LOWER_IL_INJECTED = 0x02
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
CREATE_NO_WINDOW = 0x08000000


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


def send_middle_click():
    """Настоящий клик колёсиком (помечен как injected — наш хук его пропустит)."""
    user32.mouse_event(MOUSEEVENTF_MIDDLEDOWN, 0, 0, 0, 0)
    user32.mouse_event(MOUSEEVENTF_MIDDLEUP, 0, 0, 0, 0)


class MouseHook(QObject):
    """Глобальный low-level хук колёсика мыши в отдельном потоке."""
    show_requested = Signal()
    hide_requested = Signal()

    def __init__(self):
        super().__init__()
        self.menu_visible = False
        self._swallow_up = False
        self._thread_id = None
        self._cb = HOOKPROC(self._proc)          # держим ссылку, иначе GC
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _run(self):
        self._thread_id = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._cb, kernel32.GetModuleHandleW(None), 0)
        if not hook:
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hook)

    def _proc(self, n_code, w_param, l_param):
        try:
            if n_code == 0:
                info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                injected = info.flags & (LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED)
                if not injected:
                    if w_param == WM_MBUTTONDOWN:
                        self._swallow_up = True
                        if self.menu_visible:
                            self.menu_visible = False
                            self.hide_requested.emit()
                        else:
                            self.menu_visible = True
                            self.show_requested.emit()
                        return 1                        # клик не уходит дальше
                    if w_param == WM_MBUTTONUP and self._swallow_up:
                        self._swallow_up = False
                        return 1
        except Exception:
            pass
        return user32.CallNextHookEx(None, n_code, w_param, l_param)


# ----------------------------------------------------------------------------
#  Конфиг
# ----------------------------------------------------------------------------
DEFAULT_ITEMS = [
    {"name": "Этот компьютер", "icon": "computer", "kind": "cmd", "target": "explorer.exe shell:MyComputerFolder"},
    {"name": "Документы", "icon": "documents", "kind": "cmd", "target": "explorer.exe shell:Personal"},
    {"name": "Загрузки", "icon": "downloads", "kind": "cmd", "target": "explorer.exe shell:Downloads"},
    {"name": "Параметры", "icon": "settings", "kind": "open", "target": "ms-settings:"},
    {"name": "Калькулятор", "icon": "calc", "kind": "cmd", "target": "calc.exe"},
    {"name": "Google", "icon": "google", "kind": "open", "target": "https://www.google.com"},
    {"name": "Рабочий стол", "icon": "home", "kind": "cmd", "target": "explorer.exe shell:Desktop"},
    {"name": "Блокнот", "icon": "documents", "kind": "cmd", "target": "notepad.exe"},
    {"name": "Терминал", "icon": "terminal", "kind": "cmd", "target": "cmd.exe /c start cmd.exe"},
    {"name": "Диспетчер задач", "icon": "computer", "kind": "cmd", "target": "taskmgr.exe"},
]
CONFIG_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_NAME
CONFIG_FILE = CONFIG_DIR / "config.json"


def normalize_items(items):
    """Всегда MAX_SECTORS пунктов: недостающие и битые берутся из значений по умолчанию."""
    out = []
    for i in range(MAX_SECTORS):
        base = copy.deepcopy(DEFAULT_ITEMS[i])
        src = items[i] if isinstance(items, list) and i < len(items) else None
        if isinstance(src, dict):
            for k in ("name", "icon", "kind", "target"):
                if k in src:
                    base[k] = str(src[k])
        out.append(base)
    return out


def load_config():
    cfg = {"items": normalize_items(DEFAULT_ITEMS), "count": DEFAULT_COUNT, "pass_through": True}
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        raw = data.get("items")
        if isinstance(raw, list) and raw:
            cfg["items"] = normalize_items(raw)
            cfg["count"] = min(len(raw), MAX_SECTORS)        # старый конфиг без "count"
        if "count" in data:
            cfg["count"] = int(data["count"])
        cfg["count"] = max(MIN_SECTORS, min(MAX_SECTORS, cfg["count"]))
        cfg["pass_through"] = bool(data.get("pass_through", True))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def run_item(item):
    if item.get("kind") == "cmd":
        subprocess.Popen(item["target"], shell=True, creationflags=CREATE_NO_WINDOW)
    else:
        os.startfile(item["target"])


# автозапуск
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(on):
    import winreg
    if getattr(sys, "frozen", False):
        cmd = f'"{sys.executable}"'
    else:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        cmd = f'"{pyw}" "{os.path.abspath(__file__)}"'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except OSError:
                pass


# ----------------------------------------------------------------------------
#  Иконки: встроенные (рисуются кодом), своя картинка, иконка файла
# ----------------------------------------------------------------------------
ICONS = [("computer", "Компьютер"), ("documents", "Документы"), ("downloads", "Загрузки"),
         ("settings", "Шестерёнка"), ("google", "Google"), ("calc", "Калькулятор"),
         ("folder", "Папка"), ("globe", "Глобус"), ("star", "Звезда"), ("paw", "Лапа"),
         ("terminal", "Терминал"), ("home", "Дом"), ("mail", "Почта"),
         ("music", "Музыка"), ("heart", "Сердце"), ("search", "Поиск")]
KNOWN_ICONS = {k for k, _ in ICONS}


def draw_paw(p, center, scale, color):
    """Отпечаток лапы: подушечка + 4 пальца."""
    p.save()
    p.translate(center)
    p.scale(scale, scale)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawEllipse(QRectF(-11, 0, 22, 17))
    for x, y, rot in ((-16, -5, -22), (-6, -14, -8), (6, -14, 8), (16, -5, 22)):
        p.save()
        p.translate(x, y)
        p.rotate(rot)
        p.drawEllipse(QRectF(-4.5, -6, 9, 12))
        p.restore()
    p.restore()


def draw_icon(p, key, rect, color, cut):
    """Встроенная иконка в квадрате rect. color — основной цвет, cut — цвет фона под иконкой."""
    if key not in KNOWN_ICONS:
        key = "star"
    p.save()
    p.translate(rect.topLeft())
    s = rect.width() / 48.0
    p.scale(s, s)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    if key == "computer":
        p.drawRoundedRect(QRectF(4, 6, 40, 27), 3, 3)
        p.drawRect(QRectF(20, 33, 8, 6))
        p.drawRoundedRect(QRectF(12, 38, 24, 4), 2, 2)
    elif key in ("folder", "documents", "downloads"):
        p.drawRoundedRect(QRectF(4, 8, 18, 10), 3, 3)
        p.drawRoundedRect(QRectF(4, 13, 40, 28), 3, 3)
        p.setBrush(cut)
        if key == "documents":
            for y, w in ((20, 26), (26, 26), (32, 16)):
                p.drawRoundedRect(QRectF(11, y, w, 3), 1.5, 1.5)
        elif key == "downloads":
            p.drawRect(QRectF(21, 19, 6, 10))
            p.drawPolygon(QPolygonF([QPointF(14, 27), QPointF(34, 27), QPointF(24, 36)]))
    elif key == "settings":
        p.translate(24, 24)
        for i in range(8):
            p.save()
            p.rotate(i * 45)
            p.drawRoundedRect(QRectF(-3.5, -21, 7, 10), 1.5, 1.5)
            p.restore()
        p.drawEllipse(QPointF(0, 0), 15, 15)
        p.setBrush(cut)
        p.drawEllipse(QPointF(0, 0), 6.5, 6.5)
    elif key == "google":
        p.drawRoundedRect(QRectF(4, 4, 40, 40), 10, 10)
        p.setPen(cut)
        f = QFont("Segoe UI")
        f.setPixelSize(28)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(4, 4, 40, 40), Qt.AlignCenter, "G")
    elif key == "calc":
        p.drawRoundedRect(QRectF(8, 4, 32, 40), 4, 4)
        p.setBrush(cut)
        p.drawRoundedRect(QRectF(13, 9, 22, 8), 1.5, 1.5)
        for r in range(3):
            for c in range(3):
                p.drawRoundedRect(QRectF(13 + c * 8, 21 + r * 7, 6, 5), 1, 1)
    elif key == "globe":
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 3.5))
        p.drawEllipse(QRectF(6, 6, 36, 36))
        p.drawEllipse(QRectF(16, 6, 16, 36))
        p.drawLine(QPointF(6, 24), QPointF(42, 24))
    elif key == "star":
        pts = []
        for i in range(10):
            r = 21 if i % 2 == 0 else 9
            a = math.radians(-90 + i * 36)
            pts.append(QPointF(24 + r * math.cos(a), 25 + r * math.sin(a)))
        p.drawPolygon(QPolygonF(pts))
    elif key == "paw":
        draw_paw(p, QPointF(24, 26), 1.1, color)
    elif key == "terminal":
        p.drawRoundedRect(QRectF(4, 8, 40, 32), 4, 4)
        pen = QPen(cut, 3.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(13, 18), QPointF(21, 24), QPointF(13, 30)]))
        p.drawLine(QPointF(25, 31), QPointF(35, 31))
    elif key == "home":
        p.drawPolygon(QPolygonF([QPointF(24, 6), QPointF(44, 24), QPointF(38, 24), QPointF(38, 42),
                                 QPointF(10, 42), QPointF(10, 24), QPointF(4, 24)]))
        p.setBrush(cut)
        p.drawRect(QRectF(20, 28, 8, 14))
    elif key == "mail":
        p.drawRoundedRect(QRectF(4, 10, 40, 28), 3, 3)
        p.setPen(QPen(cut, 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(8, 14), QPointF(24, 27), QPointF(40, 14)]))
    elif key == "music":
        p.drawEllipse(QRectF(8, 30, 14, 11))
        p.drawEllipse(QRectF(28, 26, 14, 11))
        p.drawRect(QRectF(18, 8, 4, 28))
        p.drawRect(QRectF(38, 5, 4, 27))
        p.drawPolygon(QPolygonF([QPointF(18, 8), QPointF(42, 4), QPointF(42, 11), QPointF(18, 15)]))
    elif key == "heart":
        path = QPainterPath()
        path.moveTo(24, 42)
        path.cubicTo(2, 28, 4, 8, 17, 8)
        path.cubicTo(21, 8, 24, 11, 24, 14)
        path.cubicTo(24, 11, 27, 8, 31, 8)
        path.cubicTo(44, 8, 46, 28, 24, 42)
        path.closeSubpath()
        p.drawPath(path)
    elif key == "search":
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 5))
        p.drawEllipse(QRectF(7, 7, 26, 26))
        p.setPen(QPen(color, 6, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(30, 30), QPointF(42, 42))
    p.restore()


_PIX_CACHE = {}


def _first_existing_path(target):
    """Путь к файлу из строки цели (в т.ч. из команды 'prog.exe аргументы')."""
    t = (target or "").strip()
    if not t:
        return None
    cands = [t.strip('"')]
    if t.startswith('"') and '"' in t[1:]:
        cands.append(t[1:t.index('"', 1)])
    else:
        cands.append(t.split(" ")[0])
    for c in cands:
        if c and os.path.exists(c):
            return c
    for c in cands:
        w = shutil.which(c) if c else None
        if w:
            return w
    return None


def custom_pixmap(item, size=96):
    """Картинка для иконок вида 'file:путь' и 'auto'; для встроенных возвращает None."""
    icon = item.get("icon", "")
    if not (icon.startswith("file:") or icon == "auto"):
        return None
    key = (icon, item.get("target", ""), size)
    if key in _PIX_CACHE:
        return _PIX_CACHE[key]
    pm = None
    try:
        if icon.startswith("file:"):
            img = QPixmap(icon[5:])
            if not img.isNull():
                pm = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        else:
            path = _first_existing_path(item.get("target", ""))
            if path:
                got = QFileIconProvider().icon(QFileInfo(path)).pixmap(size, size)
                pm = got if not got.isNull() else None
    except Exception:
        pm = None
    _PIX_CACHE[key] = pm
    return pm


def draw_item_icon(p, item, rect, color, cut):
    pm = custom_pixmap(item)
    if pm is not None:
        k = rect.width() / 96.0
        w, h = pm.width() * k, pm.height() * k
        target = QRectF(rect.x() + (rect.width() - w) / 2, rect.y() + (rect.height() - h) / 2, w, h)
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.drawPixmap(target, pm, QRectF(pm.rect()))
        p.restore()
    else:
        key = item.get("icon", "star")
        draw_icon(p, "star" if key.startswith("file:") or key == "auto" else key, rect, color, cut)


def item_preview(item, size=32, color=QColor(205, 200, 220), cut=QColor(38, 38, 42)):
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    draw_item_icon(p, item, QRectF(0, 0, size, size), color, cut)
    p.end()
    return pm


# ----------------------------------------------------------------------------
#  Диалоги
# ----------------------------------------------------------------------------
DIALOG_QSS = """
    QDialog { background:#1b1b1d; }
    QLabel, QCheckBox { color:#d0d0d0; }
    QLineEdit, QComboBox, QSpinBox { background:#262629; color:#eee; border:1px solid #3a3a3e;
                                     border-radius:6px; padding:6px; }
    QListWidget { background:#262629; color:#eee; border:1px solid #3a3a3e; border-radius:6px;
                  padding:4px; outline:0; }
    QListWidget::item { padding:6px; border-radius:6px; }
    QListWidget::item:selected { background:#b81c10; color:white; }
    QPushButton { background:#2d2d31; color:#eee; border:1px solid #3f3f44;
                  border-radius:6px; padding:6px 14px; }
    QPushButton:hover { background:#3a3a40; }
    QComboBox QAbstractItemView { background:#262629; color:#eee; selection-background-color:#b81c10; }
"""


class EditDialog(QDialog):
    def __init__(self, item):
        super().__init__()
        self.setWindowTitle("Изменить пункт меню")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setMinimumWidth(520)
        self.setStyleSheet(DIALOG_QSS)

        self.name = QLineEdit(item["name"])

        self.icon = QComboBox()
        for key, label in ICONS:
            self.icon.addItem(label, key)
        self.icon.addItem("Своя картинка…", "custom")
        self.icon.addItem("Иконка файла / программы (авто)", "auto")
        cur = item.get("icon", "star")
        path = ""
        if cur.startswith("file:"):
            cur, path = "custom", cur[5:]
        idx = self.icon.findData(cur)
        self.icon.setCurrentIndex(idx if idx >= 0 else self.icon.findData("star"))

        self.icon_path = QLineEdit(path)
        self.icon_path.setPlaceholderText("PNG / ICO / JPG …")
        b_img = QPushButton("Картинка…")
        b_img.clicked.connect(self._pick_image)
        self.icon_row = QWidget()
        irow = QHBoxLayout(self.icon_row)
        irow.setContentsMargins(0, 0, 0, 0)
        irow.addWidget(self.icon_path, 1)
        irow.addWidget(b_img)
        self.icon_row_label = QLabel("Файл иконки:")

        self.kind = QComboBox()
        self.kind.addItem("Открыть путь / файл / ссылку", "open")
        self.kind.addItem("Выполнить команду", "cmd")
        self.kind.setCurrentIndex(max(0, self.kind.findData(item.get("kind", "open"))))
        self.target = QLineEdit(item["target"])

        b_file = QPushButton("Файл…")
        b_dir = QPushButton("Папка…")
        b_file.clicked.connect(self._pick_file)
        b_dir.clicked.connect(self._pick_dir)
        row = QHBoxLayout()
        row.addWidget(self.target, 1)
        row.addWidget(b_file)
        row.addWidget(b_dir)

        form = QFormLayout()
        form.addRow("Название:", self.name)
        form.addRow("Иконка:", self.icon)
        form.addRow(self.icon_row_label, self.icon_row)
        form.addRow("Действие:", self.kind)
        form.addRow("Цель:", row)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Сохранить")
        bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)

        self.icon.currentIndexChanged.connect(self._sync_icon_row)
        self._sync_icon_row()

    def _sync_icon_row(self):
        custom = self.icon.currentData() == "custom"
        self.icon_row.setVisible(custom)
        self.icon_row_label.setVisible(custom)

    def _pick_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите картинку для иконки", "",
            "Изображения (*.png *.ico *.jpg *.jpeg *.bmp *.webp *.gif);;Все файлы (*)")
        if path:
            self.icon_path.setText(os.path.normpath(path))

    def _pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите файл или программу")
        if path:
            self.target.setText(os.path.normpath(path))
            self.kind.setCurrentIndex(self.kind.findData("open"))

    def _pick_dir(self):
        path = QFileDialog.getExistingDirectory(self, "Выберите папку")
        if path:
            self.target.setText(os.path.normpath(path))
            self.kind.setCurrentIndex(self.kind.findData("open"))

    def result_item(self):
        icon = self.icon.currentData()
        if icon == "custom":
            path = self.icon_path.text().strip()
            icon = f"file:{path}" if path else "star"
        return {"name": self.name.text().strip() or "Без названия",
                "icon": icon,
                "kind": self.kind.currentData(),
                "target": self.target.text().strip()}


class SettingsDialog(QDialog):
    """Количество секций (2-10), список пунктов, порядок, правка каждого."""

    def __init__(self, cfg):
        super().__init__()
        self.setWindowTitle("Настройки Radial Menu")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setMinimumSize(560, 480)
        self.setStyleSheet(DIALOG_QSS)
        self.items = normalize_items(cfg["items"])
        self.count = cfg["count"]

        self.spin = QSpinBox()
        self.spin.setRange(MIN_SECTORS, MAX_SECTORS)
        self.spin.setValue(self.count)
        self.spin.valueChanged.connect(self._on_count)

        top = QHBoxLayout()
        top.addWidget(QLabel("Количество секций:"))
        top.addWidget(self.spin)
        top.addStretch(1)

        self.list = QListWidget()
        self.list.setIconSize(QSize(32, 32))
        self.list.itemDoubleClicked.connect(lambda _: self._edit())

        b_edit = QPushButton("Изменить…")
        b_up = QPushButton("▲ Выше")
        b_down = QPushButton("▼ Ниже")
        b_reset = QPushButton("Сбросить")
        b_edit.clicked.connect(self._edit)
        b_up.clicked.connect(lambda: self._move(-1))
        b_down.clicked.connect(lambda: self._move(1))
        b_reset.clicked.connect(self._reset)
        side = QVBoxLayout()
        for b in (b_edit, b_up, b_down):
            side.addWidget(b)
        side.addStretch(1)
        side.addWidget(b_reset)

        mid = QHBoxLayout()
        mid.addWidget(self.list, 1)
        mid.addLayout(side)

        hint = QLabel("Двойной клик по пункту — изменить название, иконку и действие.")
        hint.setStyleSheet("color:#8a8a90;")

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Сохранить")
        bb.button(QDialogButtonBox.Cancel).setText("Отмена")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(mid, 1)
        lay.addWidget(hint)
        lay.addWidget(bb)
        self._refresh()
        self.list.setCurrentRow(0)

    def _refresh(self):
        row = self.list.currentRow()
        self.list.clear()
        for i in range(self.count):
            it = self.items[i]
            text = f"{i + 1}.  {it['name']}\n      {it['target'] or 'не задано'}"
            self.list.addItem(QListWidgetItem(QIcon(item_preview(it)), text))
        if self.count:
            self.list.setCurrentRow(min(max(row, 0), self.count - 1))

    def _on_count(self, v):
        self.count = v
        self._refresh()

    def _edit(self):
        row = self.list.currentRow()
        if row < 0:
            return
        dlg = EditDialog(self.items[row])
        if dlg.exec():
            _PIX_CACHE.clear()
            self.items[row] = dlg.result_item()
            self._refresh()
            self.list.setCurrentRow(row)

    def _move(self, d):
        row = self.list.currentRow()
        j = row + d
        if row < 0 or not (0 <= j < self.count):
            return
        self.items[row], self.items[j] = self.items[j], self.items[row]
        self._refresh()
        self.list.setCurrentRow(j)

    def _reset(self):
        self.items = normalize_items(DEFAULT_ITEMS)
        self.spin.setValue(DEFAULT_COUNT)
        self.count = DEFAULT_COUNT
        self._refresh()


# ----------------------------------------------------------------------------
#  Круговое меню
# ----------------------------------------------------------------------------
class RadialMenu(QWidget):
    SIZE = 660
    R_OUT = 268.0
    R_IN = 92.0

    # палитра по референсу: лавандово-белый мех, красные пятна, красный хвост и чубчик
    C_FUR_IN = QColor(251, 250, 254)
    C_FUR_OUT = QColor(214, 210, 229)
    C_CUT = QColor(230, 227, 240)            # цвет "дырок" в иконках на меху
    C_HOVER = QColor(150, 18, 14)            # тёмно-красный
    C_LINE = QColor(120, 108, 140, 120)
    C_OUTLINE = QColor(44, 30, 40, 230)
    C_ICON = QColor(112, 100, 132)
    C_TEXT = QColor(96, 14, 12)
    C_RED = QColor(184, 28, 16)
    C_RED_DK = QColor(128, 16, 12)
    C_SPOT_IN = QColor(196, 190, 212)        # серо-сиреневая серединка розетки

    def __init__(self, cfg, hook, notify, open_settings):
        super().__init__()
        self.cfg, self.hook, self.notify, self.open_settings = cfg, hook, notify, open_settings
        self.hover = None
        self._last_pos = None
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFixedSize(self.SIZE, self.SIZE)
        self._tail_pix = self._build_back()
        self._spots_pix = self._build_spots()
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(110)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    # ---- конфиг ----
    @property
    def n(self):
        return self.cfg["count"]

    def apply_config(self):
        """Вызывать после изменения количества секций или самих пунктов."""
        _PIX_CACHE.clear()
        self.hover = None
        self._spots_pix = self._build_spots()
        self.update()

    def _layout(self):
        """Радиус размещения, размер иконки, ширина подписи и размер шрифта — под число секций."""
        n = self.n
        rm = (self.R_OUT + self.R_IN) / 2 + (6 if n <= 6 else 14)
        arc = 2 * math.pi * rm / n
        isize = max(30.0, min(44.0, arc * 0.30))
        label_w = max(64.0, min(148.0, arc * 0.92))
        fsize = 10 if n <= 6 else (9 if n <= 8 else 8)
        return rm, isize, label_w, fsize

    # ---- показ / скрытие ----
    def popup(self, pos=None):
        pos = pos or QCursor.pos()
        self._last_pos = pos
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        g = screen.geometry()
        x = min(max(pos.x() - self.SIZE // 2, g.left()), g.right() - self.SIZE + 1)
        y = min(max(pos.y() - self.SIZE // 2, g.top()), g.bottom() - self.SIZE + 1)
        self.move(x, y)
        self.hover = None
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        try:
            user32.SetForegroundWindow(int(self.winId()))
        except Exception:
            pass
        self._anim.start()
        self.hover = self._index_at(self.mapFromGlobal(QCursor.pos()))
        self.update()

    def _close_menu(self):
        self.hook.menu_visible = False
        self.hide()

    def showEvent(self, e):
        self.hook.menu_visible = True
        super().showEvent(e)

    def hideEvent(self, e):
        self.hook.menu_visible = False
        super().hideEvent(e)

    @Slot()
    def on_show(self):
        self.popup()

    @Slot()
    def on_hide_toggle(self):
        self._close_menu()
        if self.cfg.get("pass_through", True):
            QTimer.singleShot(40, send_middle_click)

    # ---- геометрия ----
    def _index_at(self, pt):
        dx, dy = pt.x() - self.SIZE / 2, pt.y() - self.SIZE / 2
        r = math.hypot(dx, dy)
        if r < self.R_IN or r > self.R_OUT:
            return None
        span = 360.0 / self.n
        ang = math.degrees(math.atan2(dy, dx))        # 0 = вправо, -90 = вверх
        idx = int(((ang + 90 + span / 2) % 360) // span)   # сектор 0 — сверху, далее по часовой
        return min(idx, self.n - 1)

    def _sector_path(self, k):
        c = self.SIZE / 2
        span = 360.0 / self.n
        outer = QRectF(c - self.R_OUT, c - self.R_OUT, 2 * self.R_OUT, 2 * self.R_OUT)
        inner = QRectF(c - self.R_IN, c - self.R_IN, 2 * self.R_IN, 2 * self.R_IN)
        start = 90 - k * span - span / 2              # углы Qt: против часовой
        path = QPainterPath()
        path.arcMoveTo(outer, start)
        path.arcTo(outer, start, span)
        path.arcTo(inner, start + span, -span)
        path.closeSubpath()
        return path

    # ---- заготовки рисунка (рисуются один раз) ----
    def _new_pixmap(self):
        pm = QPixmap(self.SIZE * 2, self.SIZE * 2)
        pm.setDevicePixelRatio(2)
        pm.fill(Qt.transparent)
        return pm

    def _rosette(self, p, x, y, rr, rnd):
        """Красная розетка с серо-сиреневой серединкой."""
        p.setPen(Qt.NoPen)
        p.setBrush(self.C_SPOT_IN)
        p.drawEllipse(QPointF(x, y), rr * 0.7, rr * 0.7)
        pen = QPen(self.C_RED, max(2.4, rr * 0.3))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        n = rnd.choice((3, 4))
        start, span = rnd.uniform(0, 360), 360.0 / n
        for i in range(n):
            p.drawArc(QRectF(x - rr, y - rr, 2 * rr, 2 * rr),
                      int((start + i * span) * 16), int((span - 14) * 16))

    def _build_back(self):
        """Всё, что за диском: уши, красный чубчик и хвост с красным пушистым кончиком."""
        pm = self._new_pixmap()
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing)
        c = QPointF(self.SIZE / 2, self.SIZE / 2)
        R = self.R_OUT
        rnd = random.Random(5)
        outline = QPen(self.C_OUTLINE, 2.2)
        outline.setJoinStyle(Qt.RoundJoin)

        # уши
        ear = QPainterPath()
        ear.moveTo(-40, -(R - 26))
        ear.cubicTo(-52, -(R + 12), -30, -(R + 46), 0, -(R + 56))
        ear.cubicTo(30, -(R + 46), 52, -(R + 12), 40, -(R - 26))
        ear.closeSubpath()
        for ang in (-128, -52):
            p.save()
            p.translate(c)
            p.rotate(ang + 90)
            rim = QPen(self.C_RED, 6)
            rim.setJoinStyle(Qt.RoundJoin)
            p.setPen(rim)
            p.setBrush(QColor(234, 231, 243))
            p.drawPath(ear)
            p.save()
            p.translate(0, -(R - 26))
            p.scale(0.55, 0.6)
            p.translate(0, R - 26)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(160, 154, 182))
            p.drawPath(ear)
            p.restore()
            p.setPen(outline)
            p.setBrush(Qt.NoBrush)
            p.drawPath(ear)
            p.restore()

        # красный чубчик
        p.save()
        p.translate(c)
        pts = [(-70, -24), (-58, 10), (-46, -2), (-28, 30), (-14, 0), (4, 46), (18, 4),
               (36, 32), (46, 0), (60, 14), (66, -4), (72, -24)]
        p.setPen(outline)
        p.setBrush(self.C_RED)
        p.drawPolygon(QPolygonF([QPointF(x, -(R + h)) for x, h in pts]))
        p.setPen(QPen(self.C_RED_DK, 2.2, Qt.SolidLine, Qt.RoundCap))
        for x, h in ((-28, 30), (4, 46), (36, 32)):
            p.drawLine(QPointF(x * 0.9, -(R - 8)), QPointF(x, -(R + h - 8)))
        p.restore()

        # хвост: бледный, с розетками, заканчивается красным пушистым шаром
        cx = cy = self.SIZE / 2
        a0, a1 = 160.0, 8.0

        def pt(t, off):
            a = math.radians(a0 + (a1 - a0) * t)
            tuck = 40 * max(0.0, 1 - t / 0.16) ** 1.5      # у основания хвост прячется под меню
            r = R + 12 - tuck + off * 22 * (1 - 0.25 * t)
            return QPointF(cx + r * math.cos(a), cy + r * math.sin(a))

        def strip(t0, t1, n):
            ts = [t0 + (t1 - t0) * i / n for i in range(n + 1)]
            return QPolygonF([pt(t, 1) for t in ts] + [pt(t, -1) for t in reversed(ts)])

        p.setPen(outline)
        p.setBrush(QColor(236, 234, 245))
        p.drawPolygon(strip(0, 0.93, 90))
        for i, t in enumerate((0.20, 0.32, 0.44, 0.56, 0.68, 0.80)):
            q = pt(t, 0.35 if i % 2 else -0.35)
            self._rosette(p, q.x(), q.y(), 7.0, rnd)

        tip = pt(0.93, 0)
        ball = []
        n = 26
        for i in range(n):
            a = 2 * math.pi * i / n
            r = 36 + (6 if i % 2 else -1) + rnd.uniform(-2, 2)
            ball.append(QPointF(tip.x() + r * math.cos(a), tip.y() + r * math.sin(a)))
        p.setPen(outline)
        p.setBrush(self.C_RED)
        p.drawPolygon(QPolygonF(ball))
        p.setPen(QPen(self.C_RED_DK, 2.2, Qt.SolidLine, Qt.RoundCap))
        for _ in range(6):
            a = rnd.uniform(0, 2 * math.pi)
            d = QPointF(math.cos(a), math.sin(a))
            p.drawLine(tip + d * 10, tip + d * 28)
        p.end()
        return pm

    def _build_spots(self):
        """Розетки, красные полоски и пятнышки (с обходом иконок, подписей и разделителей)."""
        pm = self._new_pixmap()
        p = QPainter(pm)
        p.setRenderHints(QPainter.Antialiasing)
        c = QPointF(self.SIZE / 2, self.SIZE / 2)
        n = self.n
        span = 360.0 / n
        ring = QPainterPath()
        ring.setFillRule(Qt.OddEvenFill)
        ring.addEllipse(c, self.R_OUT - 6, self.R_OUT - 6)
        ring.addEllipse(c, self.R_IN + 6, self.R_IN + 6)
        p.setClipPath(ring)

        rm, isize, label_w, _ = self._layout()
        hw, hh = label_w / 2 + 4, (isize + 26) / 2 + 4
        boxes = []                                       # прямоугольники "иконка + подпись"
        for k in range(n):
            a = math.radians(-90 + k * span)
            boxes.append((c.x() + rm * math.cos(a), c.y() + rm * math.sin(a) + (38 - isize) / 2))

        def free(x, y, rad):
            for bx, by in boxes:
                if abs(x - bx) < hw + rad and abs(y - by) < hh + rad:
                    return False
            dx, dy = x - c.x(), y - c.y()
            r = math.hypot(dx, dy)
            d = (math.degrees(math.atan2(dy, dx)) + 90 + span / 2) % span
            return math.radians(min(d, span - d)) * r > rad + 6

        rnd = random.Random(11)

        # красные полоски у края (как на лапах у референса)
        stripe = QPen(self.C_RED, 4.2)
        stripe.setCapStyle(Qt.RoundCap)
        p.setPen(stripe)
        p.setBrush(Qt.NoBrush)
        arcs = ((self.R_OUT - 20, 16), (self.R_OUT - 31, 12), (self.R_OUT - 42, 8))

        def stripe_ok(ac):
            for rad, _sp in arcs[::2]:
                for da in (-9, 0, 9):
                    a = math.radians(ac + da)
                    if not free(c.x() + rad * math.cos(a), c.y() + rad * math.sin(a), 3):
                        return False
            return True

        for k in range(n):
            base = -90 + k * span
            offs = [i * 0.1 * span for i in range(-4, 5)]
            rnd.shuffle(offs)
            for off in offs:
                if stripe_ok(base + off):
                    for j, (rad, sp) in enumerate(arcs):
                        st = base + off - sp / 2 + j * 2
                        p.drawArc(QRectF(c.x() - rad, c.y() - rad, 2 * rad, 2 * rad),
                                  int(-(st + sp) * 16), int(sp * 16))
                    break

        placed = []
        tries = 0
        while len(placed) < 28 and tries < 6000:
            tries += 1
            r = rnd.uniform(self.R_IN + 16, self.R_OUT - 50)
            a = rnd.uniform(0, 2 * math.pi)
            x, y, rr = c.x() + r * math.cos(a), c.y() + r * math.sin(a), rnd.uniform(14, 22)
            if not free(x, y, rr):
                continue
            if any(math.hypot(x - px, y - py) < rr + pr + 10 for px, py, pr in placed):
                continue
            placed.append((x, y, rr))
        for x, y, rr in placed:
            self._rosette(p, x, y, rr, rnd)

        # мелкие красные пятнышки
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(184, 28, 16, 190))
        for _ in range(70):
            r = rnd.uniform(self.R_IN + 10, self.R_OUT - 50)
            a = rnd.uniform(0, 2 * math.pi)
            x, y, rad = c.x() + r * math.cos(a), c.y() + r * math.sin(a), rnd.uniform(2, 3.6)
            if free(x, y, rad) and all(math.hypot(x - px, y - py) > pr + rad + 6 for px, py, pr in placed):
                p.drawEllipse(QPointF(x, y), rad, rad)
        p.end()
        return pm

    # ---- рисование ----
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))   # ловим клики мимо круга
        p.drawPixmap(0, 0, self._tail_pix)
        c = QPointF(self.SIZE / 2, self.SIZE / 2)
        n = self.n
        span = 360.0 / n

        grad = QRadialGradient(c, self.R_OUT)
        grad.setColorAt(0.25, self.C_FUR_IN)
        grad.setColorAt(1.0, self.C_FUR_OUT)
        p.setPen(QPen(self.C_OUTLINE, 2.4))
        p.setBrush(QBrush(grad))
        p.drawEllipse(c, self.R_OUT, self.R_OUT)

        if self.hover is not None:
            p.setPen(Qt.NoPen)
            p.setBrush(self.C_HOVER)
            p.drawPath(self._sector_path(self.hover))

        pen = QPen(self.C_LINE, 2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        for k in range(n):
            a = math.radians(-90 - span / 2 + k * span)
            d = QPointF(math.cos(a), math.sin(a))
            p.drawLine(c + d * self.R_IN, c + d * self.R_OUT)

        p.drawPixmap(0, 0, self._spots_pix)

        items = self.cfg["items"]
        rm, isize, label_w, fsize = self._layout()
        label_font = QFont("Segoe UI", fsize)
        label_font.setWeight(QFont.DemiBold)
        fm = QFontMetrics(label_font)
        white = QColor(255, 255, 255)
        for k in range(n):
            it = items[k]
            a = math.radians(-90 + k * span)
            pos = c + QPointF(math.cos(a), math.sin(a)) * rm
            active = (k == self.hover)
            draw_item_icon(p, it, QRectF(pos.x() - isize / 2, pos.y() - isize + 6, isize, isize),
                           white if active else self.C_ICON, self.C_HOVER if active else self.C_CUT)
            p.setFont(label_font)
            p.setPen(white if active else self.C_TEXT)
            text = fm.elidedText(it["name"], Qt.ElideRight, int(label_w - 4))
            p.drawText(QRectF(pos.x() - label_w / 2, pos.y() + 10, label_w, 22), Qt.AlignCenter, text)

        # центр: светлая "грудка" с красным отпечатком лапы
        p.setPen(QPen(self.C_OUTLINE, 3))
        p.setBrush(QColor(253, 252, 255))
        p.drawEllipse(c, self.R_IN - 2, self.R_IN - 2)
        p.setPen(QPen(QColor(184, 28, 16, 150), 1.6))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, self.R_IN - 9, self.R_IN - 9)
        draw_paw(p, QPointF(c.x(), c.y() + 4), 2.3, QColor(184, 28, 16, 36))

        small = QFont("Segoe UI", 9)
        small.setLetterSpacing(QFont.AbsoluteSpacing, 3)
        p.setFont(small)
        p.setPen(QColor(146, 124, 140))
        num = f"{self.hover + 1:02d}" if self.hover is not None else "––"
        p.drawText(QRectF(c.x() - 80, c.y() - 36, 160, 20), Qt.AlignCenter, f"{num} / {n:02d}")

        big = QFont("Segoe UI", 13)
        big.setBold(True)
        p.setFont(big)
        p.setPen(QColor(110, 12, 10))
        title = items[self.hover]["name"] if self.hover is not None else "Меню"
        title = QFontMetrics(big).elidedText(title, Qt.ElideRight, 142)
        p.drawText(QRectF(c.x() - 75, c.y() - 14, 150, 28), Qt.AlignCenter, title)

        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor(150, 130, 146))
        hint = "ПКМ — изменить" if self.hover is not None else "ПКМ — настройки"
        p.drawText(QRectF(c.x() - 75, c.y() + 16, 150, 20), Qt.AlignCenter, hint)

    # ---- события ----
    def mouseMoveEvent(self, e):
        idx = self._index_at(e.position())
        if idx != self.hover:
            self.hover = idx
            self.update()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def mousePressEvent(self, e):
        idx = self._index_at(e.position())
        dist = math.hypot(e.position().x() - self.SIZE / 2, e.position().y() - self.SIZE / 2)
        if e.button() == Qt.LeftButton:
            if idx is not None:
                self._activate(idx)
            elif dist > self.R_OUT:
                self._close_menu()
        elif e.button() == Qt.RightButton:
            if idx is not None:
                self._edit(idx)
            elif dist < self.R_IN:
                self._settings()

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self._close_menu()
        elif Qt.Key_1 <= k <= Qt.Key_9 and k - Qt.Key_1 < self.n:
            self._activate(k - Qt.Key_1)
        elif k == Qt.Key_0 and self.n >= 10:
            self._activate(9)

    def _activate(self, idx):
        item = self.cfg["items"][idx]
        self._close_menu()
        if not item.get("target"):
            self.notify(f"Пункт «{item['name']}» не настроен. ПКМ по сектору — изменить.")
            return
        try:
            run_item(item)
        except Exception as ex:
            self.notify(f"Не удалось выполнить «{item['name']}»: {ex}")

    def _edit(self, idx):
        self._close_menu()
        dlg = EditDialog(self.cfg["items"][idx])
        if dlg.exec():
            self.cfg["items"][idx] = dlg.result_item()
            save_config(self.cfg)
            self.apply_config()
        self.popup(self._last_pos)

    def _settings(self):
        self._close_menu()
        self.open_settings()
        self.popup(self._last_pos)


# ----------------------------------------------------------------------------
#  Трей и запуск
# ----------------------------------------------------------------------------
def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def make_tray_icon():
    ico = resource_path("icon.ico")          # своя иконка, если лежит рядом / вшита в exe
    if os.path.exists(ico):
        return QIcon(ico)
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(44, 30, 40), 3))
    p.setBrush(QColor(240, 238, 248))
    p.drawEllipse(3, 3, 58, 58)
    draw_paw(p, QPointF(32, 35), 1.25, QColor(184, 28, 16))
    p.end()
    return QIcon(pm)


def main():
    mutex = kernel32.CreateMutexW(None, False, "Local\\RadialMenuWheel_single_instance")
    if ctypes.get_last_error() == 183:        # ERROR_ALREADY_EXISTS
        return
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP_NAME)

    cfg = load_config()
    hook = MouseHook()
    tray = QSystemTrayIcon(make_tray_icon())
    tray.setToolTip("Radial Menu — клик колёсиком")

    def open_settings():
        menu._close_menu()
        dlg = SettingsDialog(cfg)
        if dlg.exec():
            cfg["count"] = dlg.count
            cfg["items"] = dlg.items
            save_config(cfg)
            menu.apply_config()

    menu = RadialMenu(cfg, hook, lambda text: tray.showMessage("Radial Menu", text), open_settings)
    hook.show_requested.connect(menu.on_show)
    hook.hide_requested.connect(menu.on_hide_toggle)

    def reset_items():
        cfg.update(items=normalize_items(DEFAULT_ITEMS), count=DEFAULT_COUNT)
        save_config(cfg)
        menu.apply_config()

    tmenu = QMenu()
    a_show = QAction("Показать меню", tmenu)
    a_show.triggered.connect(lambda: menu.popup())
    a_set = QAction("Настройки…", tmenu)
    a_set.triggered.connect(open_settings)
    a_pass = QAction("Второй клик колёсика передавать приложению", tmenu, checkable=True)
    a_pass.setChecked(cfg.get("pass_through", True))
    a_pass.toggled.connect(lambda v: (cfg.update(pass_through=v), save_config(cfg)))
    a_auto = QAction("Запускать вместе с Windows", tmenu, checkable=True)
    a_auto.setChecked(autostart_enabled())
    a_auto.toggled.connect(lambda v: set_autostart(v))
    a_reset = QAction("Сбросить пункты по умолчанию", tmenu)
    a_reset.triggered.connect(reset_items)
    a_quit = QAction("Выход", tmenu)
    a_quit.triggered.connect(lambda: (hook.stop(), app.quit()))
    for a in (a_show, a_set, a_pass, a_auto, a_reset):
        tmenu.addAction(a)
    tmenu.addSeparator()
    tmenu.addAction(a_quit)
    tray.setContextMenu(tmenu)
    tray.show()

    hook.start()
    code = app.exec()
    hook.stop()
    del mutex
    sys.exit(code)


if __name__ == "__main__":
    main()
