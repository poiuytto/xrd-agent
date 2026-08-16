# smartlab-xrd-agent

## Agent 运行控制台与实时监视 GUI

使用 `python -m smartlab_xrd.cli agent-dashboard --artifact-dir .\artifacts --geometry auto` 可以打开统一
控制台：填写样品与粗扫参数后直接启动 `native-run`，并实时查看状态机、Agent/Qwen 调用、
UI 动作验证以及 LLM 当前识别的 SmartLab 截图。仪器主机上应将界面放在第二显示器或
SmartLab 窗口之外。完整说明见
[`docs/agent-dashboard.md`](docs/agent-dashboard.md)。

当前能力边界、已验证结果和连续多样品运行的分阶段设计见
[`docs/project-status-and-continuous-workflow.md`](docs/project-status-and-continuous-workflow.md)。

## 本机真实 Qwen + SmartLab UI 闭环

除了单按钮 smoke test，本项目现在提供完整的本机 SmartLab UI 仿真器。它启动一个可见的 SmartLab Studio II 窗口，使用真实的 Windows `RuntimeV2`、`SendInput`、截图、RapidOCR/UIA 和 Qwen3.6，执行：

```text
粗扫配置 → 粗扫运行 → 输出文件 → Xtalyst survey → 精扫方案 Qwen 审核
→ 精扫配置 → 精扫运行 → 输出文件 → Xtalyst analysis → 分析 Qwen 审核
```

运行命令：

```powershell
python -m smartlab_xrd.cli local-smartlab-run `
  --artifact-dir .artifacts-local-smartlab `
  --run-id local_S01_001 `
  --appointment-no A01 `
  --project-no P01 `
  --sample-no S01 `
  --elements Al,O
```

默认使用用户配置的 `Qwen3.6-27B` endpoint，也可以传入 `--endpoint` 和 `--model`。仿真器不连接真实仪器；Xtalyst HTTP 被替换为本地协议仿真，但仍经过生产版 `XtalystAdapter`。输出包括：

- `local_smartlab/result.json`：完整状态历史和分析结果；
- `qwen/calls.json`：每次真实 Qwen 请求的 prompt、图片、contract 和结构化响应；
- `xtalyst/calls.json`：本地 Xtalyst API 调用轨迹；
- `pipeline/*.json`、`frames/*.png` 和粗扫/精扫产物。

该命令用于验证 LLM 和状态机，不会驱动 SmartLab 硬件。实际接入仪器仍需先执行 `native-check` / `native-ui-check`，再进行人工确认和低风险短扫描。

## 中间过程输出

`native-run` 和 `local-smartlab-run` 默认将中间过程写到 stderr，最终 JSON 仍写到 stdout：

```powershell
python -m smartlab_xrd.cli native-run ... --progress text
python -m smartlab_xrd.cli native-run ... --progress jsonl 2> .\artifacts\progress.jsonl
python -m smartlab_xrd.cli native-run ... --progress none
```

`text` 会显示状态机阶段、Qwen 结果、UI 动作验证和扫描/Xtalyst阶段；`jsonl` 适合终端监控或后处理。

真实 Windows UI 动作后的默认稳定等待时间为 0.8 秒，可通过 `--ui-settle-delay 1.5` 调整。

`native-goal` / `native-run` 截图或执行原生输入时会短暂借用 SmartLab 的前台焦点，完成后恢复用户此前（或动作等待期间最新）使用的窗口。因此 Qwen 推理、Xtalyst 请求和扫描等待期间可以操作其他应用。鼠标/键盘动作本身仍要求 SmartLab 在前台；若系统拒绝聚焦，RuntimeV2 会停止而不会把输入发送给其他应用。此时请检查 `--target-window` 与 `native-check` 输出后再重试。

独立的新版本 SmartLab XRD agent。项目围绕明确的 seam 组织：Qwen 只观察和提议，GUI Runtime v2 只负责窗口锚定输入，Safety Kernel 负责确定性审批，Orchestrator 只管理状态和结果。

当前版本提供：

- `observe(target)` / `dispatch(command)` Runtime v2 契约；
- frame 绑定、窗口变化拒绝、动作互斥和 action 幂等；
- 粗扫 → Xtalyst survey → 精扫 → analysis 的有限循环状态机；
- Xtalyst HTTP 传输层的重试、幂等、原始轨迹和任务恢复；
- dry-run 模拟执行器、replay 事件存储和批量样品队列；
- Qwen 结构化 contract，默认拒绝低置信度和不完整输出。

## 快速开始

```powershell
cd smartlab-xrd-agent
python -m pip install -e ".[windows]"
python -m smartlab_xrd.cli demo --artifact-dir .artifacts
python -m smartlab_xrd.cli local-closed-loop --artifact-dir .artifacts-local
python -m pytest
```

`demo` 不接触真实桌面或网络，会运行一个完整的 dry-run 闭环并写入截图占位、动作、参数和事件轨迹。仪器主机上可先运行以下无输入探测：

`local-closed-loop` 会启动一个本地 Tkinter 目标软件，使用 UIA/OCR 定位 `Run`，通过 RuntimeV2 点击，并从 UIA/OCR 读回 `COMPLETED`；它不连接 SmartLab、Xtalyst 或 Qwen。

```powershell
python -m smartlab_xrd.cli native-check --target-window "SmartLab Studio" --artifact-dir .\artifacts
python -m smartlab_xrd.cli native-ui-check --target-window "SmartLab Studio" --artifact-dir .\artifacts
```

`native-check` 会枚举真实窗口并截取当前 frame，但不会点击。真实控制使用本项目的 `build_windows_runtime()`、Windows 原生 `SendInput` 和 Pillow 截图，不启动旧 GUI Runtime。扫描按钮定位优先使用 pywinauto UIA，UIA 不暴露控件时回退 RapidOCR；最终输入仍统一经过 RuntimeV2。接入实际工作流前必须完成无测量 GUI 验收和低风险短扫描验收。

`native-ui-check` 还会输出 UIA 控件树和 RapidOCR 文字框，专门用于确认 SmartLab 主机上的按钮是否能被语义定位；该命令不会发送输入。

低风险 GUI 操作可以通过 Qwen 闭环执行：

```powershell
python -m smartlab_xrd.cli native-goal `
  --goal "打开 General Measurement 并确认当前窗口没有阻塞弹窗" `
  --target-window "SmartLab Studio"
```

默认使用 Qwen3.6 endpoint `http://118.145.32.160:21280/v1/chat/completions`，请求参数为 `max_tokens=1024`、`temperature=0.7`、`enable_thinking=false`；也可以用 `--endpoint` 覆盖。该入口每次只执行一个原子动作，并在下一帧独立验证；它不会授予 Qwen `Run` 权限。扫描启动必须由业务层在参数读回验证和 Safety Kernel 审批后发出 `run_scan` permit。

真实闭环入口为 `native-run`：

```powershell
python -m smartlab_xrd.cli native-run `
  --run-id run_S01_001 `
  --appointment-no A01 `
  --project-no P01 `
  --sample-no S01 `
  --elements Al,O `
  --artifact-dir .\artifacts
```

该命令会逐状态执行粗扫、等待文件、Xtalyst survey、精扫、分析轮询和 Qwen review；输出位于 `artifacts/outputs/<sample>/cycle_NN/`。Xtalyst 服务地址固定为 `https://app.xtalyst.com`；首次上机必须先用 `native-check`。

如果精扫和 Xtalyst job 已提交，但仅轮询阶段遇到临时网关错误，可不再操作 SmartLab，使用已有精扫文件恢复查询：

```powershell
python -m smartlab_xrd.cli native-resume-analysis `
  --artifact-dir .\artifacts_1 `
  --fine-file .\artifacts_1\outputs\S01\cycle_01\S01_fine_001.rasx `
  --job-id 7b28d3be-660d-46ff-ac02-cf3e423ac528
```

若 Xtalyst 明确报告 job 因服务端重启而丢失，可在保留粗扫和精扫文件的前提下，显式确认后仅重新提交分析：

```powershell
python -m smartlab_xrd.cli native-resubmit-analysis `
  --artifact-dir .\artifacts_1 `
  --coarse-file .\artifacts_1\outputs\S01\cycle_01\S01_coarse_001.rasx `
  --fine-file .\artifacts_1\outputs\S01\cycle_01\S01_fine_001.rasx `
  --appointment-no A01 --project-no P01 --sample-no S01 --elements Al,O `
  --confirm-resubmit
```

## 生产安全边界

生产代码不接受全屏坐标。Planner 只能输出 `frame_norm`，Runtime 在执行前重新核对对应 frame 的窗口矩形、前台状态、遮挡比例和 permit。`Run` 需要同时满足 `verified=True` 与 Safety Kernel 的 `run_scan` 审批；过期 frame、重复但参数不同的 action、遮挡和不确定状态都会拒绝或安全停止。

旧工程只在 `docs/legacy-reference.md` 中作为行为参考，不是本项目的 import 或运行依赖。
