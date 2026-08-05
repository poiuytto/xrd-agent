from enum import Enum


class Permit(str, Enum):
    LOW_RISK_UI_ACTION = "low_risk_ui_action"
    HIGH_RISK_UI_ACTION = "high_risk_ui_action"
    RUN_SCAN = "run_scan"
