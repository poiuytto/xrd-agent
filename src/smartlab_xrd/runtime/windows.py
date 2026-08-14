from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from dataclasses import dataclass


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("ptMinPosition", wintypes.POINT),
        ("ptMaxPosition", wintypes.POINT),
        ("rcNormalPosition", wintypes.RECT),
    ]


@dataclass(frozen=True)
class WindowSnapshot:
    handle: int | None
    rect_px: tuple[int, int, int, int]
    foreground: bool = True
    dpi: int = 96
    occlusion_ratio: float = 0.0
    title: str = ""
    process_id: int | None = None
    maximized: bool = False
    normal_rect_px: tuple[int, int, int, int] | None = None


class WindowProvider:
    """Small seam for native window enumeration; production adapters can use Win32/UIA."""

    def locate(self, target: str) -> WindowSnapshot:
        raise NotImplementedError


class FocusLease:
    """Temporarily foreground a target while preserving the user's active window."""

    def ensure(self) -> bool:
        raise NotImplementedError

    def restore(self) -> None:
        raise NotImplementedError


class WindowFocusManager:
    def borrow(self, target: str) -> FocusLease:
        raise NotImplementedError


class StaticWindowProvider(WindowProvider):
    def __init__(self, snapshot: WindowSnapshot) -> None:
        self.snapshot = snapshot

    def locate(self, target: str) -> WindowSnapshot:
        return self.snapshot


class Win32WindowProvider(WindowProvider):
    """Locate SmartLab by its live top-level window instead of screen coordinates."""

    GW_HWNDPREV = 3
    GA_ROOT = 2
    SM_XVIRTUALSCREEN = 76
    SM_YVIRTUALSCREEN = 77
    SM_CXVIRTUALSCREEN = 78
    SM_CYVIRTUALSCREEN = 79

    def __init__(self, *, title_contains: str = "SmartLab Studio", class_name: str | None = None) -> None:
        if os.name != "nt":
            raise RuntimeError("Win32WindowProvider is available only on Windows")
        self.title_contains = title_contains.casefold()
        self.class_name = class_name.casefold() if class_name else None
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._make_process_dpi_aware()
        self.user32.EnumWindows.argtypes = [ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM]
        self.user32.EnumWindows.restype = wintypes.BOOL
        self.user32.IsWindowVisible.argtypes = [wintypes.HWND]
        self.user32.IsWindowVisible.restype = wintypes.BOOL
        self.user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self.user32.GetWindowTextLengthW.restype = ctypes.c_int
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetWindowTextW.restype = ctypes.c_int
        self.user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetClassNameW.restype = ctypes.c_int
        self.user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user32.GetWindowRect.restype = wintypes.BOOL
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.IsZoomed.argtypes = [wintypes.HWND]
        self.user32.IsZoomed.restype = wintypes.BOOL
        self.user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WINDOWPLACEMENT)]
        self.user32.GetWindowPlacement.restype = wintypes.BOOL
        self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetWindow.restype = wintypes.HWND
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self.user32.GetSystemMetrics.restype = ctypes.c_int
        self._enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _make_process_dpi_aware(self) -> None:
        set_context = getattr(self.user32, "SetProcessDpiAwarenessContext", None)
        if set_context is not None:
            set_context.argtypes = [ctypes.c_void_p]
            set_context.restype = wintypes.BOOL
            # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4.
            if set_context(ctypes.c_void_p(-4 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1))):
                return
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
            shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass

    def locate(self, target: str) -> WindowSnapshot:
        requested = (target or self.title_contains).casefold()
        matches: list[tuple[int, int, int, str, str]] = []
        foreground_hwnd = int(self.user32.GetForegroundWindow() or 0)

        def callback(hwnd: int, _lparam: int) -> bool:
            if not self.user32.IsWindowVisible(hwnd):
                return True
            title = self._text(hwnd)
            class_name = self._class(hwnd)
            rank = _title_match_rank(title, requested)
            if rank and (self.class_name is None or self.class_name == class_name.casefold()):
                matches.append((rank, int(hwnd == foreground_hwnd), hwnd, title, class_name))
            return True

        self.user32.EnumWindows(self._enum_proc_type(callback), 0)
        if not matches:
            raise RuntimeError(f"SmartLab window not found: {target or self.title_contains}")
        _rank, _foreground, hwnd, title, _class_name = max(matches, key=lambda item: (item[0], item[1]))
        rect = self._rect(hwnd)
        if rect[2] <= rect[0] or rect[3] <= rect[1]:
            raise RuntimeError(f"SmartLab window has invalid bounds: {rect}")
        process_id = self._process_id(hwnd)
        foreground = self._belongs_to_foreground(hwnd, process_id)
        placement = _WINDOWPLACEMENT()
        placement.length = ctypes.sizeof(_WINDOWPLACEMENT)
        if not self.user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
            raise ctypes.WinError(ctypes.get_last_error())
        normal = placement.rcNormalPosition
        return WindowSnapshot(
            handle=int(hwnd),
            rect_px=rect,
            foreground=foreground,
            dpi=self._dpi(hwnd),
            occlusion_ratio=self._occlusion_ratio(hwnd, rect, process_id, foreground),
            title=title,
            process_id=process_id,
            maximized=bool(self.user32.IsZoomed(hwnd)),
            normal_rect_px=(normal.left, normal.top, normal.right, normal.bottom),
        )

    def _text(self, hwnd: int) -> str:
        length = self.user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        self.user32.GetWindowTextW(hwnd, buffer, len(buffer))
        return buffer.value

    def _class(self, hwnd: int) -> str:
        buffer = ctypes.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, buffer, len(buffer))
        return buffer.value

    def _rect(self, hwnd: int) -> tuple[int, int, int, int]:
        rect = wintypes.RECT()
        if not self.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise ctypes.WinError(ctypes.get_last_error())
        return (rect.left, rect.top, rect.right, rect.bottom)

    def _process_id(self, hwnd: int) -> int:
        process_id = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        return int(process_id.value)

    def _dpi(self, hwnd: int) -> int:
        get_dpi = getattr(self.user32, "GetDpiForWindow", None)
        if get_dpi is None:
            return 96
        get_dpi.argtypes = [wintypes.HWND]
        get_dpi.restype = wintypes.UINT
        return int(get_dpi(hwnd) or 96)

    def _belongs_to_foreground(self, hwnd: int, process_id: int) -> bool:
        foreground = self.user32.GetForegroundWindow()
        if not foreground:
            return False
        root = self.user32.GetAncestor(foreground, self.GA_ROOT)
        if root == hwnd:
            return True
        return self._process_id(foreground) == process_id

    def _occlusion_ratio(self, hwnd: int, rect: tuple[int, int, int, int], process_id: int, foreground: bool) -> float:
        if not foreground:
            return 1.0
        left, top, right, bottom = rect
        area = max(1, (right - left) * (bottom - top))
        covered = 0
        above = self.user32.GetWindow(hwnd, self.GW_HWNDPREV)
        while above:
            if self.user32.IsWindowVisible(above) and self._process_id(above) != process_id:
                other = self._rect(above)
                covered += max(0, min(right, other[2]) - max(left, other[0])) * max(0, min(bottom, other[3]) - max(top, other[1]))
            above = self.user32.GetWindow(above, self.GW_HWNDPREV)
        return _normalize_occlusion_ratio(covered / area)


class _Win32FocusLease(FocusLease):
    def __init__(self, manager: "Win32FocusManager", target: str, restore_handle: int) -> None:
        self.manager = manager
        self.target = target
        self.restore_handle = restore_handle

    def ensure(self) -> bool:
        if self.manager.target_is_foreground(self.target):
            return True
        current = self.manager.foreground_handle()
        if current:
            # If the user changes applications during SmartLab's settle delay,
            # restore this latest window instead of the one active at lease start.
            self.restore_handle = current
        return self.manager.activate_target(self.target)

    def restore(self) -> None:
        if not self.restore_handle or not self.manager.target_is_foreground(self.target):
            return
        self.manager.activate_handle(self.restore_handle)


class Win32FocusManager(WindowFocusManager):
    """Borrow foreground focus for native input/capture, then give it back."""

    SW_RESTORE = 9

    def __init__(self, provider: Win32WindowProvider, *, focus_target=None) -> None:
        self.provider = provider
        self.user32 = provider.user32
        self.focus_target = focus_target
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32.IsWindow.argtypes = [wintypes.HWND]
        self.user32.IsWindow.restype = wintypes.BOOL
        self.user32.IsIconic.argtypes = [wintypes.HWND]
        self.user32.IsIconic.restype = wintypes.BOOL
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.ShowWindow.restype = wintypes.BOOL
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.user32.BringWindowToTop.argtypes = [wintypes.HWND]
        self.user32.BringWindowToTop.restype = wintypes.BOOL
        self.user32.SetActiveWindow.argtypes = [wintypes.HWND]
        self.user32.SetActiveWindow.restype = wintypes.HWND
        self.user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        self.user32.AttachThreadInput.restype = wintypes.BOOL
        self.kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    def borrow(self, target: str) -> FocusLease:
        return _Win32FocusLease(self, target, self.foreground_handle())

    def foreground_handle(self) -> int:
        return int(self.user32.GetForegroundWindow() or 0)

    def target_is_foreground(self, target: str) -> bool:
        try:
            return self.provider.locate(target).foreground
        except Exception:
            return False

    def activate_target(self, target: str) -> bool:
        try:
            snapshot = self.provider.locate(target)
        except Exception:
            return False
        if snapshot.foreground:
            return True
        if self.focus_target is not None:
            try:
                if self.focus_target(target) and self.target_is_foreground(target):
                    return True
            except Exception:
                pass
        if snapshot.handle is None:
            return False
        self.activate_handle(snapshot.handle)
        for _attempt in range(4):
            if self.target_is_foreground(target):
                return True
            time.sleep(0.025)
        return False

    def activate_handle(self, handle: int) -> bool:
        if not handle or not self.user32.IsWindow(handle):
            return False
        foreground = self.foreground_handle()
        current_thread = int(self.kernel32.GetCurrentThreadId())
        foreground_thread = int(self.user32.GetWindowThreadProcessId(foreground, None)) if foreground else 0
        target_thread = int(self.user32.GetWindowThreadProcessId(handle, None))
        attached: list[int] = []
        try:
            for thread_id in {foreground_thread, target_thread}:
                if thread_id and thread_id != current_thread and self.user32.AttachThreadInput(current_thread, thread_id, True):
                    attached.append(thread_id)
            if self.user32.IsIconic(handle):
                self.user32.ShowWindow(handle, self.SW_RESTORE)
            for _attempt in range(4):
                self.user32.BringWindowToTop(handle)
                self.user32.SetActiveWindow(handle)
                self.user32.SetForegroundWindow(handle)
                if self.foreground_handle() == handle:
                    return True
                time.sleep(0.025)
            return False
        finally:
            for thread_id in reversed(attached):
                self.user32.AttachThreadInput(current_thread, thread_id, False)


class Win32WindowTransformController:
    """Move and resize one already-identified top-level window, then restore it."""

    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SW_RESTORE = 9
    SW_MAXIMIZE = 3

    def __init__(self, provider: Win32WindowProvider) -> None:
        self.provider = provider
        self.user32 = provider.user32
        self.user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        self.user32.SetWindowPos.restype = wintypes.BOOL
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.ShowWindow.restype = wintypes.BOOL

    def current(self, target: str) -> WindowSnapshot:
        return self.provider.locate(target)

    def virtual_desktop_rect(self) -> tuple[int, int, int, int]:
        left = int(self.user32.GetSystemMetrics(Win32WindowProvider.SM_XVIRTUALSCREEN))
        top = int(self.user32.GetSystemMetrics(Win32WindowProvider.SM_YVIRTUALSCREEN))
        width = int(self.user32.GetSystemMetrics(Win32WindowProvider.SM_CXVIRTUALSCREEN))
        height = int(self.user32.GetSystemMetrics(Win32WindowProvider.SM_CYVIRTUALSCREEN))
        return left, top, left + width, top + height

    def move_resize(self, snapshot: WindowSnapshot, rect_px: tuple[int, int, int, int]) -> None:
        if snapshot.handle is None:
            raise RuntimeError("SmartLab window has no Win32 handle")
        left, top, right, bottom = rect_px
        if right <= left or bottom <= top:
            raise ValueError(f"invalid benchmark window bounds: {rect_px}")
        # A maximized window ignores visible resize requests. Restore it before
        # every perturbation; ``restore`` reapplies the original maximized state.
        self.user32.ShowWindow(snapshot.handle, self.SW_RESTORE)
        flags = self.SWP_NOZORDER | self.SWP_NOACTIVATE
        if not self.user32.SetWindowPos(snapshot.handle, 0, left, top, right - left, bottom - top, flags):
            raise ctypes.WinError(ctypes.get_last_error())

    def restore(self, snapshot: WindowSnapshot) -> None:
        self.move_resize(snapshot, snapshot.normal_rect_px or snapshot.rect_px)
        if snapshot.maximized:
            self.user32.ShowWindow(snapshot.handle, self.SW_MAXIMIZE)


_SHELL_TITLE_MARKERS = (
    "anaconda prompt",
    "command prompt",
    "windows powershell",
    "powershell",
    "windows terminal",
    "cmd.exe",
)


def _title_match_rank(title: str, requested: str) -> int:
    """Match app titles without treating a shell command argument as the app."""
    title_folded = title.casefold().strip()
    requested_folded = requested.casefold().strip()
    if not requested_folded or not title_folded:
        return 0
    if title_folded == requested_folded or title_folded.startswith(requested_folded + " "):
        return 3
    if requested_folded in title_folded and not title_folded.startswith(_SHELL_TITLE_MARKERS):
        return 1
    return 0


def _normalize_occlusion_ratio(ratio: float) -> float:
    """Remove non-client frame noise while preserving meaningful occlusion."""
    bounded = min(1.0, max(0.0, ratio))
    return 0.0 if bounded < 0.01 else bounded
