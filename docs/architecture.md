# Architecture

The orchestrator owns state, checkpoints and decisions. Agents produce typed observations, plans and reviews. Runtime v2 is the only input seam and translates `frame_norm` into pixels using the observation that authorized the action. Xtalyst is an HTTP seam with durable job identifiers and request traces.

The production path is intentionally coordinate-free: a planner never receives a full-screen calibration and the orchestrator never handles points.

## High-risk dialog actions

`DialogActionAgent` is the deep module for high-risk actions with duplicate labels, such as **Run**. Its interface is deliberately small: callers request a labeled control inside a named dialog and provide the required postcondition. The module owns the coordination between three distinct capabilities:

- `DialogLayoutAgent` asks Qwen only for semantic geometry: the normalized bounds of the named visible dialog. It never returns a click point or chooses an action.
- `SmartLabLocator` is the precision adapter. It searches UI Automation first, then RapidOCR, for an exact enabled label only within the Qwen-confirmed region.
- `UIVerifierAgent` remains independent and verifies the visible state change after Runtime v2 dispatches the authorized action.

The module's invariant is that an action is emitted only when the dialog name, its region, and exactly one UIA/OCR candidate agree. The contract requests decimal `0..1` coordinates. For the narrow model formatting error `184` instead of `0.184`, the module accepts a complete `0..1000` per-mille rectangle and records `per_mille_recovered`; it never guesses from larger screen-pixel values. If a first layout contains no unique candidate, the module may request one more Qwen layout constrained to include the required control label and the complete dialog footer. It never widens a region by itself. Low Qwen confidence, a candidate outside the dialog, or multiple candidates after that retry is a safe refusal rather than a fallback to full-screen text matching. This is the seam that prevents the ribbon's `Run` from being confused with the `Run` button in General Measurement.
