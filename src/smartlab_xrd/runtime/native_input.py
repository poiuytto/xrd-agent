from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

from ..domain.models import ActionCommand
from .executor import RuntimeBackend


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_ulonglong)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_ulonglong)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


class WindowsInputBackend(RuntimeBackend):
    """Minimal native SendInput backend; no dependency on the old GUI Runtime."""

    INPUT_MOUSE = 0
    INPUT_KEYBOARD = 1
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004

    _VK = {
        "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11,
        "alt": 0x12, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "left": 0x25,
        "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
        "delete": 0x2E, "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
        "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78,
        "f10": 0x79, "f11": 0x7A, "f12": 0x7B, "win": 0x5B, "windows": 0x5B,
        "meta": 0x5B, "command": 0x5B,
    }

    def __init__(self, *, inter_action_delay: float = 0.05) -> None:
        if os.name != "nt":
            raise RuntimeError("WindowsInputBackend is available only on Windows")
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self.user32.SetCursorPos.restype = wintypes.BOOL
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        self.user32.SendInput.restype = wintypes.UINT
        self.inter_action_delay = inter_action_delay

    def execute(self, command: ActionCommand, point_px: tuple[int, int] | None) -> None:
        if command.type in {"click", "double_click"}:
            if point_px is None:
                raise ValueError("click requires a pixel point")
            self._click(point_px, double=command.type == "double_click")
        elif command.type == "type_text":
            self._type_text(str(command.payload.get("text", "")))
        elif command.type == "press":
            self._press(str(command.payload["key"]))
        elif command.type == "hotkey":
            self._hotkey([str(key) for key in command.payload["keys"]])
        else:
            raise ValueError(f"unsupported Windows input action: {command.type}")
        time.sleep(self.inter_action_delay)

    def _click(self, point: tuple[int, int], *, double: bool) -> None:
        if not self.user32.SetCursorPos(*point):
            raise ctypes.WinError(ctypes.get_last_error())
        count = 2 if double else 1
        for _ in range(count):
            self._mouse(self.MOUSEEVENTF_LEFTDOWN)
            self._mouse(self.MOUSEEVENTF_LEFTUP)
            if double:
                time.sleep(0.08)

    def _mouse(self, flags: int) -> None:
        value = _INPUT(type=self.INPUT_MOUSE, mi=_MOUSEINPUT(0, 0, 0, flags, 0, 0))
        self._send(value)

    def _type_text(self, text: str) -> None:
        for character in text:
            self._key_unicode(ord(character), False)
            self._key_unicode(ord(character), True)

    def _press(self, key: str) -> None:
        vk = self._virtual_key(key)
        self._key_vk(vk, False)
        self._key_vk(vk, True)

    def _hotkey(self, keys: list[str]) -> None:
        if not keys:
            raise ValueError("hotkey requires at least one key")
        virtual_keys = [self._virtual_key(key) for key in keys]
        for vk in virtual_keys:
            self._key_vk(vk, False)
        for vk in reversed(virtual_keys):
            self._key_vk(vk, True)

    def _virtual_key(self, key: str) -> int:
        normalized = key.strip().casefold()
        if normalized in self._VK:
            return self._VK[normalized]
        if len(key) == 1 and key.isalnum():
            return ord(key.upper())
        raise ValueError(f"unsupported virtual key: {key}")

    def _key_unicode(self, scan: int, key_up: bool) -> None:
        flags = self.KEYEVENTF_UNICODE | (self.KEYEVENTF_KEYUP if key_up else 0)
        self._send(_INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(0, scan, flags, 0, 0)))

    def _key_vk(self, vk: int, key_up: bool) -> None:
        flags = self.KEYEVENTF_KEYUP if key_up else 0
        self._send(_INPUT(type=self.INPUT_KEYBOARD, ki=_KEYBDINPUT(vk, 0, flags, 0, 0)))

    def _send(self, value: _INPUT) -> None:
        sent = self.user32.SendInput(1, ctypes.byref(value), ctypes.sizeof(_INPUT))
        if sent != 1:
            raise ctypes.WinError(ctypes.get_last_error())
