# End-to-end validation record

## 2026-08-13 — Native SmartLab/Xtalyst closed loop

The current `smartlab-xrd-agent` version completed every automated state in a
live SmartLab run and reached its designed terminal handoff:

```text
READY
→ CONFIGURE_COARSE → VERIFY_COARSE → RUN_COARSE → WAIT_COARSE_OUTPUT
→ XTALYST_SURVEY → REVIEW_FINE_PLAN
→ CONFIGURE_FINE → VERIFY_FINE → RUN_FINE → WAIT_FINE_OUTPUT
→ XTALYST_ANALYSIS → REVIEW_ANALYSIS → MANUAL_REVIEW
```

This validates the complete operational chain: deterministic SmartLab coarse
and fine-scan configuration/readback, dialog-scoped Run dispatch, output-file
collection, Xtalyst survey, acceptance of the Xtalyst fine-scan advice,
analysis-job completion, and the final analysis-review handoff.

The terminal state was intentionally `MANUAL_REVIEW`, rather than `COMPLETE`.
Xtalyst job `fed5f869-1fa6-45e9-a6e2-3fb9b375c782` reported a cubic CoSi
single-phase candidate but an unreliable fit (`Rp=127.73`, `Rwp=187.37`). Its
multi-phase candidate-discovery attempt returned `CPICANNUnavailable`, so the
reported lattice and phase identification must not be treated as a material
conclusion. The agent preserved this distinction and stopped without claiming
a reliable result.

Consequently, the validated claim is: **the current agent can complete the
full automated coarse-scan → Xtalyst survey → fine-scan → Xtalyst analysis
state machine and produce the correct safety terminal state.** Scientific
acceptance of a poor-fit sample remains an operator/manual-analysis decision.
