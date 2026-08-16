# 项目现状与连续扫描—分析流程设计

更新日期：2026-08-16
代码基线：`72bbae2`（`fix: harden native focus handoff safety`）
验证基线：125 项自动测试通过；本机真实 Tk/Win32/RapidOCR 点击闭环通过；SmartLab
仪器主机已完成一次粗扫—survey—精扫—analysis 全状态运行。

## 1. 当前结论

当前项目已经完成并在 SmartLab 仪器主机上验证了**单样品**闭环：

```text
粗扫配置与回读 → 粗扫 → Xtalyst survey → 接受精扫建议
→ 精扫配置与回读 → 精扫 → Xtalyst analysis → 结果审核
```

一次真实运行已走完所有自动状态，并因 Xtalyst 拟合结果不可靠而正确进入
`MANUAL_REVIEW`。因此目前可以确认的是“控制流程能够闭环并安全停止”，不能把
该次材料识别结果当作科学结论。详细记录见
[`validation-record.md`](validation-record.md)。

当前操作入口已经整合为一个 Tkinter 控制台。操作者可填写样品身份、元素、可选晶系、
粗扫参数和循环次数并启动 `native-run`，同时观察状态机、Qwen 当前截图、结构化结果、
UI 动作和错误。真实控制不依赖原有 `gui_runtime`；仪器主机只需运行本项目及其 Windows
依赖，并保持 SmartLab Studio 已登录、目标 flow 可用。

当前尚未完成的是**连续多样品运行**：现有 `native-run` 一次只接收一个
`Sample`；`BatchScheduler`、`CheckpointStore` 和 `RecoveryManager` 只有基础实现，
尚未组成可在进程重启后继续执行的批处理系统；项目也没有实现样品交换器、条码
核验或人工换样确认协议。

因此当前交付边界很明确：

- **现在可用**：由操作者装载并确认一个样品，自动完成粗扫、Xtalyst、精扫和分析审核。
- **现在不可用**：导入多个样品后无人值守地自动换样、连续执行和任意 phase 自动恢复。
- **下一交付目标**：人工换样确认下的串行多样品批次；先让功能可运行，再补 phase 级
  无重复副作用恢复和 analysis 并发。

## 2. 当前实现状态

| 能力 | 当前状态 | 说明 |
|---|---|---|
| 统一操作前端 | 已实现 | `agent-dashboard` 集成运行参数、Agent 子进程启动、状态时间线、Qwen 截图和结构化结果展示；高级诊断参数仍保留在 CLI |
| Windows 原生控制 | 已实现并上机 | `build_windows_runtime()` 使用 Win32 窗口枚举、窗口截图和 `SendInput`，不需要原有 `gui_runtime` |
| UI 定位 | 已实现 | 确定性操作优先使用 pywinauto UIA，UIA 不可用时回退 RapidOCR；Qwen 主要负责语义布局和复杂画面判断 |
| 前台焦点协作 | 已实现，本机验证 | 截图和动作时短暂借用 SmartLab 前台，动作后及稳定等待期间恢复用户窗口；用户切换其他应用不再直接触发旧的 foreground-loss 失败 |
| 输入约束 | 已实现 | RuntimeV2 在批量 `SendInput` 前校验 frame、窗口句柄和矩形、前台、遮挡、动作幂等与 permit |
| 扫描参数写入 | 已实现并上机 | General Measurement 表格由 UIA/OCR 确定性定位，采用 click → Ctrl+A → type_text，并执行读回验证 |
| Run 定位 | 已实现并上机 | `DialogActionAgent` 将 Qwen 对话框区域、UIA/OCR 精确文字和 RuntimeV2 授权组合起来，避免误点工具栏 Run |
| 扫描完成判定 | 已实现并上机 | 输出文件稳定后仍等待 `General Measurement completed` 弹窗；只点击该弹窗唯一的 OK，`running`/`stopped` 不会推进状态机 |
| 单样品状态机 | 已实现并上机 | 完成粗扫、survey、精扫、analysis 和最终审核；循环次数受 `CyclePolicy` 限制 |
| Xtalyst 接入 | 已实现 | 服务地址固定为 `https://app.xtalyst.com`；支持 HTTP 重试、任务 ID 持久化、继续轮询及确认后的重新提交 |
| 中间结果 | 已实现 | text/jsonl 进度、frames、actions、pipeline JSON、events、输出文件和 Xtalyst trace 均写入 artifact 目录 |
| 进程级仪器租约 | 已实现 | `native-run` 按目标窗口获取 Windows 命名互斥锁，同一会话不能启动两个控制相同 SmartLab 窗口的 Agent |
| 无扫描 UI benchmark | 已实现，仍需完善 | 支持随机移动和缩放窗口；RuntimeV2 拒绝的动作会记录为安全拒绝并继续测试 |
| 多样品调度 | 仅有原型 | `BatchScheduler` 目前只是内存 deque，未接入 CLI、状态机或持久化存储 |
| 断点恢复 | 仅有原型 | checkpoint 只保存 state 和 cycle；`NativePipelineRunner._cycle_data` 仍在内存中，不能仅凭 checkpoint 完整恢复 |
| 样品交换与身份确认 | 未实现 | 连续运行前必须定义人工确认、条码或自动进样器 adapter，不能仅依赖命令行样品号 |
| 科学结果可信度 | 未完成验收 | 控制闭环与物相分析准确性是两项独立验收；高 Rwp、候选相错误或服务端能力缺失必须进入人工审核 |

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
  校验通过后接受 Xtalyst 建议，不再由 LLM 否决。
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

这说明窗口移动、缩放和识别链路基本可用，但当前 benchmark 的场景没有隔离应用内
状态，不能把结果表述为“8/8 点击成功”。下一版应分别测试主界面识别和已打开配置
对话框识别，并同时记录请求窗口尺寸与 SmartLab 实际接受的尺寸。

### 2.5 已知工程问题

1. `configs/safety.yaml` 和 `configs/xtalyst.yaml` 中混入了
   `*** Add File` 文本，批处理配置化之前必须清理并增加 YAML 解析测试。
2. 当前 CLI 主要直接使用参数默认值，并未统一从上述 YAML 构造运行配置；文档配置与
   实际运行配置之间还没有单一事实来源。
3. checkpoint 没有保存粗扫/精扫文件、参数回读、Xtalyst job ID、动作收据和审核结果，
   进程重启后无法安全判断哪些副作用已经发生。
4. 原生 `ScanMonitor` 已要求目标文件连续稳定，并等待 SmartLab 明确弹出
   `General Measurement completed` 后才点击该弹窗的 `OK`；`running` 和 `stopped`
   均不会推进状态机。连续运行仍需要补充文件可读取性、校验和及样品/阶段归属检查。
5. 还没有 `ContinuousRunCoordinator`、批次 manifest、批次 CLI/GUI、样品身份门控和
   批次级暂停/恢复。当前的进程级仪器租约只解决“两个 Agent 同时操作同一窗口”，
   不等于连续运行编排。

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

## 4. 目标架构

连续运行应由一个小接口、深实现的 `ContinuousRunCoordinator` module 负责。调用方只需
提交批次清单或恢复批次，不需要理解 UI、文件轮询、Xtalyst job 和恢复矩阵：

```python
run_batch(batch_id: str, manifest: BatchManifest) -> BatchOutcome
resume_batch(batch_id: str) -> BatchOutcome
confirm_sample(batch_id: str, sample_run_id: str, operator: str) -> None
```

其内部由以下 module 组成：

| Module | Interface 职责 | 主要实现职责 |
|---|---|---|
| `DurableRunStore` | 原子读写 Batch/SampleRun 快照与事件 | 状态版本、样品游标、输出文件、参数、job ID、动作收据、错误和人工决定 |
| `InstrumentSession` | 对一个已确认样品执行扫描阶段 | 持有全局仪器租约，调用现有 NativePipelineRunner 和 RuntimeV2 |
| `SampleIdentityGate` | 返回已确认的物理样品身份 | 第一版人工确认；以后可替换为条码或自动进样器 adapter |
| `AnalysisQueue` | 提交、恢复和收集 Xtalyst 任务 | 有界并发、HTTP 重试、job ID 恢复、失败分类 |
| `RecoveryPolicy` | 根据持久化事实给出下一安全动作 | 区分可重试、重新观察、继续等待、人工确认和不可恢复失败 |
| `BatchPolicy` | 决定样品失败后暂停还是继续 | 最大样品数、manual-review 行为、时间窗、连续失败阈值 |

```mermaid
flowchart LR
    M["Batch manifest"] --> C["ContinuousRunCoordinator"]
    C --> I["SampleIdentityGate"]
    C --> S["InstrumentSession"]
    C --> D["DurableRunStore"]
    S --> R["RuntimeV2 + SafetyKernel"]
    S --> X["Xtalyst survey"]
    C --> Q["AnalysisQueue"]
    Q --> XA["Xtalyst analysis"]
    D --> P["Progress / audit / resume"]
```

这里的关键 seam 是 `InstrumentSession`：所有 SmartLab 副作用都必须经过它和全局仪器
租约；`AnalysisQueue` 只能读已封存的扫描文件，不能操作 SmartLab。

建议新增代码边界：

```text
src/smartlab_xrd/batch/
  models.py          # BatchManifest, BatchRecord, SampleRunRecord, policies
  store.py           # 原子 JSON 快照 + append-only events
  coordinator.py     # run/resume/advance，不包含 UI 坐标
  sample_gate.py     # 第一版人工确认，后续替换条码/进样器
  analysis_queue.py  # 第二阶段再启用
```

批次 coordinator 应在整个批次控制窗口期间持有一次 `InstrumentProcessLease`，并调用一个
不重复获取租约的单样品 session 接口；不能简单地在外层持锁后再次调用公开
`native-run`，否则会与现有命名互斥锁自冲突。

## 5. 推荐执行策略

### 5.1 第一交付版本：完全串行

第一版连续运行采用保守顺序：

```text
批次预检
→ 等待/确认样品 A 已装载
→ A 粗扫 → A survey → A 精扫 → A analysis → A review
→ 封存 A 结果
→ 等待/确认样品 B 已装载
→ B 粗扫 → ...
```

优点是物理样品、SmartLab 当前配置、输出文件和 Xtalyst 结果始终一一对应，最适合先
验证恢复语义。若没有自动进样器，每次换样必须进入 `AWAITING_SAMPLE_CONFIRMATION`，
由操作者确认样品编号和仪器安全状态后才允许下一次 `RUN_COARSE`。

为尽快交付功能，第一版 manifest 使用标准库可直接解析的 JSON，不先依赖当前尚未接入
运行时的 YAML 配置：

```json
{
  "batch_id": "batch_20260816_001",
  "on_manual_review": "pause",
  "on_sample_failure": "pause",
  "samples": [
    {
      "sample_run_id": "sample_001",
      "appointment_no": "A01",
      "project_no": "P01",
      "sample_no": "Si_01",
      "elements": ["Si"],
      "crystal_system": "cubic"
    }
  ]
}
```

控制台增加“连续运行”页签，显示样品表格、当前状态、完成数量、暂停原因，以及“确认已
装载当前样品”“暂停”“继续”三个操作。扫描参数先复用批次默认值，也允许单个样品覆盖。

### 5.2 第二阶段：最终分析与下一样品扫描重叠

稳定后可把“精扫完成后的最终 analysis”放入 `AnalysisQueue`：

```text
仪器通道： A 粗扫 → A survey → A 精扫 ─────────→ B 粗扫 → B survey → B 精扫
分析通道：                              A analysis ─────────────→ B analysis
```

同一样品的 survey 仍然阻塞其精扫，因为精扫参数来自 survey。只有精扫文件完成、稳定、
校验并封存后，才可释放仪器进入下一样品。Xtalyst 并发数应默认 1，并通过配置显式放宽。

## 6. 持久化与幂等设计

连续运行的安全核心不是“从某个 enum 状态继续”，而是恢复时能够证明副作用是否已经
发生。每个 phase 应采用以下顺序：

1. 写入 `phase_intent`，包含输入参数、预期输出和幂等键。
2. 执行或恢复外部操作。
3. 保存动作 receipt、参数回读、文件元数据或 Xtalyst job ID。
4. 验证后写入 `phase_completed`，再推进状态。

第一交付版本至少维护：

```text
artifacts/batches/<batch_id>/
  manifest.json            # 导入后冻结的清单
  batch.json               # 当前样品游标、批次状态、策略和版本号
  events.jsonl             # append-only 批次事件
  samples/<sample_run_id>/sample.json
```

`sample.json` 保存 `PENDING / AWAITING_CONFIRMATION / RUNNING / COMPLETE /
MANUAL_REVIEW / FAILED / UNKNOWN_AFTER_RESTART`、单样品 artifact 路径和最终摘要。第一版
若进程在单样品执行中退出，将该样品标记为 `UNKNOWN_AFTER_RESTART` 并要求人工处理；它
仍然可以可靠跳过此前已完成样品并继续后续清单。细粒度 phase 自动恢复在下一阶段接入，
不阻塞串行批次功能首版交付。

输出路径建议固定为：

```text
artifacts/batches/<batch_id>/samples/<sample_run_id>/cycle_<NN>/
  coarse/<attempt_id>/<sample_no>_coarse.rasx
  fine/<attempt_id>/<sample_no>_fine.rasx
  analysis/<job_id>/result.json
```

文件不得静默覆盖。每个封存文件至少记录绝对路径、大小、修改时间和 SHA-256；Xtalyst
提交幂等键应由 batch、sample run、cycle、phase 和文件校验和生成。

### 6.1 恢复矩阵

| 中断位置 | 恢复动作 |
|---|---|
| 配置前/配置中 | 重新观察界面，确定性重写并读回；不能仅相信旧截图 |
| `VERIFY_*` | 重新读取当前参数和输出路径 |
| `RUN_*` intent 已写但无 receipt | 检查 Hardware Control、Stop 状态和目标输出；状态不确定时转人工确认，禁止直接再次点击 Run |
| `WAIT_*_OUTPUT` | 恢复文件监控并执行稳定性、可读性和归属验证 |
| survey 已提交 | 使用持久化 coarse ID/job ID 继续轮询，禁止重复上传 |
| analysis 已提交 | 使用 job ID 继续轮询；只有服务端明确丢失任务并经确认后才能 resubmit |
| `REVIEW_ANALYSIS` | 对已封存 result 重新执行审核，不重新扫描 |
| 样品身份不确定 | 进入 `AWAITING_SAMPLE_CONFIRMATION`，不执行任何 SmartLab 输入 |

## 7. 安全与暂停规则

- 任意时刻只允许一个进程持有仪器租约，并且只能有一个活动扫描。
- 每次样品切换、程序重启、SmartLab 重启或窗口句柄变化后都执行 preflight。
- preflight 至少检查窗口标题、前台/遮挡、XG/门锁/硬件状态、无活动扫描、输出目录可写、
  Qwen 和 Xtalyst 可达性；网络不可达不应阻止已启动扫描的安全监控。
- `MANUAL_REVIEW` 默认暂停当前样品，但批次是否继续由 `BatchPolicy` 明确配置；生产默认
  应为暂停整个批次。
- 连续 UI 安全拒绝、连续 Xtalyst 网关错误、输出文件不稳定或样品身份不一致达到阈值后
  自动暂停，不能无限重试。
- Qwen 不获得扫描授权。Run 始终需要确定性参数回读、输出路径验证、SafetyKernel 批准和
  RuntimeV2 `run_scan` permit。

## 8. 实施顺序与验收标准

### M1：先交付可用的串行批次 CLI

- 实现 `BatchManifest`、`SampleRunRecord`、JSON `DurableRunStore` 和
  `ContinuousRunCoordinator`。
- 新增 `native-batch-run --manifest samples.json`；每个样品前在终端要求明确确认。
- 串行调用现有单样品 pipeline，不改 SmartLab 操作逻辑，不启用 analysis 并发。
- 在 simulator 中连续完成至少 3 个样品，验证顺序、暂停和单样品 artifact 隔离。
- 验收条件：可以从一份清单依次完成多个样品；某个样品失败时批次按策略暂停；已完成
  样品不会因重新启动批次而重复执行。

### M2：集成到现有控制台

- 增加“连续运行”页签：导入 manifest、样品队列、当前样品、批次进度、暂停/继续和换样
  确认。
- 前端继续通过独立 Agent 子进程运行，复用现有事件监视器和 Qwen 截图区域。
- 验收条件：不打开额外终端即可导入、启动、确认换样并观察整个串行批次。

### M3：仪器主机无扫描与两样品短扫验收

- 使用 SampleIdentityGate 的人工确认 adapter。
- 连续完成窗口 preflight、General Measurement 打开/关闭、随机窗口移动缩放和状态恢复。
- benchmark 场景必须隔离应用内状态，并区分“识别成功”“动作成功”“安全拒绝”。
- 在操作者现场监督下完成两个样品的串行粗扫—survey—精扫—analysis。
- 人工换样必须形成 artifact 事件；每个输出文件与样品身份逐项核对。

### M4：细粒度 phase 恢复

- 将参数读回、动作 receipt、coarse/fine 文件元数据和 Xtalyst job ID 写入 durable store。
- 新增 `native-batch-resume --batch-id ...`。
- 分别在配置、Run 后、等待文件、survey 轮询、analysis 轮询阶段强制中断并恢复。
- 验收所有恢复矩阵分支，特别是“Run 是否已发生”的不确定状态；不得重复 Run、覆盖文件
  或重复提交 Xtalyst。

### M5：异步 analysis

- 精扫文件封存后释放仪器，最终 analysis 与下一样品扫描重叠。
- 验证暂停、取消和人工审核不会串错样品或错误释放仪器租约。

配置 YAML 清理和单一配置源仍应完成，但不再作为 M1 串行功能的前置阻塞；M1 使用明确
版本化的 JSON manifest，后续再统一配置格式。

## 9. 下一步最小实现切片

建议下一次代码迭代只完成 M1 的可运行闭环：

1. 新增 `batch/models.py`：解析并验证 JSON manifest，生成稳定的 `sample_run_id`。
2. 新增 `batch/store.py`：原子写入 `batch.json`/`sample.json`，追加 `events.jsonl`。
3. 新增 `batch/sample_gate.py`：终端人工确认当前物理样品。
4. 新增 `batch/coordinator.py`：持有批次仪器租约，按清单串行调用单样品 session。
5. 新增 `native-batch-run --manifest samples.json`，支持 `pause/continue` 策略和清晰进度。
6. 使用本地 SmartLab simulator 连续执行 3 个样品，并覆盖“全部成功、第二个失败暂停、
   已完成样品跳过”三条测试。

这个切片不引入 analysis 并发、不接自动进样器，也不改变已经上机验证的
`NativePipelineRunner` 扫描动作。首要交付物是“能从清单连续执行多个样品并看得见进度”；
phase 级自动恢复和吞吐优化在该功能跑通后继续实现。
