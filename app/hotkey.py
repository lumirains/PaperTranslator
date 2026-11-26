"""全局快捷键：Win32 RegisterHotKey + Qt 原生事件过滤。

选它而不是 pynput 的原因：
- 零第三方依赖，MIT 项目无 LGPL 负担；
- WM_HOTKEY 由 Qt 事件循环派发，回调天然在主线程，不需要跨线程发信号；
- 不受输入法和焦点影响。
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal
from PySide6.QtWidgets import QApplication

log = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_HOTKEY_ID = 0xB001

_MODIFIER_TOKENS = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "meta": MOD_WIN,
}

_SPECIAL_KEYS = {
    "space": 0x20,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "backspace": 0x08,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
}


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", wintypes.DWORD),
        ("pt_x", wintypes.LONG),
        ("pt_y", wintypes.LONG),
    ]


def parse_hotkey(text: str) -> tuple[int, int]:
    """把 "alt+q" 解析成 (modifiers, virtual_key)。非法输入抛 ValueError。"""
    raw = (text or "").strip().lower().replace(" ", "")
    if not raw:
        raise ValueError("快捷键不能为空")

    parts = raw.split("+")
    if len(parts) < 2:
        raise ValueError("快捷键至少需要一个修饰键，例如 alt+q")

    modifiers = 0
    key_token = ""
    for token in parts:
        if not token:
            raise ValueError("快捷键格式错误")
        if token in _MODIFIER_TOKENS:
            modifiers |= _MODIFIER_TOKENS[token]
        elif key_token:
            raise ValueError("快捷键只能包含一个主键")
        else:
            key_token = token

    if not modifiers:
        raise ValueError("快捷键至少需要一个修饰键")
    if not key_token:
        raise ValueError("缺少主键")

    if len(key_token) == 1 and key_token.isalnum():
        vk = ord(key_token.upper())
    elif key_token.startswith("f") and key_token[1:].isdigit():
        number = int(key_token[1:])
        if not 1 <= number <= 12:
            raise ValueError("功能键只支持 F1~F12")
        vk = 0x70 + number - 1
    elif key_token in _SPECIAL_KEYS:
        vk = _SPECIAL_KEYS[key_token]
    else:
        raise ValueError(f"不支持的按键：{key_token}")

    return modifiers, vk


def normalize_hotkey(text: str) -> str:
    """规范化显示形式，例如 "ALT+Q" -> "Alt+Q"。"""
    modifiers, vk = parse_hotkey(text)
    order = [(MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"), (MOD_WIN, "Win")]
    parts = [label for flag, label in order if modifiers & flag]
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        parts.append(chr(vk))
    elif 0x70 <= vk <= 0x7B:
        parts.append(f"F{vk - 0x70 + 1}")
    else:
        reverse = {value: key for key, value in _SPECIAL_KEYS.items()}
        parts.append(reverse.get(vk, "?").capitalize())
    return "+".join(parts)


class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey) -> None:
        super().__init__()
        self._on_hotkey = on_hotkey

    def nativeEventFilter(self, event_type, message):  # noqa: N802 (Qt 命名)
        try:
            if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = ctypes.cast(int(message), ctypes.POINTER(_MSG)).contents
                if msg.message == WM_HOTKEY and int(msg.wParam) == _HOTKEY_ID:
                    self._on_hotkey()
                    return True, 0
        except Exception as exc:  # 事件过滤里绝不能抛
            log.error("热键事件处理异常：%s", exc)
        return False, 0


class HotkeyManager(QObject):
    """注册 / 注销全局热键，支持运行期改键。"""

    activated = Signal()
    error = Signal(str)
    registered = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.RegisterHotKey.argtypes = [
            wintypes.HWND,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.UINT,
        ]
        self._user32.RegisterHotKey.restype = wintypes.BOOL
        self._user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.UnregisterHotKey.restype = wintypes.BOOL

        self._filter = _HotkeyFilter(self.activated.emit)
        self._installed = False
        self._current: str = ""

    # ---------------------------------------------------------- 生命周期
    def _ensure_filter(self) -> None:
        if self._installed:
            return
        app = QApplication.instance()
        if app is None:
            raise RuntimeError("QApplication 尚未创建")
        app.installNativeEventFilter(self._filter)
        self._installed = True

    def _register(self, modifiers: int, vk: int) -> bool:
        ok = self._user32.RegisterHotKey(None, _HOTKEY_ID, modifiers | MOD_NOREPEAT, vk)
        if not ok:
            err = ctypes.get_last_error()
            log.error("RegisterHotKey 失败，错误码 %s", err)
        return bool(ok)

    def _unregister(self) -> None:
        self._user32.UnregisterHotKey(None, _HOTKEY_ID)

    # ---------------------------------------------------------- 对外接口
    def bind(self, hotkey: str) -> bool:
        """注册或改绑热键。成功返回 True；失败保留原绑定向 error 发消息。"""
        try:
            modifiers, vk = parse_hotkey(hotkey)
        except ValueError as exc:
            self.error.emit(str(exc))
            return False

        self._ensure_filter()
        previous = self._current

        if previous:
            self._unregister()

        if not self._register(modifiers, vk):
            if previous:
                old_mods, old_vk = parse_hotkey(previous)
                self._register(old_mods, old_vk)
                self._current = previous
            self.error.emit(f"快捷键 {normalize_hotkey(hotkey)} 被其他程序占用，注册失败")
            return False

        self._current = hotkey
        log.info("全局热键已注册：%s", normalize_hotkey(hotkey))
        self.registered.emit(normalize_hotkey(hotkey))
        return True

    def unbind(self) -> None:
        if self._current:
            self._unregister()
            self._current = ""
        if self._installed:
            app = QApplication.instance()
            if app is not None:
                app.removeNativeEventFilter(self._filter)
            self._installed = False

    @property
    def current(self) -> str:
        return self._current
