# Safety model

Safety is deterministic and runs before the GUI action. It validates sample path components, scan ranges, duration, cycle limits and the explicit `verified` flag. Runtime additionally rejects stale frames, foreground loss, occlusion, unsupported action types and out-of-region points. `native-run` acquires a Windows named process lease keyed by the target window, so two Agent processes cannot control the same interactive SmartLab session concurrently. A `status: ok` receipt means only that the input event was sent; postconditions are a separate verifier responsibility.
