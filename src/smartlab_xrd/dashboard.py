from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TimelineEntry:
    timestamp: str
    kind: str
    summary: str
    severity: str
    detail: dict[str, Any]
    image: Path | None = None


@dataclass(frozen=True)
class MonitorBounds:
    x: int
    y: int
    width: int
    height: int
    primary: bool
    name: str


@dataclass(frozen=True)
class DashboardPlacement:
    x: int
    y: int
    width: int
    height: int
    secondary: bool
    monitor: str


@dataclass(frozen=True)
class NativeRunRequest:
    run_id: str
    appointment_no: str
    project_no: str
    sample_no: str
    elements: str
    crystal_system: str
    target_window: str
    coarse_start: float
    coarse_stop: float
    coarse_step: float
    coarse_speed: float
    max_cycles: int

    @classmethod
    def from_strings(cls, values: dict[str, str]) -> "NativeRunRequest":
        required = ("run_id", "appointment_no", "project_no", "sample_no", "elements", "target_window")
        missing = [name for name in required if not str(values.get(name, "")).strip()]
        if missing:
            raise ValueError(f"required frontend parameters are empty: {', '.join(missing)}")
        try:
            coarse_start = float(values["coarse_start"])
            coarse_stop = float(values["coarse_stop"])
            coarse_step = float(values["coarse_step"])
            coarse_speed = float(values["coarse_speed"])
            max_cycles = int(values["max_cycles"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("scan parameters must contain valid numbers") from exc
        if coarse_stop <= coarse_start:
            raise ValueError("coarse_stop must be greater than coarse_start")
        if coarse_step <= 0 or coarse_speed <= 0:
            raise ValueError("coarse_step and coarse_speed must be positive")
        if max_cycles < 1:
            raise ValueError("max_cycles must be at least one")
        return cls(
            run_id=values["run_id"].strip(),
            appointment_no=values["appointment_no"].strip(),
            project_no=values["project_no"].strip(),
            sample_no=values["sample_no"].strip(),
            elements=values.get("elements", "").strip(),
            crystal_system=values.get("crystal_system", "").strip(),
            target_window=values["target_window"].strip(),
            coarse_start=coarse_start,
            coarse_stop=coarse_stop,
            coarse_step=coarse_step,
            coarse_speed=coarse_speed,
            max_cycles=max_cycles,
        )

    def cli_args(self, artifact_dir: Path) -> list[str]:
        args = [
            "native-run",
            "--run-id", self.run_id,
            "--appointment-no", self.appointment_no,
            "--project-no", self.project_no,
            "--sample-no", self.sample_no,
            "--elements", self.elements,
        ]
        if self.crystal_system:
            args.extend(("--crystal-system", self.crystal_system))
        args.extend((
            "--target-window", self.target_window,
            "--coarse-start", str(self.coarse_start),
            "--coarse-stop", str(self.coarse_stop),
            "--coarse-step", str(self.coarse_step),
            "--coarse-speed", str(self.coarse_speed),
            "--max-cycles", str(self.max_cycles),
            "--artifact-dir", str(artifact_dir.resolve()),
            "--progress", "none",
        ))
        return args


class DashboardModel:
    """Pure projection of persisted agent events for the read-only GUI."""

    def __init__(self, *, max_entries: int = 500) -> None:
        self.max_entries = max_entries
        self.run_id = "-"
        self.state = "IDLE"
        self.cycle: int | str = "-"
        self.agent = "-"
        self.qwen_status = "空闲"
        self.last_action = "-"
        self.current_image: Path | None = None
        self.image_count = 0
        self.detail: dict[str, Any] = {}
        self.timeline: list[TimelineEntry] = []

    def apply(self, event: dict[str, Any]) -> TimelineEntry:
        name = str(event.get("name") or "unknown")
        payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
        self.run_id = str(event.get("run_id") or self.run_id)
        timestamp = str(event.get("timestamp") or "")
        severity = "normal"
        image = _event_image(payload)

        if name == "state_changed":
            self.state = str(payload.get("state") or self.state)
            self.cycle = payload.get("cycle", self.cycle)
            summary = f"cycle {self.cycle} → {self.state}"
            self.detail = payload
        elif name == "run_started":
            sample = (payload.get("sample") or {}).get("sample_no", "-")
            self.state = "RUNNING"
            summary = f"run started · sample={sample}"
            self.detail = payload
        elif name == "run_completed":
            self.state = "COMPLETE"
            summary = f"run completed · cycle={payload.get('cycle', self.cycle)}"
            self.detail = payload
        elif name == "manual_review_required":
            self.state = "MANUAL_REVIEW"
            severity = "warning"
            summary = f"manual review · {payload.get('reason', 'reason unavailable')}"
            self.detail = payload
        elif name == "qwen_started":
            self.agent = str((payload.get("context") or {}).get("agent") or "unknown")
            self.qwen_status = "识别中"
            self._set_visual(payload)
            summary = f"{self.agent} · Qwen 识别开始 · attempt={payload.get('attempt', '?')}"
            self.detail = {
                "agent": self.agent,
                "schema_required": payload.get("schema_required", []),
                "images": _image_strings(payload),
            }
            image = self.current_image
        elif name == "qwen_completed":
            self.agent = str((payload.get("context") or {}).get("agent") or self.agent)
            self.qwen_status = "完成"
            self._set_visual(payload)
            response = payload.get("response") if isinstance(payload.get("response"), dict) else {}
            summary = _qwen_summary(self.agent, response)
            self.detail = response
            image = self.current_image
        elif name == "qwen_retry":
            self.agent = str((payload.get("context") or {}).get("agent") or self.agent)
            self.qwen_status = "重试"
            severity = "warning"
            summary = f"{self.agent} · Qwen retry · {payload.get('error', '')}"
            self.detail = payload
        elif name == "qwen_error":
            self.agent = str((payload.get("context") or {}).get("agent") or self.agent)
            self.qwen_status = "错误"
            severity = "error"
            summary = f"{self.agent} · Qwen error · {payload.get('error', '')}"
            self.detail = payload
        elif name == "ui_action_progress":
            plan = payload.get("plan") if isinstance(payload.get("plan"), dict) else {}
            verification = payload.get("verification") if isinstance(payload.get("verification"), dict) else {}
            action = str(plan.get("action") or "unknown")
            target = str(plan.get("target") or "unknown")
            self.last_action = f"{action} → {target}"
            status = payload.get("status", "ok")
            if status == "failed":
                severity = "error"
                summary = f"{self.last_action} · FAILED · {payload.get('error', '')}"
            else:
                verified = verification.get("satisfied", "n/a")
                severity = "warning" if status == "retry" or verified is False else "normal"
                summary = f"{self.last_action} · verified={verified}"
            self.detail = payload
        elif name == "ui_action_lifecycle":
            stage = str(payload.get("stage") or "unknown")
            plan = payload.get("plan") if isinstance(payload.get("plan"), dict) else {}
            action = str(plan.get("action") or "")
            target = str(plan.get("target") or "")
            if action or target:
                self.last_action = f"{action or '?'} → {target or '?'}"
            severity = "error" if stage == "failed" else "normal"
            summary = f"UI action · {stage}"
            if action or target:
                summary += f" · {self.last_action}"
            if payload.get("error"):
                summary += f" · {payload['error']}"
            self.detail = payload
            if image is not None:
                self.current_image = image
                self.image_count = 1
        elif name == "native_pipeline_phase_failed":
            self.state = f"ERROR:{payload.get('phase', 'unknown')}"
            severity = "error"
            summary = f"{payload.get('phase', 'phase')} failed · {payload.get('error', '')}"
            self.detail = payload
        elif name.startswith("native_pipeline_"):
            phase = name.removeprefix("native_pipeline_")
            summary = f"phase {phase} · {_result_summary(payload.get('result'))}"
            self.detail = payload
        elif name == "xtalyst_job_status":
            summary = f"Xtalyst · {payload.get('status', '?')} · {payload.get('stage', 'unknown')}"
            self.detail = payload
        else:
            summary = name
            self.detail = payload

        entry = TimelineEntry(timestamp, name, summary, severity, self.detail, image)
        self.timeline.append(entry)
        if len(self.timeline) > self.max_entries:
            del self.timeline[: len(self.timeline) - self.max_entries]
        return entry

    def _set_visual(self, payload: dict[str, Any]) -> None:
        images = [Path(value) for value in _image_strings(payload)]
        self.image_count = len(images)
        if images:
            self.current_image = images[-1]


class EventTailReader:
    """Incrementally read complete UTF-8 JSONL records without blocking writers."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.offset = 0
        self.buffer = b""

    def read_new(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        size = self.path.stat().st_size
        if size < self.offset:
            self.offset = 0
            self.buffer = b""
        with self.path.open("rb") as stream:
            stream.seek(self.offset)
            chunk = stream.read()
            self.offset = stream.tell()
        if not chunk:
            return []
        parts = (self.buffer + chunk).split(b"\n")
        self.buffer = parts.pop()
        events = []
        for raw in parts:
            if not raw.strip():
                continue
            try:
                value = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if isinstance(value, dict):
                events.append(value)
        return events


def resolve_image_path(recorded: Path, artifact_dir: Path) -> Path:
    if recorded.is_absolute():
        return recorded.resolve()
    candidates = (
        Path.cwd() / recorded,
        artifact_dir.parent / recorded,
        artifact_dir / recorded,
        artifact_dir / "frames" / recorded.name,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return candidates[1].resolve()


def run_dashboard(
    artifact_dir: Path,
    *,
    poll_ms: int = 300,
    geometry: str = "auto",
    title: str = "SmartLab XRD Agent Console",
) -> None:
    if poll_ms < 100:
        raise ValueError("dashboard poll interval must be at least 100 ms")
    if not geometry:
        geometry = "auto"
    artifact_dir = artifact_dir.resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)
    _DashboardWindow(artifact_dir, poll_ms=poll_ms, geometry=geometry, title=title).run()


class _DashboardWindow:
    def __init__(self, artifact_dir: Path, *, poll_ms: int, geometry: str, title: str) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.tk = tk
        self.ttk = ttk
        self.artifact_dir = artifact_dir
        self.poll_ms = poll_ms
        self.reader = EventTailReader(artifact_dir / "events.jsonl")
        self.model = DashboardModel()
        self.rendered_entries = 0
        self.displayed_image: Path | None = None
        self.photo = None
        self.agent_process: subprocess.Popen | None = None
        self.agent_log = None
        self.agent_log_path: Path | None = None

        root = tk.Tk()
        self.root = root
        root.title(title)
        self.placement: DashboardPlacement | None = None
        if geometry.strip().casefold() == "auto":
            monitors = enumerate_monitors()
            if not monitors:
                monitors = [MonitorBounds(0, 0, root.winfo_screenwidth(), root.winfo_screenheight(), True, "default")]
            self.placement = choose_dashboard_placement(monitors)
            root.minsize(*dashboard_min_size(self.placement))
            root.withdraw()
            root.geometry(f"{self.placement.width}x{self.placement.height}+0+0")
        else:
            root.minsize(640, 480)
            root.geometry(geometry)
        root.configure(bg="#111827")
        self._build()
        root.protocol("WM_DELETE_WINDOW", self._close)
        if self.placement is not None:
            root.deiconify()
            root.update_idletasks()
            _set_absolute_window_rect(root, self.placement)
            root.update_idletasks()

    def run(self) -> None:
        self.root.after(50, self._poll)
        self.root.mainloop()

    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("Card.TFrame", background="#1f2937")
        style.configure("CardTitle.TLabel", background="#1f2937", foreground="#9ca3af", font=("Segoe UI", 9))
        style.configure("CardValue.TLabel", background="#1f2937", foreground="#f9fafb", font=("Segoe UI Semibold", 13))
        style.configure("Treeview", background="#111827", foreground="#e5e7eb", fieldbackground="#111827", rowheight=28)
        style.configure("Treeview.Heading", background="#374151", foreground="#f9fafb")
        style.map("Treeview", background=[("selected", "#1d4ed8")])

        top = ttk.Frame(self.root, padding=(14, 12))
        top.pack(fill="x")
        self.labels = {}
        for column, (key, title) in enumerate((
            ("state", "状态"), ("cycle", "Cycle"), ("agent", "当前 Agent"),
            ("qwen", "Qwen"), ("action", "最近动作"),
        )):
            card = ttk.Frame(top, style="Card.TFrame", padding=(12, 8))
            card.grid(row=0, column=column, sticky="nsew", padx=4)
            ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w")
            label = ttk.Label(card, text="-", style="CardValue.TLabel")
            label.pack(anchor="w", pady=(3, 0))
            self.labels[key] = label
            top.columnconfigure(column, weight=1)

        if self.placement is not None and self.placement.secondary:
            safety_text = (
                f"Agent 控制台｜auto 已放置到 {self.placement.monitor}："
                f"({self.placement.x}, {self.placement.y})"
            )
            safety_bg = "#14532d"
        elif self.placement is not None:
            safety_text = "Agent 控制台｜仅检测到单显示器；运行 SmartLab 时请勿让此窗口覆盖目标窗口"
            safety_bg = "#991b1b"
        else:
            safety_text = "Agent 控制台｜请确认指定位置不覆盖 SmartLab"
            safety_bg = "#78350f"
        warning = tk.Label(
            self.root,
            text=safety_text,
            bg=safety_bg,
            fg="#fef3c7",
            anchor="w",
            padx=16,
            pady=6,
            font=("Microsoft YaHei UI", 10),
        )
        warning.pack(fill="x")

        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=14, pady=12)
        left = ttk.Frame(body)
        right = ttk.Frame(body)
        body.add(left, weight=2)
        body.add(right, weight=3)

        self._build_run_form(left)
        ttk.Separator(left, orient="horizontal").pack(fill="x", pady=(8, 8))
        ttk.Label(left, text="Agent 操作时间线", font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", pady=(0, 6))
        self.tree = ttk.Treeview(left, columns=("time", "kind", "summary"), show="headings", selectmode="browse")
        self.tree.heading("time", text="时间")
        self.tree.heading("kind", text="类型")
        self.tree.heading("summary", text="内容")
        self.tree.column("time", width=92, stretch=False)
        self.tree.column("kind", width=150, stretch=False)
        self.tree.column("summary", width=440, stretch=True)
        self.tree.tag_configure("error", foreground="#fca5a5")
        self.tree.tag_configure("warning", foreground="#fcd34d")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._select_entry)

        ttk.Label(right, text="LLM 当前视觉输入", font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", pady=(0, 6))
        self.image_meta = ttk.Label(right, text="等待视觉 Agent 截图…")
        self.image_meta.pack(anchor="w", pady=(0, 6))
        self.image_label = tk.Label(right, bg="#030712", fg="#9ca3af", text="暂无截图", anchor="center")
        self.image_label.pack(fill="both", expand=True)

        ttk.Label(right, text="识别结果 / 动作详情", font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w", pady=(10, 4))
        self.detail = tk.Text(
            right,
            height=10,
            bg="#0f172a",
            fg="#d1fae5",
            insertbackground="#f9fafb",
            relief="flat",
            font=("Cascadia Mono", 9),
            wrap="word",
        )
        self.detail.pack(fill="x")
        self.detail.configure(state="disabled")

    def _build_run_form(self, parent) -> None:
        tk, ttk = self.tk, self.ttk
        defaults = {
            "run_id": "run_S01_001",
            "appointment_no": "A01",
            "project_no": "P01",
            "sample_no": "S01",
            "elements": "Si",
            "crystal_system": "cubic",
            "target_window": "SmartLab Studio",
            "coarse_start": "5.0",
            "coarse_stop": "120.0",
            "coarse_step": "0.01",
            "coarse_speed": "20.0",
            "max_cycles": "3",
        }
        saved = self._load_form_values()
        defaults.update({key: str(value) for key, value in saved.items() if key in defaults})
        self.run_vars = {name: tk.StringVar(value=value) for name, value in defaults.items()}

        frame = ttk.LabelFrame(parent, text="运行参数", padding=(8, 6))
        frame.pack(fill="x")
        fields = (
            ("run_id", "Run ID"),
            ("sample_no", "样品号"),
            ("appointment_no", "预约号"),
            ("project_no", "项目号"),
            ("elements", "元素"),
            ("crystal_system", "晶系"),
            ("coarse_start", "粗扫 Start"),
            ("coarse_stop", "粗扫 Stop"),
            ("coarse_step", "Step"),
            ("coarse_speed", "Speed"),
            ("max_cycles", "最大循环"),
            ("target_window", "目标窗口"),
        )
        for index, (name, label) in enumerate(fields):
            row, pair = divmod(index, 2)
            base_column = pair * 2
            ttk.Label(frame, text=label).grid(row=row, column=base_column, sticky="w", padx=(2, 4), pady=2)
            ttk.Entry(frame, textvariable=self.run_vars[name], width=20).grid(
                row=row,
                column=base_column + 1,
                sticky="ew",
                padx=(0, 8),
                pady=2,
            )
        frame.columnconfigure(1, weight=1)
        frame.columnconfigure(3, weight=1)

        controls = ttk.Frame(frame)
        controls.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(7, 1))
        self.start_button = ttk.Button(controls, text="启动 Agent", command=self._start_agent)
        self.start_button.pack(side="left")
        self.run_status = tk.Label(
            controls,
            text=f"等待启动｜artifact: {self.artifact_dir}",
            fg="#d1d5db",
            bg="#111827",
            anchor="w",
            padx=8,
        )
        self.run_status.pack(side="left", fill="x", expand=True)

    def _poll(self) -> None:
        changed = False
        for event in self.reader.read_new():
            entry = self.model.apply(event)
            self._append_entry(entry)
            changed = True
        if changed:
            self._refresh()
        self._poll_agent_process()
        self.root.after(self.poll_ms, self._poll)

    def _start_agent(self) -> None:
        if self.agent_process is not None and self.agent_process.poll() is None:
            self._set_run_status("Agent 已在运行，不能重复启动", error=True)
            return
        values = {name: variable.get() for name, variable in self.run_vars.items()}
        try:
            request = NativeRunRequest.from_strings(values)
        except ValueError as exc:
            self._set_run_status(f"参数错误：{exc}", error=True)
            return
        self._save_form_values(values)
        frontend_dir = self.artifact_dir / "frontend"
        frontend_dir.mkdir(parents=True, exist_ok=True)
        safe_run_id = re.sub(r"[^a-zA-Z0-9_.-]", "_", request.run_id)
        self.agent_log_path = frontend_dir / f"{safe_run_id}.log"
        self.agent_log = self.agent_log_path.open("a", encoding="utf-8")
        command = [sys.executable, "-m", "smartlab_xrd.cli", *request.cli_args(self.artifact_dir)]
        creationflags = 0x08000000 if os.name == "nt" else 0
        try:
            self.agent_process = subprocess.Popen(
                command,
                cwd=str(Path.cwd()),
                stdout=self.agent_log,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        except Exception as exc:
            self.agent_log.close()
            self.agent_log = None
            self._set_run_status(f"启动失败：{exc}", error=True)
            return
        self.start_button.configure(state="disabled")
        self._set_run_status(f"Agent 运行中 · PID={self.agent_process.pid}")

    def _poll_agent_process(self) -> None:
        if self.agent_process is None:
            return
        exit_code = self.agent_process.poll()
        if exit_code is None:
            return
        if self.agent_log is not None:
            self.agent_log.close()
            self.agent_log = None
        log_hint = f" · log={self.agent_log_path}" if self.agent_log_path else ""
        if exit_code == 0:
            self._set_run_status(f"Agent 已结束 · exit=0{log_hint}")
        else:
            self._set_run_status(f"Agent 异常结束 · exit={exit_code}{log_hint}", error=True)
        self.agent_process = None
        self.start_button.configure(state="normal")

    def _set_run_status(self, text: str, *, error: bool = False) -> None:
        self.run_status.configure(text=text, fg="#fca5a5" if error else "#86efac")

    def _load_form_values(self) -> dict[str, Any]:
        path = self.artifact_dir / "frontend" / "last_run.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return value if isinstance(value, dict) else {}

    def _save_form_values(self, values: dict[str, str]) -> None:
        path = self.artifact_dir / "frontend" / "last_run.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")

    def _close(self) -> None:
        if self.agent_process is not None and self.agent_process.poll() is None:
            self._set_run_status("Agent 正在控制仪器；为避免不确定状态，运行结束前不能关闭前端", error=True)
            self.root.bell()
            return
        if self.agent_log is not None:
            self.agent_log.close()
            self.agent_log = None
        self.root.destroy()

    def _append_entry(self, entry: TimelineEntry) -> None:
        children = self.tree.get_children()
        if len(children) >= self.model.max_entries:
            self.tree.delete(children[0])
        time_text = entry.timestamp[11:19] if len(entry.timestamp) >= 19 else entry.timestamp
        item = self.tree.insert("", "end", values=(time_text, entry.kind, entry.summary), tags=(entry.severity,))
        self.tree.see(item)
        self.rendered_entries += 1

    def _refresh(self) -> None:
        self.labels["state"].configure(text=self.model.state)
        self.labels["cycle"].configure(text=str(self.model.cycle))
        self.labels["agent"].configure(text=self.model.agent)
        self.labels["qwen"].configure(text=self.model.qwen_status)
        self.labels["action"].configure(text=self.model.last_action)
        self._show_detail(self.model.detail)
        if self.model.current_image is not None and self.model.current_image != self.displayed_image:
            self._show_image(self.model.current_image, self.model.image_count)

    def _select_entry(self, _event=None) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        index = self.tree.index(selected[0])
        if 0 <= index < len(self.model.timeline):
            entry = self.model.timeline[index]
            self._show_detail(entry.detail)
            if entry.image is not None:
                self._show_image(entry.image, 1)

    def _show_detail(self, value: dict[str, Any]) -> None:
        text = json.dumps(value, ensure_ascii=False, indent=2, default=str)
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")

    def _show_image(self, recorded: Path, image_count: int) -> None:
        path = resolve_image_path(recorded, self.artifact_dir)
        self.displayed_image = recorded
        if not path.is_file():
            self.image_label.configure(image="", text=f"截图尚未找到\n{path}")
            self.image_meta.configure(text=str(path))
            return
        try:
            from PIL import Image, ImageTk

            with Image.open(path) as source:
                image = source.copy()
            width = max(self.image_label.winfo_width(), 640)
            height = max(self.image_label.winfo_height(), 360)
            image.thumbnail((width - 16, height - 16), Image.Resampling.LANCZOS)
            self.photo = ImageTk.PhotoImage(image)
            self.image_label.configure(image=self.photo, text="")
            suffix = f"（共 {image_count} 帧，显示最新帧）" if image_count > 1 else ""
            self.image_meta.configure(text=f"{path}{suffix}")
        except Exception as exc:
            self.image_label.configure(image="", text=f"无法显示截图\n{exc}")
            self.image_meta.configure(text=str(path))


def _event_image(payload: dict[str, Any]) -> Path | None:
    images = _image_strings(payload)
    if images:
        return Path(images[-1])
    for key in ("after", "observation", "before"):
        observation = payload.get(key)
        if isinstance(observation, dict) and isinstance(observation.get("image"), str):
            return Path(observation["image"])
    return None


def _image_strings(payload: dict[str, Any]) -> list[str]:
    values = []
    primary = payload.get("image")
    if isinstance(primary, str) and primary:
        values.append(primary)
    secondary = payload.get("images")
    if isinstance(secondary, list):
        values.extend(str(item) for item in secondary if isinstance(item, (str, Path)) and str(item))
    return values


def _qwen_summary(agent: str, response: dict[str, Any]) -> str:
    for key in ("action", "screen", "satisfied", "approved", "decision", "status"):
        if key in response:
            target = f" → {response['target']}" if response.get("target") else ""
            confidence = f" · confidence={response['confidence']}" if "confidence" in response else ""
            return f"{agent} · {key}={response[key]}{target}{confidence}"
    return f"{agent} · Qwen completed"


def _result_summary(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("status", "verified", "job_id", "decision", "coarse_id"):
            if key in value:
                return str(value[key])
    return str(value)


def choose_dashboard_placement(monitors: list[MonitorBounds]) -> DashboardPlacement:
    if not monitors:
        raise ValueError("at least one monitor is required for automatic dashboard placement")
    secondary = [monitor for monitor in monitors if not monitor.primary]
    target = max(secondary or monitors, key=lambda monitor: monitor.width * monitor.height)
    desired_width = 1380 if secondary else 1100
    desired_height = 860 if secondary else 760
    width = min(desired_width, max(1, target.width - 40))
    height = min(desired_height, max(1, target.height - 40))
    x = target.x + max(0, (target.width - width) // 2)
    y = target.y + max(0, (target.height - height) // 2)
    return DashboardPlacement(x, y, width, height, bool(secondary), target.name)


def dashboard_min_size(placement: DashboardPlacement) -> tuple[int, int]:
    return min(1100, placement.width), min(700, placement.height)


def enumerate_monitors() -> list[MonitorBounds]:
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        class RECT(ctypes.Structure):
            _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", RECT),
                ("rcWork", RECT),
                ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32),
            ]

        monitors: list[MonitorBounds] = []
        callback_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HMONITOR,
            wintypes.HDC,
            ctypes.POINTER(RECT),
            wintypes.LPARAM,
        )

        def callback(handle, _hdc, _rect, _data):
            info = MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(info)
            if ctypes.windll.user32.GetMonitorInfoW(handle, ctypes.byref(info)):
                work = info.rcWork
                monitors.append(MonitorBounds(
                    int(work.left),
                    int(work.top),
                    int(work.right - work.left),
                    int(work.bottom - work.top),
                    bool(info.dwFlags & 1),
                    str(info.szDevice),
                ))
            return True

        callback_ref = callback_type(callback)
        ctypes.windll.user32.EnumDisplayMonitors(None, None, callback_ref, 0)
        return monitors
    except Exception:
        return []


def _set_absolute_window_rect(root, placement: DashboardPlacement) -> None:
    if os.name == "nt":
        try:
            import ctypes

            flags = 0x0004  # SWP_NOZORDER
            client_handle = root.winfo_id()
            window_handle = ctypes.windll.user32.GetParent(client_handle) or client_handle
            ctypes.windll.user32.SetWindowPos(
                window_handle,
                0,
                placement.x,
                placement.y,
                placement.width,
                placement.height,
                flags,
            )
            return
        except Exception:
            pass
    x = f"+{placement.x}" if placement.x >= 0 else str(placement.x)
    y = f"+{placement.y}" if placement.y >= 0 else str(placement.y)
    root.geometry(f"{placement.width}x{placement.height}{x}{y}")
