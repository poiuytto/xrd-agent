from __future__ import annotations

import tkinter as tk


WINDOW_TITLE = "LABXRD Local Target"


def main() -> int:
    root = tk.Tk()
    root.title(WINDOW_TITLE)
    root.geometry("520x240+80+80")
    root.resizable(False, False)

    status = tk.StringVar(value="READY")
    tk.Label(root, text="LABXRD local software", font=("Segoe UI", 16)).pack(pady=(28, 8))
    tk.Label(root, textvariable=status, name="status", font=("Segoe UI", 14)).pack(pady=8)

    def run_action() -> None:
        status.set("COMPLETED")

    def reset_action() -> None:
        status.set("READY")

    tk.Button(root, text="Run", name="run", width=18, command=run_action).pack(pady=8)
    tk.Button(root, text="Reset", name="reset", width=18, command=reset_action).pack(pady=2)
    root.update_idletasks()
    root.lift()
    root.focus_force()
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
