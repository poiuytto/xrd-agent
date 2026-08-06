from smartlab_xrd.runtime.windows import _normalize_occlusion_ratio


def test_occlusion_normalization_ignores_tiny_window_border_noise():
    assert _normalize_occlusion_ratio(0.000999) == 0.0


def test_occlusion_normalization_preserves_real_occlusion():
    assert _normalize_occlusion_ratio(0.01) == 0.01
    assert _normalize_occlusion_ratio(1.0) == 1.0
