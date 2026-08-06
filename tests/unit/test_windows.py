from smartlab_xrd.runtime.windows import _title_match_rank


def test_window_title_matching_does_not_match_smartlab_command_argument_in_anaconda_prompt():
    title = 'Anaconda Prompt - python -m smartlab_xrd.cli native-check --target-window "SmartLab Studio"'

    assert _title_match_rank(title, "SmartLab Studio") == 0


def test_window_title_matching_accepts_smartlab_title_prefix_and_non_shell_title():
    assert _title_match_rank("SmartLab Studio II", "SmartLab Studio") == 3
    assert _title_match_rank("Rigaku SmartLab Studio", "SmartLab Studio") == 1
