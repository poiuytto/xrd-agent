# 项目现状与连续扫描—分析流程设计

## 1. 当前结论

当前项目已经完成并在 SmartLab 仪器主机上验证了**单样品**闭环：

```text
粗扫配置与回读 → 粗扫 → Xtalyst survey → 接受精扫建议
→ 精扫配置与回读 → 精扫 → Xtalyst analysis → 结果审核
```

一次真实运行已走完所有自动状态

当前操作入口已经整合为一个 Tkinter 控制台。操作者可填写样品身份、元素、可选晶系、粗扫参数和循环次数并启动 `native-run`，同时观察状态机、Qwen 当前截图、结构化结果、UI 动作和错误。真实控制不依赖原有 `gui_runtime`；仪器主机只需运行本项目及其 Windows 依赖，并保持 SmartLab Studio 、目标 flow 可用。

当前尚未完成的是**连续多样品运行**：现有 `native-run` 一次只接收一个`Sample`；`BatchScheduler`、`CheckpointStore` 和 `RecoveryManager` 只有基础实现，尚未组成可在进程重启后继续执行的批处理系统；项目也没有实现样品交换器、条码核验或人工换样确认协议。

## 2. 当前实现状态

| 能力 | 当前状态 | 说明 |
|---|---|---|
| 统一操作前端 | 已实现 | `agent-dashboard` 集成运行参数、Agent 子进程启动、状态时间线、Qwen 截图和结构化结果展示；高级诊断参数仍保留在 CLI |
| Windows 原生控制 | 已实现并上机 | `build_windows_runtime()` 使用 Win32 窗口枚举、窗口截图和 `SendInput`，不需要原有 `gui_runtime` |
| UI 定位 | 已实现 | 确定性操作优先使用 pywinauto UIA，UIA 不可用时回退 RapidOCR；Qwen 主要负责语义布局和复杂画面判断 |
| 前台焦点协作 | 已实现，本机验证 | 截图和动作时短暂借用 SmartLab 前台，动作后及稳定等待期间恢复用户窗口；用户切换其他应用不再直接触发旧的 foreground-loss 失败 |
| 扫描参数写入 | 已实现并上机 | General Measurement 表格由 UIA/OCR 确定性定位，采用 click → Ctrl+A → type_text，并执行读回验证 |
| 扫描完成判定 | 已实现并上机 | 输出文件稳定后仍等待 `General Measurement completed` 弹窗；只点击该弹窗唯一的 OK，`running`/`stopped` 不会推进状态机 |
| 单样品状态机 | 已实现并上机 | 完成粗扫、survey、精扫、analysis 和最终审核；循环次数受 `CyclePolicy` 限制 |
| Xtalyst 接入 | 已实现 | 服务地址固定为 `https://app.xtalyst.com`；支持 HTTP 重试、任务 ID 持久化、继续轮询及确认后的重新提交 |
| 无扫描 UI benchmark | 已实现，仍需完善 | 支持随机移动和缩放窗口；RuntimeV2 拒绝的动作会记录为安全拒绝并继续测试 |
| 多样品调度 | 仅有原型 | `BatchScheduler` 目前只是内存 deque，未接入 CLI、状态机或持久化存储 |
| 断点恢复 | 仅有原型 | checkpoint 只保存 state 和 cycle；`NativePipelineRunner._cycle_data` 仍在内存中，不能仅凭 checkpoint 完整恢复 |
| 
### 2.1 当前代码模块

| 层 | 主要模块 | 当前职责 |
|---|---|---|
| 操作界面 | `dashboard.py`, `cli.py` | 收集单样品参数、启动任务、回放 `events.jsonl`、展示 Qwen 截图和动作进度 |
| 编排 | `orchestrator/agent.py`, `state_machine.py` | 按固定 phase 顺序推进单样品 cycle，并根据 review 决定完成、重复或人工审核 |
| SmartLab adapter | `smartlab/native_pipeline.py`, `measurement_table.py`, `scan_monitor.py` | 配置/回读参数、启动扫描、等待完成弹窗、解析输出文件 |
| 识别与动作 | `agents/*`, `runtime/*` | Qwen 语义理解，UIA/OCR 精确定位，RuntimeV2 统一执行和留存动作证据 |
| Xtalyst | `xtalyst/*` | survey/analysis 上传、重试、job 轮询、原始 HTTP trace 和任务恢复 |
| 持久化 | `artifacts/store.py`, `CheckpointStore` | 事件和 artifact 已较完整；checkpoint 目前仍只保存 state/cycle |
| 批处理原型 | `scheduler.py`, `recovery.py` | 只有内存队列和最小恢复状态映射，尚未接入真实连续运行入口 |

### 2.2 当前参数来源

- 粗扫参数不是从 Xtalyst 获取。`native-run` 当前默认使用
  `start=5°`、`stop=120°`、`step=0.01°`、`speed=20°/min`，可通过 CLI 覆盖，
  再由 SafetyKernel 校验。
- 精扫参数来自粗扫文件提交后的 Xtalyst Scan Advisor。当前策略是在确定性扫描范围
  校验通过后接受 Xtalyst 建议。
- `--crystal-system` 是可选先验，会提交给 Xtalyst survey/analysis；它不会直接改变
  SmartLab 粗扫参数。
- Qwen 当前默认使用 `Qwen3.6-27B`、`max_tokens=1024`、
  `temperature=0.7`、`enable_thinking=false`。确定性表格写入和文件名写入不依赖 Qwen。

### 2.3 当前操作入口与产物

```powershell
# 推荐：统一控制台
python -m smartlab_xrd.cli agent-dashboard `
  --artifact-dir .\artifacts `
  --geometry auto

# 仍可直接运行单样品 CLI
python -m smartlab_xrd.cli native-run `
  --run-id run_S01_001 `
  --appointment-no A01 --project-no P01 --sample-no S01 `
  --elements Si --crystal-system cubic `
  --artifact-dir .\artifacts --progress text
```

关键产物包括 `events.jsonl`、`frames/`、`actions/`、`pipeline/`、`qwen/`、
`xtalyst/`、`checkpoints/` 和 `outputs/<sample>/cycle_<NN>/`。精扫已经完成而 Xtalyst
轮询失败时，可使用 `native-resume-analysis`；只有服务端明确丢失 job 时才使用
`native-resubmit-analysis`。

### 2.4 UI benchmark 现状

2026-08-13 的外部 benchmark artifact 包含 8 个随机窗口场景：所有场景均成功捕获
SmartLab 窗口，保持前台且报告遮挡率为 0。基线和前两个随机场景成功定位并执行
允许的 `General Measurement` 双击；随后配置对话框已经打开，UIA/OCR 同时看到
对话框标题、对话框窗口和 Flow Editor 中的同名文本，因此后六个场景被安全地记录为
`not_executed_no_unique_target`。

## 3. 连续运行的领域模型

连续运行中必须区分以下概念，避免把“分析循环”和“多个样品”混为一谈：

- **Batch**：一次连续任务，包含有序 SampleRun 列表。
- **SampleRun**：一个物理样品从身份确认到最终审核的完整记录。
- **Cycle**：同一 SampleRun 内，为改善结果而重复的粗扫—精扫—分析循环。
- **Phase**：现有 `PipelineState` 中的一个状态。
- **ActionAttempt**：一次 UI 输入尝试；可以被安全拒绝，但不能因此伪造阶段成功。
- **XtalystJob**：survey 或 analysis 的远程任务；job ID 必须持久化且可恢复轮询。

建议的批次终态为 `COMPLETE`、`COMPLETE_WITH_REVIEW`、`PAUSED`、`CANCELLED` 和
`FAILED`。单样品继续使用 `COMPLETE`、`MANUAL_REVIEW` 和 `FAILED`，但某个样品进入
`MANUAL_REVIEW` 时，是否继续下一个样品必须由显式批次策略决定。

### 3.1 连续运行目标

第一版连续运行只解决以下用户路径：

1. 操作者导入一个有序样品清单。
2. 控制台显示当前样品、下一样品和批次进度。
3. 每次换样后由操作者确认物理样品身份。
4. Agent 串行复用现有单样品完整 pipeline。
5. 每个样品结束后立即保存结果；失败或人工审核按批次策略暂停或继续。
6. 程序重启后至少能识别“已完成样品、待运行样品和状态不确定样品”，不会从头重复
   整个批次。

第一版明确不做自动进样器控制、不并发扫描、不自动接受低可信分析，也不承诺在任意
UI 动作中断点无人工恢复。这些能力在串行批次可用后逐步增加。

### 3.2 状态层级

```mermaid
stateDiagram-v2
    [*] --> BatchReady
    BatchReady --> AwaitingSample
    AwaitingSample --> SampleRunning: operator confirms sample
    SampleRunning --> AwaitingSample: sample complete / continue
    SampleRunning --> BatchPaused: failure or manual-review policy
    AwaitingSample --> BatchComplete: no samples left
    BatchPaused --> AwaitingSample: explicit resume
    BatchComplete --> [*]
```

`SampleRunning` 内部不创建第二套扫描状态机，而是直接使用现有 `PipelineState`。这样连续
运行只增加批次和换样编排，不重写已经上机验证的单样品动作。
