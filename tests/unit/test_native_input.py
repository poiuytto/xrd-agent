import pytest

from smartlab_xrd.runtime.native_input import WindowsInputBackend


def test_native_input_supports_windows_modifier_aliases_without_initializing_user32():
    backend = WindowsInputBackend.__new__(WindowsInputBackend)

    assert backend._virtual_key("win") == 0x5B
    assert backend._virtual_key("Windows") == 0x5B
    with pytest.raises(ValueError, match="unsupported virtual key: ,"):
        backend._virtual_key(",")
