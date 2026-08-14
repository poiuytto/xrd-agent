from smartlab_xrd.runtime.windows import _Win32FocusLease, _title_match_rank


def test_window_title_matching_does_not_match_smartlab_command_argument_in_anaconda_prompt():
    title = 'Anaconda Prompt - python -m smartlab_xrd.cli native-check --target-window "SmartLab Studio"'

    assert _title_match_rank(title, "SmartLab Studio") == 0


def test_window_title_matching_accepts_smartlab_title_prefix_and_non_shell_title():
    assert _title_match_rank("SmartLab Studio II", "SmartLab Studio") == 3
    assert _title_match_rank("Rigaku SmartLab Studio", "SmartLab Studio") == 1


def test_focus_lease_restores_the_latest_user_window_after_reacquiring_target():
    class Manager:
        target_foreground = False
        foreground = 20
        activated = []

        def target_is_foreground(self, _target):
            return self.target_foreground

        def foreground_handle(self):
            return self.foreground

        def activate_target(self, _target):
            self.target_foreground = True
            self.foreground = 10
            return True

        def activate_handle(self, handle):
            self.activated.append(handle)
            self.foreground = handle
            self.target_foreground = False
            return True

    manager = Manager()
    lease = _Win32FocusLease(manager, "SmartLab Studio", manager.foreground_handle())

    assert lease.ensure() is True
    manager.target_foreground = False
    manager.foreground = 30
    assert lease.ensure() is True
    lease.restore()

    assert manager.activated == [30]


def test_focus_lease_does_not_override_a_window_the_user_selected_after_the_action():
    class Manager:
        def target_is_foreground(self, _target):
            return False

        def foreground_handle(self):
            return 30

        def activate_handle(self, handle):
            raise AssertionError(f"must not activate stale window {handle}")

    _Win32FocusLease(Manager(), "SmartLab Studio", 20).restore()
