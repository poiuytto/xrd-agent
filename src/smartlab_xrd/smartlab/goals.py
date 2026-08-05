from dataclasses import dataclass


@dataclass(frozen=True)
class CyclePolicy:
    max_cycles: int = 3
    stop_on_accepted_analysis: bool = True
    stop_on_same_recommendation: bool = True
    require_improvement: bool = True
    min_rwp_improvement: float = 2.0
