class ScanReadbackAgent:
    def read(self, state: dict) -> dict:
        """Read-only seam; a real implementation supplies vision/UIA observations."""
        return dict(state)
