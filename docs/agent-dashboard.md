# Agent 实时监视 GUI

项目提供只读的 Tkinter 监视器，用于展示 `native-run` 的状态机、Qwen 视觉识别、
UI 动作和后置条件验证。监视器只读取 artifact，不发送鼠标或键盘输入，也不改变
Agent 状态。

## 启动

先在一个终端启动监视器：

```powershell
python -m smartlab_xrd.cli agent-dashboard `
  --artifact-dir .\artifacts `
  --geometry auto
```

再在另一个终端使用同一个 `--artifact-dir` 运行 Agent：

```powershell
python -m smartlab_xrd.cli native-run `
  --run-id run_S01_001 `
  --appointment-no A01 `
  --project-no P01 `
  --sample-no S01 `
  --elements Si `
  --artifact-dir .\artifacts `
  --progress text
```

`--geometry auto` 会枚举 Windows 显示器并把窗口居中放到面积最大的非主显示器，
因此同时支持位于主屏左侧、右侧或上方的扩展屏。当前机器的左侧显示器不再需要手工
计算负坐标。如果只有一个显示器，GUI 会缩放到主屏工作区内，并显示红色遮挡警告。

仍可使用 Tk 的 `宽x高+X+Y` 格式手工覆盖自动布局，例如
`--geometry "1100x760+40+40"`。该形式适合离线回放；与 SmartLab 同屏运行时仍可能
触发遮挡保护。

## 展示内容

- 当前状态机阶段、cycle、活动 Agent 和 Qwen 状态。
- 每次 UI 动作的 planning、planned、dispatching、verifying、completed 状态，以及
  最终目标和后置条件验证结果。
- Xtalyst 和 pipeline 阶段事件。
- Qwen 的结构化识别结果或错误信息。
- Qwen 请求正在处理时实际发送给模型的截图。`UIVerifierAgent` 使用动作前后两帧时，
  GUI 默认展示最新的动作后截图，并标明输入帧数量。

监视器可以在 Agent 启动前打开，也可以在运行中或运行结束后打开；它会从
`events.jsonl` 开始回放已有记录，再继续跟踪新增事件。

## 仪器主机安全边界

SmartLab 控制器会拒绝目标窗口被其他窗口遮挡。监视 GUI 因此应放在第二显示器、
SmartLab 窗口之外，或者在另一台通过共享 artifact 的监控电脑上运行。不要把 GUI
覆盖在 SmartLab Studio 上；监视器不会自动降低 RuntimeV2 的遮挡保护。
