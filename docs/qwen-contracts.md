# Qwen contracts

Vision, planner and analysis review use independent JSON contracts. Planner points must be `frame_norm`, and it may return only one atomic action. Confidence below the configured threshold is not executable. `native-goal` maps planner output to low-risk commands only. Verification is a separate request and is not inferred from the input receipt.
