# smartlab-xrd-agent

面向 Rigaku SmartLab Studio 的 Windows 原生 XRD 自动化 Agent。它以可观察、可追溯的状态机驱动单个样品的粗扫、Xtalyst 参数建议、精扫与分析审核。

## 当前状态

项目已在 SmartLab 仪器主机上完成一次单样品控制闭环：粗扫配置与回读、粗扫、Xtalyst survey、精扫配置与回读、精扫、Xtalyst analysis 与结果审核均已实际运行。

这证明当前版本可以完成受控的单样品流程，并保存动作、截图、参数与服务端任务记录。它不表示每次自动分析都已具备科学可信度；不可靠的分析应进入人工审核。

当前尚未交付连续多样品无人值守运行、自动进样或条码核验，以及进程中断后的完整 phase 级自动恢复。批处理、checkpoint 与恢复模块目前仍是原型。

完整的状态记录和连续运行设计见 [docs/project-status-and-continuous-workflow.md](docs/project-status-and-continuous-workflow.md)。

## 核心架构

| 组件 | 职责 |
| --- | --- |
| Qwen3.6 | 识别画面语义、对话框布局与复杂状态；不直接获得扫描启动权限。 |
| pywinauto UIA + RapidOCR | 确定性地查找控件、文本与表格字段，优先 UIA，必要时回退 OCR。 |
| RuntimeV2 | 将观测帧绑定到目标窗口，统一执行 click、输入与热键，并保存动作收据。 |
| SmartLab pipeline | 写入并回读扫描参数，启动扫描，等待输出稳定及 `General Measurement completed` 弹窗。 |
| Safety Kernel | 校验扫描范围、参数回读和 `run_scan` 授权，阻止不完整或不确定的扫描动作。 |
| Xtalyst adapter | 固定连接 `https://app.xtalyst.com`，执行 survey、analysis、重试、轮询与任务恢复。 |
| Orchestrator | 推进单样品状态机，并根据分析审核结果完成、重复循环或进入人工审核。 |

确定性操作优先走 UIA/OCR；Qwen 用于难以规则化的视觉判断。所有实际输入都必须经过 RuntimeV2。

## 环境与安装

真实运行面向 Windows。仪器主机需要已登录的 SmartLab Studio、可用的目标 Flow、Python 3.10 或更高版本，以及可访问 Qwen 服务和 Xtalyst 的网络环境。

```powershell
git clone https://github.com/poiuytto/xrd-agent.git
cd xrd-agent
python -m pip install -e ".[windows]"
```

`windows` 依赖包含 Pillow、pywinauto、RapidOCR 和 onnxruntime。Qwen 默认使用项目配置的 `Qwen3.6-27B` 服务；需要时可在 `native-run` 中用 `--endpoint`、`--model` 覆盖。

## 操作入口

推荐使用统一控制台填写样品与粗扫参数，并实时查看状态机、Qwen 截图、UI 动作及后置条件验证：

```powershell
python -m smartlab_xrd.cli agent-dashboard `
  --artifact-dir .\artifacts `
  --geometry auto
```

上机前先执行无输入检查。`native-check` 只截图并报告窗口状态；`native-ui-check` 额外输出 UIA 控件与 OCR 文本；`native-ui-benchmark` 可在随机移动、缩放窗口后验证识别和白名单安全点击。

```powershell
python -m smartlab_xrd.cli native-check `
  --target-window "SmartLab Studio" `
  --artifact-dir .\artifacts

python -m smartlab_xrd.cli native-ui-check `
  --target-window "SmartLab Studio" `
  --artifact-dir .\artifacts
```

单样品闭环可直接从 CLI 启动。粗扫默认值为 5–120°、0.01° step、20°/min；可通过参数覆盖。精扫参数由 Xtalyst Scan Advisor 提供，并在确定性范围校验后按当前策略接受。

```powershell
python -m smartlab_xrd.cli native-run `
  --run-id run_S01_001 `
  --appointment-no A01 `
  --project-no P01 `
  --sample-no S01 `
  --elements Si `
  --crystal-system cubic `
  --artifact-dir .\artifacts `
  --progress text
```

当精扫已经完成而 Xtalyst 轮询暂时失败时，使用 `native-resume-analysis` 继续查询既有 job。只有服务端明确丢失任务时，才使用带 `--confirm-resubmit` 的 `native-resubmit-analysis` 重交分析。

仪表盘、窗口布局和监视器的详细使用方式见 [docs/agent-dashboard.md](docs/agent-dashboard.md)。

## 单样品工作流与产物

每个 cycle 依次执行：

```text
配置粗扫 → 参数回读 → 粗扫 → 等待输出 → Xtalyst survey → 接受精扫方案
→ 配置精扫 → 参数回读 → 精扫 → 等待输出 → Xtalyst analysis → 分析审核
```

扫描完成并不只依赖输出文件出现。系统会等待文件稳定，再等待 SmartLab 的 `General Measurement completed` 弹窗；`running` 和 `stopped` 都不会被误认为完成。

`--artifact-dir` 会保存可审计中间结果：

```text
artifacts/
  events.jsonl                 # 状态、Qwen、UI、Xtalyst 事件流
  frames/                      # 观测与验证截图
  actions/                     # 运行时动作收据
  pipeline/                    # phase 结果
  qwen/                        # 结构化调用记录
  xtalyst/                     # HTTP / job 追踪
  checkpoints/                 # 当前 checkpoint 原型
  outputs/<sample>/cycle_<NN>/ # 粗扫与精扫文件
```

`--progress text` 适合人工观察，`--progress jsonl` 适合写入文件或由外部监视器消费，`--progress none` 仅输出最终 JSON。

## 后续规划

下一阶段是人工换样确认下的串行多样品批次：导入样品清单、逐个确认物理样品身份、复用现有单样品 pipeline，并为每个样品隔离 artifact。

随后补齐 durable batch store、phase intent、动作收据、输出文件元数据和 Xtalyst job ID，使重启后能够区分已完成、可继续等待与必须人工确认的状态。

在串行批次稳定后，才考虑让已封存精扫文件的最终 analysis 与下一样品扫描重叠。自动进样器、条码适配和全自动无人值守运行不在当前交付范围内。
