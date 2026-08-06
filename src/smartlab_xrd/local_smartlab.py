from __future__ import annotations

import argparse
import json
import tkinter as tk
from pathlib import Path


WINDOW_TITLE = "SmartLab Studio II - Local Simulator"


class SmartLabSimulator:
    def __init__(self, root: tk.Tk, *, sample_no: str, coarse_output: Path, fine_output: Path, state_path: Path) -> None:
        self.root = root
        self.sample_no = sample_no
        self.coarse_output = coarse_output
        self.fine_output = fine_output
        self.state_path = state_path
        self.phase = "COARSE"
        self.configured = False
        self.general_measurement_open = False
        self.status = tk.StringVar(value="READY")
        self.phase_text = tk.StringVar(value=self.phase)
        self.focused = tk.StringVar(value="none")
        self.dialog_text = tk.StringVar(value="true")
        self.message = tk.StringVar(value="Load the coarse scan configuration, then press Run.")
        self.manual_exchange_slit = tk.BooleanVar(value=True)
        self.detector_conditions = tk.BooleanVar(value=True)
        self.save_measured_data = tk.BooleanVar(value=False)
        self.save_path = tk.StringVar(value="runner-managed local artifact path")
        self.entries: dict[str, tk.Entry] = {}
        self.apply_button: tk.Button | None = None
        self.run_button: tk.Button | None = None
        self._build()
        self._save_state()

    def _build(self) -> None:
        self.root.title(WINDOW_TITLE)
        self.root.geometry("980x680+60+60")
        self.root.resizable(False, False)
        self.root.configure(bg="#eef3f8")

        header = tk.Frame(self.root, bg="#15324b", height=76)
        header.pack(fill="x")
        tk.Label(header, text="SmartLab Studio II", fg="white", bg="#15324b", font=("Segoe UI", 22, "bold")).pack(anchor="w", padx=26, pady=(12, 0))
        tk.Label(header, text="Local instrument-host simulator | no hardware motion", fg="#d6e7f5", bg="#15324b", font=("Segoe UI", 10)).pack(anchor="w", padx=28)

        body = tk.Frame(self.root, bg="#eef3f8")
        body.pack(fill="both", expand=True, padx=24, pady=18)
        self._build_navigation(body)
        self._build_metadata(body)
        self._build_scan_panel(body)
        self._build_status_panel(body)

    def _build_navigation(self, parent: tk.Frame) -> None:
        frame = tk.LabelFrame(parent, text="Flow Editor", bg="#eef3f8", font=("Segoe UI", 10, "bold"), padx=14, pady=8)
        frame.pack(fill="x", pady=(0, 12))
        self.measurement_button = tk.Button(frame, text="Open General Measurement", name="general_measurement", width=28, command=self.open_general_measurement)
        self.measurement_button.pack(side="left")
        tk.Label(frame, text="Dialog visible:", bg="#eef3f8").pack(side="left", padx=(24, 4))
        tk.Label(frame, textvariable=self.dialog_text, bg="#eef3f8", fg="#8b2d2d", font=("Segoe UI", 10, "bold")).pack(side="left")

    def _build_metadata(self, parent: tk.Frame) -> None:
        frame = tk.LabelFrame(parent, text="Measurement context", bg="#eef3f8", font=("Segoe UI", 10, "bold"), padx=14, pady=10)
        frame.pack(fill="x", pady=(0, 12))
        tk.Label(frame, text="Sample", bg="#eef3f8").grid(row=0, column=0, sticky="w")
        tk.Label(frame, text=self.sample_no, bg="#eef3f8", font=("Segoe UI", 10, "bold")).grid(row=0, column=1, sticky="w", padx=(8, 42))
        tk.Label(frame, text="Instrument", bg="#eef3f8").grid(row=0, column=2, sticky="w")
        tk.Label(frame, text="SmartLab Studio II / Cu Kα", bg="#eef3f8").grid(row=0, column=3, sticky="w", padx=8)
        tk.Label(frame, text="Workflow", bg="#eef3f8").grid(row=0, column=4, sticky="w", padx=(42, 0))
        tk.Label(frame, text="coarse → fine → analysis", bg="#eef3f8").grid(row=0, column=5, sticky="w", padx=8)
        options = tk.Frame(frame, bg="#eef3f8")
        options.grid(row=1, column=0, columnspan=6, sticky="w", pady=(14, 0))
        tk.Checkbutton(options, text="Manual exchange slit", variable=self.manual_exchange_slit, bg="#eef3f8").pack(side="left", padx=(0, 18))
        tk.Checkbutton(options, text="Detector conditions", variable=self.detector_conditions, bg="#eef3f8").pack(side="left", padx=(0, 18))
        tk.Checkbutton(options, text="Save measured data", variable=self.save_measured_data, bg="#eef3f8").pack(side="left")

    def _build_scan_panel(self, parent: tk.Frame) -> None:
        frame = tk.LabelFrame(parent, text="Scan setup", bg="#eef3f8", font=("Segoe UI", 10, "bold"), padx=14, pady=12)
        frame.pack(fill="x", pady=(0, 12))
        labels = [
            ("Scan mode", "1D_scan"),
            ("Start (deg)", "0.0"),
            ("Stop (deg)", "120.0"),
            ("Step (deg)", "0.01"),
            ("Speed (deg/min)", "20.0"),
        ]
        for column, (label, value) in enumerate(labels):
            tk.Label(frame, text=label, bg="#eef3f8").grid(row=0, column=column, sticky="w", padx=(0, 12))
            entry = tk.Entry(frame, width=17, name=_automation_name(label), font=("Segoe UI", 10))
            entry.insert(0, value)
            entry.bind("<FocusIn>", lambda _event, name=label, control=entry: self._focus_entry(name, control))
            entry.grid(row=1, column=column, sticky="we", padx=(0, 12), pady=(5, 0))
            self.entries[label] = entry

        button_row = tk.Frame(frame, bg="#eef3f8")
        button_row.grid(row=2, column=0, columnspan=5, sticky="w", pady=(18, 0))
        self.apply_button = tk.Button(button_row, text="Apply Configuration", name="apply_configuration", width=22, command=self.apply_configuration)
        self.apply_button.pack(side="left", padx=(0, 10))
        self.run_button = tk.Button(button_row, text="Run", name="run", width=16, command=self.run_scan)
        self.run_button.pack(side="left")
        tk.Label(button_row, textvariable=self.message, bg="#eef3f8", fg="#405466", wraplength=600, justify="left").pack(side="left", padx=18)
        path_row = tk.Frame(frame, bg="#eef3f8")
        path_row.grid(row=3, column=0, columnspan=5, sticky="w", pady=(12, 0))
        tk.Label(path_row, text="Save path", bg="#eef3f8").pack(side="left")
        tk.Label(path_row, textvariable=self.save_path, bg="#eef3f8", fg="#405466").pack(side="left", padx=14)

    def _build_status_panel(self, parent: tk.Frame) -> None:
        frame = tk.LabelFrame(parent, text="Live instrument state", bg="#eef3f8", font=("Segoe UI", 10, "bold"), padx=14, pady=14)
        frame.pack(fill="both", expand=True)
        rows = [("Phase", self.phase_text), ("Status", self.status), ("Focused control", self.focused)]
        for row, (label, value) in enumerate(rows):
            tk.Label(frame, text=label, bg="#eef3f8", font=("Segoe UI", 10, "bold")).grid(row=row, column=0, sticky="w", pady=6)
            tk.Label(frame, textvariable=value, bg="#eef3f8", fg="#183b56", font=("Segoe UI", 11)).grid(row=row, column=1, sticky="w", padx=18, pady=6)
        tk.Label(frame, text="Output files are created only under the local artifact directory.", bg="#eef3f8", fg="#405466").grid(row=3, column=0, columnspan=2, sticky="w", pady=(20, 5))

    def apply_configuration(self) -> None:
        if not self.general_measurement_open:
            self.status.set("GENERAL_MEASUREMENT_REQUIRED")
            self.message.set("Open General Measurement before configuring a scan.")
            return
        if not self.save_measured_data.get():
            self.status.set("SAVE_MEASURED_DATA_REQUIRED")
            self.message.set("Enable Save measured data before applying the scan configuration.")
            return
        expected = self._expected_values()
        actual = {label: entry.get() for label, entry in self.entries.items()}
        mismatched = [label for label, value in expected.items() if actual.get(label) != value]
        if mismatched:
            self.status.set("PARAMETER_MISMATCH")
            self.message.set(f"Correct these visible fields before Apply: {', '.join(mismatched)}.")
            self._save_state()
            return
        self.configured = True
        self.status.set("CONFIGURED")
        if self.apply_button is not None:
            self.apply_button.configure(state="disabled", text="Configuration Applied")
        self.message.set(f"{self.phase} configuration accepted. Qwen may now verify it before Run.")
        self._save_state()

    def open_general_measurement(self) -> None:
        self.general_measurement_open = True
        self.dialog_text.set("false")
        self.measurement_button.configure(state="disabled", text="General Measurement (open)")
        self.message.set("General Measurement is open. Configure Detector conditions and scan mode 1D(scan).")
        self._save_state()

    def run_scan(self) -> None:
        if not self.configured:
            self.status.set("CONFIGURATION_REQUIRED")
            self.message.set("Apply Configuration must be completed before Run.")
            return
        phase = self.phase
        self.configured = False
        self.status.set(f"SCANNING_{phase}")
        if self.run_button is not None:
            self.run_button.configure(state="disabled")
        self.message.set(f"Synthetic {phase.lower()} scan is running; no instrument motion is performed.")
        self._save_state()
        self.root.after(700, lambda: self._finish_scan(phase))

    def _finish_scan(self, phase: str) -> None:
        output = self.coarse_output if phase == "COARSE" else self.fine_output
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps({"simulator": True, "phase": phase, "sample_no": self.sample_no}, indent=2), encoding="utf-8")
        if phase == "COARSE":
            self.phase = "FINE"
            self.phase_text.set(self.phase)
            self.status.set("COARSE_OUTPUT_READY")
            self.message.set("Coarse output ready. The local Xtalyst adapter will provide the fine plan.")
            self._set_fine_defaults()
        else:
            self.status.set("FINE_OUTPUT_READY")
            self.message.set("Fine output ready. The local Xtalyst adapter can now analyze it.")
        self._save_state()

    def _set_fine_defaults(self) -> None:
        values = {"Start (deg)": "12.0", "Stop (deg)": "88.0", "Step (deg)": "0.05", "Speed (deg/min)": "5.0"}
        for label, value in values.items():
            entry = self.entries[label]
            entry.delete(0, "end")
            entry.insert(0, value)
        if self.apply_button is not None:
            self.apply_button.configure(state="normal", text="Apply Configuration")
        if self.run_button is not None:
            self.run_button.configure(state="normal")
        self._save_state()

    def _focus_entry(self, name: str, entry: tk.Entry) -> None:
        self.focused.set(name)
        entry.select_range(0, "end")

    def _expected_values(self) -> dict[str, str]:
        if self.phase == "COARSE":
            return {"Scan mode": "1D_scan", "Start (deg)": "5.0", "Stop (deg)": "120.0", "Step (deg)": "0.01", "Speed (deg/min)": "20.0"}
        return {"Scan mode": "1D_scan", "Start (deg)": "12.0", "Stop (deg)": "88.0", "Step (deg)": "0.05", "Speed (deg/min)": "5.0"}

    def _save_state(self) -> None:
        values = {label: entry.get() for label, entry in self.entries.items()}
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps({
            "phase": self.phase,
            "status": self.status.get(),
            "general_measurement_open": self.general_measurement_open,
            "manual_exchange_slit": self.manual_exchange_slit.get(),
            "detector_conditions": self.detector_conditions.get(),
            "save_measured_data": self.save_measured_data.get(),
            "values": values,
        }, ensure_ascii=False, indent=2), encoding="utf-8")


def _automation_name(label: str) -> str:
    return label.casefold().replace(" ", "_").replace("(", "").replace(")", "").replace("/", "_")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-no", required=True)
    parser.add_argument("--coarse-output", type=Path, required=True)
    parser.add_argument("--fine-output", type=Path, required=True)
    parser.add_argument("--state-path", type=Path, required=True)
    args = parser.parse_args(argv)
    root = tk.Tk()
    SmartLabSimulator(root, sample_no=args.sample_no, coarse_output=args.coarse_output, fine_output=args.fine_output, state_path=args.state_path)
    root.update_idletasks()
    root.lift()
    root.focus_force()
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
