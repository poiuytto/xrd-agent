from __future__ import annotations

import json
import os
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
    title: str = "SmartLab XRD Agent Monitor",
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
                f"只读监视器｜auto 已放置到 {self.placement.monitor}："
                f"({self.placement.x}, {self.placement.y})"
            )
            safety_bg = "#14532d"
        elif self.placement is not None:
            safety_text = "只读监视器｜仅检测到单显示器；运行 SmartLab 时请勿让此窗口覆盖目标窗口"
            safety_bg = "#991b1b"
        else:
            safety_text = "只读监视器｜请确认指定位置不覆盖 SmartLab"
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

    def _poll(self) -> None:
        changed = False
        for event in self.reader.read_new():
            entry = self.model.apply(event)
            self._append_entry(entry)
            changed = True
        if changed:
            self._refresh()
        self.root.after(self.poll_ms, self._poll)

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
