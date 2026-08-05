from __future__ import annotations

from ..domain.states import PipelineState


class RecoveryManager:
    def recoverable_state(self, checkpoint: dict | None) -> PipelineState:
        if not checkpoint:
            return PipelineState.READY
        state = PipelineState(checkpoint["state"])
        # A checkpoint at an in-flight action is resumed by re-observing its boundary.
        if state in {PipelineState.RUN_COARSE, PipelineState.RUN_FINE}:
            return PipelineState(state.value.replace("RUN_", "VERIFY_"))
        return state
