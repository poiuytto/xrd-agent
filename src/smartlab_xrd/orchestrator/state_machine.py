from __future__ import annotations

from ..domain.errors import UnknownStateError
from ..domain.states import PipelineState


TRANSITIONS = {
    PipelineState.READY: {PipelineState.CONFIGURE_COARSE},
    PipelineState.CONFIGURE_COARSE: {PipelineState.VERIFY_COARSE},
    PipelineState.VERIFY_COARSE: {PipelineState.RUN_COARSE},
    PipelineState.RUN_COARSE: {PipelineState.WAIT_COARSE_OUTPUT},
    PipelineState.WAIT_COARSE_OUTPUT: {PipelineState.XTALYST_SURVEY},
    PipelineState.XTALYST_SURVEY: {PipelineState.REVIEW_FINE_PLAN},
    PipelineState.REVIEW_FINE_PLAN: {PipelineState.CONFIGURE_FINE},
    PipelineState.CONFIGURE_FINE: {PipelineState.VERIFY_FINE},
    PipelineState.VERIFY_FINE: {PipelineState.RUN_FINE},
    PipelineState.RUN_FINE: {PipelineState.WAIT_FINE_OUTPUT},
    PipelineState.WAIT_FINE_OUTPUT: {PipelineState.XTALYST_ANALYSIS},
    PipelineState.XTALYST_ANALYSIS: {PipelineState.REVIEW_ANALYSIS},
    PipelineState.REVIEW_ANALYSIS: {PipelineState.COMPLETE, PipelineState.REPEAT_CYCLE, PipelineState.MANUAL_REVIEW},
    PipelineState.REPEAT_CYCLE: {PipelineState.READY},
}


class StateMachine:
    def __init__(self, initial: PipelineState = PipelineState.READY) -> None:
        self.state = initial
        self.history = [initial]

    def transition(self, next_state: PipelineState) -> PipelineState:
        if next_state not in TRANSITIONS.get(self.state, set()):
            raise UnknownStateError(f"unsafe transition {self.state.value} -> {next_state.value}")
        self.state = next_state
        self.history.append(next_state)
        return self.state
