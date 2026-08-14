from __future__ import annotations

import ctypes
import hashlib
import os
import threading
from contextlib import contextmanager
from ctypes import wintypes
from typing import Iterator

from ..domain.errors import SafetyViolation


class ActionLease:
    """Process-local mutex: at most one GUI action can be in flight."""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    @contextmanager
    def acquire(self) -> Iterator[None]:
        if not self._lock.acquire(blocking=False):
            raise SafetyViolation("another GUI action is already in flight")
        try:
            yield
        finally:
            self._lock.release()


class InstrumentProcessLease:
    """Cross-process ownership for one interactive SmartLab target on Windows."""

    ERROR_ALREADY_EXISTS = 183

    def __init__(self, target: str) -> None:
        digest = hashlib.sha256(target.strip().casefold().encode("utf-8")).hexdigest()[:20]
        self.name = f"Local\\SmartLabXrdAgent_{digest}"

    @contextmanager
    def acquire(self) -> Iterator[None]:
        if os.name != "nt":
            yield
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, self.name)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == self.ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            raise SafetyViolation(
                "another SmartLab agent process already owns this target window; "
                "wait for it to finish before starting a second native-run"
            )
        try:
            yield
        finally:
            kernel32.CloseHandle(handle)
