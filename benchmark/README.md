# Window robustness benchmark

## Native SmartLab UI benchmark (no scan)

Use the following on the SmartLab host to capture the current window, compare
UIA and RapidOCR content recognition, and write `benchmark/report.json`. It
does not send any input by default:

```powershell
python .\benchmark\native_ui_benchmark.py --artifact-dir .\ui_benchmark
```

To test only the allowlisted, non-scan double-click that opens `General
Measurement`, add `--execute-safe-clicks`. In this mode the only permitted
click target is `General Measurement`; it never constructs a `run_scan`
command. Other labels can be compared in recognition-only mode with repeated
`--recognition-target` options.

```powershell
python .\benchmark\native_ui_benchmark.py --artifact-dir .\ui_benchmark --execute-safe-clicks
```

To test recognition robustness under random window positions and scales, use a
fixed seed so the saved cases are reproducible. SmartLab is restored to its
original position, size, and maximized state even if one scenario fails. This mode performs no
clicks unless `--execute-safe-clicks` is also supplied.

```powershell
python .\benchmark\native_ui_benchmark.py --artifact-dir .\ui_benchmark `
  --random-window-scenarios 8 --random-seed 20260813
```

When safe clicks are enabled, a transient RuntimeV2 rejection (occlusion,
lost foreground, or stale frame) is written to that action as
`not_executed_safety_rejection`; it is not treated as a successful click and
does not stop the remaining scenarios.

将不同窗口位置、尺寸、DPI、屏幕和遮挡条件编码为 scenario，运行结果应统计 frame 定位、过期动作拒绝、安全停机和后置条件命中率。生产 run 的失败 artifact 可以复制到 replay 数据集，但不直接改变控制策略。
