from smartlab_xrd.cli import demo


def test_demo_completes_without_hardware(tmp_path):
    result = demo(tmp_path)
    assert result["state"] == "COMPLETE"
    assert (tmp_path / "frames" / "frame_000001.png").exists()
    assert (tmp_path / "S01" / "cycle_01" / "S01_coarse.rasx").exists()
