# Agent 运行控制台与实时监视 GUI

项目提供统一的 Tkinter 前端：填写运行参数并启动 `native-run`，同时展示状态机、
Qwen 视觉识别、UI 动作和后置条件验证。前端自身不直接发送鼠标或键盘输入；所有
仪器操作仍由独立的 Agent 子进程通过 RuntimeV2 安全执行。

## 启动

在终端启动控制台：

```powershell
python -m smartlab_xrd.cli agent-dashboard `
  --artifact-dir .\artifacts `
  --geometry auto
```

在窗口上方填写 Run ID、预约号、项目号、样品号、元素、可选晶系、粗扫参数、最大
循环数和目标窗口，然后点击“启动 Agent”。参数会保存到
`<artifact-dir>/frontend/last_run.json`，子进程日志写到
`<artifact-dir>/frontend/<run-id>.log`。

主界面只保留日常样品与扫描参数；endpoint/model、超时、重试、代理和 UI 调试参数属于
高级诊断项，仍通过 `native-run` CLI 设置，避免上机操作界面被低频选项淹没。

也可以保留原来的双终端方式，在另一个终端使用同一个 `--artifact-dir` 运行 Agent：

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

## 并行使用其他应用与安全边界

控制台应放在第二显示器或 SmartLab 窗口之外，不要覆盖 SmartLab Studio。RuntimeV2
在截图或执行原生输入前会短暂借用 SmartLab 前台焦点，完成后恢复用户此前使用的
窗口；若用户在动作稳定等待期间切换应用，则恢复到最新窗口。Qwen 推理、网络请求和
扫描等待期间可以正常操作其他应用。

原生鼠标/键盘输入发生的短暂时刻仍会把 SmartLab 切到前台，这是防止输入落入其他
应用所必需的安全边界。RuntimeV2 不会因为用户切换窗口而直接放宽前台校验；无法
取得 SmartLab 前台焦点时会停止当前动作。输入后端会在批量 `SendInput` 前最后一次
核对窗口句柄、位置、前台和遮挡状态，并把一段文本或组合键作为单个系统调用发送，
缩短检查与输入之间的竞态窗口。建议避免在界面显示“正在执行 UI 动作”的瞬间连续
输入文字，其余阶段不受影响。
