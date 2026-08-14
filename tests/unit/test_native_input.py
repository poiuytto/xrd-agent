import pytest

from smartlab_xrd.runtime.native_input import WindowsInputBackend


def test_native_input_supports_windows_modifier_aliases_without_initializing_user32():
    backend = WindowsInputBackend.__new__(WindowsInputBackend)

    assert backend._virtual_key("win") == 0x5B
    assert backend._virtual_key("Windows") == 0x5B
    with pytest.raises(ValueError, match="unsupported virtual key: ,"):
        backend._virtual_key(",")


def test_native_input_rechecks_target_then_sends_text_as_one_batch():
    calls = []

    class User32:
        def SendInput(self, count, _inputs, _size):
            calls.append(("send", count))
            return count

    backend = WindowsInputBackend.__new__(WindowsInputBackend)
    backend.user32 = User32()

    backend._type_text("abc", guard=lambda: calls.append(("guard", None)))

    assert calls == [("guard", None), ("send", 6)]


def test_native_input_guard_failure_prevents_the_sendinput_call():
    class User32:
        def SendInput(self, _count, _inputs, _size):
            raise AssertionError("SendInput must not run after the target guard fails")

    backend = WindowsInputBackend.__new__(WindowsInputBackend)
    backend.user32 = User32()

    with pytest.raises(RuntimeError, match="focus lost"):
        backend._press("enter", guard=lambda: (_ for _ in ()).throw(RuntimeError("focus lost")))
