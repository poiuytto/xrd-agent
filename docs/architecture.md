# Architecture

The orchestrator owns state, checkpoints and decisions. Agents produce typed observations, plans and reviews. Runtime v2 is the only input seam and translates `frame_norm` into pixels using the observation that authorized the action. Xtalyst is an HTTP seam with durable job identifiers and request traces.

The production path is intentionally coordinate-free: a planner never receives a full-screen calibration and the orchestrator never handles points.
