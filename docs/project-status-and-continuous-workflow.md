# 项目现状与连续扫描—分析流程设计

更新日期：2026-08-13
代码基线：`858509c`（`fix: record rejected benchmark clicks`）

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

当前尚未完成的是**连续多样品运行**：现有 `native-run` 一次只接收一个
`Sample`；`BatchScheduler`、`CheckpointStore` 和 `RecoveryManager` 只有基础实现，
尚未组成可在进程重启后继续执行的批处理系统；项目也没有实现样品交换器、条码
核验或人工换样确认协议。

## 2. 当前实现状态

| 能力 | 当前状态 | 说明 |
|---|---|---|
| Windows 原生控制 | 已实现并上机 | `build_windows_runtime()` 使用 Win32 窗口枚举、窗口截图和 `SendInput`，不需要原有 `gui_runtime` |
| UI 定位 | 已实现 | 确定性操作优先使用 pywinauto UIA，UIA 不可用时回退 RapidOCR；Qwen 主要负责语义布局和复杂画面判断 |
| 输入安全 | 已实现 | RuntimeV2 在输入前校验 frame、窗口句柄和矩形、前台状态、遮挡比例、动作幂等与 permit |
| 扫描参数写入 | 已实现并上机 | General Measurement 表格由 UIA/OCR 确定性定位，采用 click → Ctrl+A → type_text，并执行读回验证 |
| Run 定位 | 已实现并上机 | `DialogActionAgent` 将 Qwen 对话框区域、UIA/OCR 精确文字和 RuntimeV2 授权组合起来，避免误点工具栏 Run |
| 单样品状态机 | 已实现并上机 | 完成粗扫、survey、精扫、analysis 和最终审核；循环次数受 `CyclePolicy` 限制 |
| Xtalyst 接入 | 已实现 | 服务地址固定为 `https://app.xtalyst.com`；支持 HTTP 重试、任务 ID 持久化、继续轮询及确认后的重新提交 |
| 中间结果 | 已实现 | text/jsonl 进度、frames、actions、pipeline JSON、events、输出文件和 Xtalyst trace 均写入 artifact 目录 |
| 无扫描 UI benchmark | 已实现，仍需完善 | 支持随机移动和缩放窗口；RuntimeV2 拒绝的动作会记录为安全拒绝并继续测试 |
| 多样品调度 | 仅有原型 | `BatchScheduler` 目前只是内存 deque，未接入 CLI、状态机或持久化存储 |
| 断点恢复 | 仅有原型 | checkpoint 只保存 state 和 cycle；`NativePipelineRunner._cycle_data` 仍在内存中，不能仅凭 checkpoint 完整恢复 |
| 样品交换与身份确认 | 未实现 | 连续运行前必须定义人工确认、条码或自动进样器 adapter，不能仅依赖命令行样品号 |
| 科学结果可信度 | 未完成验收 | 控制闭环与物相分析准确性是两项独立验收；高 Rwp、候选相错误或服务端能力缺失必须进入人工审核 |

### 2.1 当前参数来源

- 粗扫参数不是从 Xtalyst 获取。`native-run` 当前默认使用
  `start=5°`、`stop=120°`、`step=0.01°`、`speed=20°/min`，可通过 CLI 覆盖，
  再由 SafetyKernel 校验。
- 精扫参数来自粗扫文件提交后的 Xtalyst Scan Advisor。当前策略是在确定性扫描范围
  校验通过后接受 Xtalyst 建议，不再由 LLM 否决。
- `--crystal-system` 是可选先验，会提交给 Xtalyst survey/analysis；它不会直接改变
  SmartLab 粗扫参数。
- Qwen 当前默认使用 `Qwen3.6-27B`、`max_tokens=1024`、
  `temperature=0.7`、`enable_thinking=false`。确定性表格写入和文件名写入不依赖 Qwen。

### 2.2 UI benchmark 现状

2026-08-13 的外部 benchmark artifact 包含 8 个随机窗口场景：所有场景均成功捕获
SmartLab 窗口，保持前台且报告遮挡率为 0。基线和前两个随机场景成功定位并执行
允许的 `General Measurement` 双击；随后配置对话框已经打开，UIA/OCR 同时看到
对话框标题、对话框窗口和 Flow Editor 中的同名文本，因此后六个场景被安全地记录为
`not_executed_no_unique_target`。

这说明窗口移动、缩放和识别链路基本可用，但当前 benchmark 的场景没有隔离应用内
状态，不能把结果表述为“8/8 点击成功”。下一版应分别测试主界面识别和已打开配置
对话框识别，并同时记录请求窗口尺寸与 SmartLab 实际接受的尺寸。

### 2.3 已知工程问题

1. `configs/safety.yaml` 和 `configs/xtalyst.yaml` 中混入了
   `*** Add File` 文本，批处理配置化之前必须清理并增加 YAML 解析测试。
2. 当前 CLI 主要直接使用参数默认值，并未统一从上述 YAML 构造运行配置；文档配置与
   实际运行配置之间还没有单一事实来源。
3. checkpoint 没有保存粗扫/精扫文件、参数回读、Xtalyst job ID、动作收据和审核结果，
   进程重启后无法安全判断哪些副作用已经发生。
4. 原生 `ScanMonitor` 已要求目标文件连续稳定，并等待 SmartLab 明确弹出
   `General Measurement completed` 后才点击该弹窗的 `OK`；`running` 和 `stopped`
   均不会推进状态机。连续运行仍需要补充文件可读取性、校验和及样品/阶段归属检查。
5. `native-run` 已增加按目标窗口命名的 Windows 进程级“仪器占用租约”，可阻止同一
   交互会话中的两个 Agent 进程同时控制 SmartLab。连续多样品调度仍需要在此基础上
   增加批次级所有权、暂停和恢复语义。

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

## 4. 目标架构

连续运行应由一个小接口、深实现的 `ContinuousRunCoordinator` module 负责。调用方只需
提交批次清单或恢复批次，不需要理解 UI、文件轮询、Xtalyst job 和恢复矩阵：

```python
run_batch(batch_id: str, manifest: BatchManifest) -> BatchOutcome
resume_batch(batch_id: str) -> BatchOutcome
```

其内部由以下 module 组成：

| Module | Interface 职责 | 主要实现职责 |
|---|---|---|
| `DurableRunStore` | 原子读写 Batch/SampleRun 快照与事件 | 状态版本、输出文件、参数、job ID、动作收据、错误和人工决定 |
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

## 5. 推荐执行策略

### 5.1 第一阶段：完全串行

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

### M0：清理配置

- 清理损坏 YAML，增加样品 manifest schema 和解析测试。
- 建立运行配置的单一事实来源；CLI 只做覆盖，不复制默认值。

### M1：可恢复的串行批处理

- 实现 `DurableRunStore`、`ContinuousRunCoordinator`、`native-batch-run` 和
  `native-batch-resume`。
- 先使用 simulator/dry-run 连续执行至少 10 个样品，并在每个 phase 注入进程中断。
- 验收条件：恢复后无重复 Run、无文件覆盖、无重复 Xtalyst 提交。

### M2：仪器主机无扫描验收

- 使用 SampleIdentityGate 的人工确认 adapter。
- 连续完成窗口 preflight、General Measurement 打开/关闭、随机窗口移动缩放和状态恢复。
- benchmark 场景必须隔离应用内状态，并区分“识别成功”“动作成功”“安全拒绝”。

### M3：两样品低风险短扫

- 在操作者现场监督下完成两个样品的串行粗扫—survey—精扫—analysis。
- 人工换样必须形成 artifact 事件；每个输出文件与样品身份逐项核对。

### M4：重启恢复验收

- 分别在配置、Run 后、等待文件、survey 轮询、analysis 轮询阶段强制中断并恢复。
- 验收所有恢复矩阵分支，特别是“Run 是否已发生”的不确定状态。

### M5：异步 analysis

- 精扫文件封存后释放仪器，最终 analysis 与下一样品扫描重叠。
- 验证暂停、取消和人工审核不会串错样品或错误释放仪器租约。

## 9. 下一步最小实现切片

建议下一次代码迭代只完成以下闭环：

1. 定义 `BatchManifest`、`SampleRunRecord` 和 `DurableRunStore`。
2. 新增 `native-batch-run --manifest samples.yaml`，串行调用现有单样品 pipeline。
3. 在每个样品开始前加入人工 `SampleIdentityGate`；默认不允许无人确认换样。
4. 将现有 coarse/fine 参数、文件路径、Xtalyst ID 和 review 写入持久化记录。
5. 新增 `native-batch-resume --batch-id ...`，但第一版只恢复到安全观察点；对不确定的
   Run 状态一律进入人工确认。

这个切片不引入 analysis 并发、不接自动进样器，也不改变已经上机验证的
`NativePipelineRunner` 扫描动作。它先把连续运行最关键的样品身份、持久化和不重复副作用
做可靠，再逐步提升吞吐量。
