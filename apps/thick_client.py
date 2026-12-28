"""Thick-client calculator — the HOST side.

The calculator brain is 100% bruh (apps/calc.bru). This Python file is only
a window-dressing host: it builds an interpreter with a capability registry,
loads the bruh engine, and forwards button presses as bruh source.

The two-sided gate is real here:
  * calc.bru declares `capability remember` / `capability recall`
  * this host decides what registry the interpreter gets
  * hand the host an empty registry and the engine fails to load —
    the .bru file cannot grant itself memory.

Run:  set PYTHONPATH=C:\\Workspace\\bruh
      python apps\\thick_client.py
"""

import os
import sys
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from bruh import BruhError, Interpreter, ParseError, default_registry  # noqa: E402

ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "calc.bru")

# (label, bruh source to evaluate, grid columns)
BUTTONS = [
    ("C",  "reset()",            0, 0),
    ("±",  "negate()",           0, 1),
    ("%",  "percent()",          0, 2),
    ("⌫", "back()",            0, 3),
    ("7",  "press(7)",           1, 0),
    ("8",  "press(8)",           1, 1),
    ("9",  "press(9)",           1, 2),
    ("÷",  'set_op("/")',        1, 3),
    ("4",  "press(4)",           2, 0),
    ("5",  "press(5)",           2, 1),
    ("6",  "press(6)",           2, 2),
    ("×",  'set_op("*")',        2, 3),
    ("1",  "press(1)",           3, 0),
    ("2",  "press(2)",           3, 1),
    ("3",  "press(3)",           3, 2),
    ("−",  'set_op("-")',        3, 3),
    ("0",  "press(0)",           4, 0),
    (".",  "dot()",              4, 1),
    ("=",  "equals()",           4, 2),
    ("+",  'set_op("+")',        4, 3),
    ("M+", "m_plus()",           5, 0),
    ("MR", "m_recall()",         5, 1),
    ("demo goal: 1÷0", 'run_goal("safe_divide_by_zero")', 5, 2),
    ("demo goal: 2+2", 'run_goal("compute_2_plus_2")', 5, 3),
]


def load_engine(registry=None):
    """Build an interpreter and load the bruh engine. The gate is real:
    pass an empty registry and loading calc.bru fails — a .bru file cannot
    grant itself remember/recall."""
    interp = Interpreter(default_registry() if registry is None else registry)
    with open(ENGINE, "r", encoding="utf-8") as fh:
        interp.run_source(fh.read())
    return interp


class ThickCalculator:
    def __init__(self, registry=None):
        self.interp = load_engine(registry)

        self.root = tk.Tk()
        self.root.title("bruh thick client — engine: calc.bru")
        self.root.configure(bg="#101418")

        self.display_var = tk.StringVar(value="0")
        view = tk.Label(
            self.root, textvariable=self.display_var, anchor="e",
            font=("Consolas", 28, "bold"), bg="#101418", fg="#7CFC00",
            padx=12, pady=18,
        )
        view.grid(row=0, column=0, columnspan=4, sticky="we")

        for label, src, row, col in BUTTONS:
            tk.Button(
                self.root, text=label, font=("Consolas", 14),
                width=5, height=2, command=lambda s=src: self.press(s),
            ).grid(row=row + 1, column=col, padx=4, pady=4, sticky="we")

        self.status_var = tk.StringVar(value="")
        tk.Label(
            self.root, textvariable=self.status_var, anchor="w",
            font=("Consolas", 9), bg="#101418", fg="#8899aa",
        ).grid(row=7, column=0, columnspan=4, sticky="we", padx=8)
        self.refresh_status()

    def press(self, src):
        try:
            self.interp.run_source(src)
        except (BruhError, ParseError) as exc:
            self.display_var.set("BruhError: " + str(exc))
            return
        self.display_var.set(str(self.interp.globals.vars.get("display", "")))
        self.refresh_status()

    def refresh_status(self):
        events = len(self.interp.audit_log)
        caps = ", ".join(self.interp.granted_capabilities) or "none"
        self.status_var.set(
            f"capabilities: {caps}  |  audit events: {events}  |  "
            f"intents: {len(self.interp.intents)}  |  goals: {len(self.interp.goals)}"
        )

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    ThickCalculator().run()