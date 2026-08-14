# State machine

The finite pipeline is `READY → CONFIGURE_COARSE → VERIFY_COARSE → RUN_COARSE → WAIT_COARSE_OUTPUT → XTALYST_SURVEY → REVIEW_FINE_PLAN → CONFIGURE_FINE → VERIFY_FINE → RUN_FINE → WAIT_FINE_OUTPUT → XTALYST_ANALYSIS → REVIEW_ANALYSIS`. `REVIEW_FINE_PLAN` records and accepts the Xtalyst Scan Advisor result after deterministic parameter-limit validation; it is not an LLM gate. Analysis review ends in `COMPLETE`, `REPEAT_CYCLE`, or `MANUAL_REVIEW`; cycle policy always bounds repeats.

For native SmartLab runs, each `WAIT_*_OUTPUT` state requires both a stable output file and an explicit `General Measurement completed` dialog. The runner then acknowledges only that dialog's scoped `OK`; `running` and `stopped` dialogs never satisfy scan completion, and setup agents are forbidden from selecting `Stop`.

The live end-to-end validation record, including a completed run that correctly
reached `MANUAL_REVIEW` for an unreliable Xtalyst result, is in
[`validation-record.md`](validation-record.md).

The current implementation status and the proposed durable multi-sample
continuous-run design are documented in
[`project-status-and-continuous-workflow.md`](project-status-and-continuous-workflow.md).
