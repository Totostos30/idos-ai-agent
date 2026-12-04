"""Append-only JSONL log for Office test runs.

The log is local (``logs/office-test.ndjson``) and contains the Office request,
the agent's tool steps/results, the final answer and the operations applied by
the task pane. It is meant for reviewing a prompt run, not for normal UI use.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
from pathlib import Path
from typing import Any

from . import config

log = logging.getLogger("idos.office_test")
PATH = config.LOGS / "office-test.ndjson"


class OfficeTestLog:
    def __init__(self) -> None:
        self.path: Path = PATH
        self._lock = threading.Lock()
        self.active = False

    def write(self, kind: str, data: Any) -> None:
        if not self.active:
            return
        record = {"time": dt.datetime.now().isoformat(timespec="seconds"), "kind": kind, "data": data}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        except OSError:
            log.debug("office test log write failed", exc_info=True)

    def start(self, prompt: str, context: dict, host: str) -> None:
        self.active = True
        self.write("run_start", {"host": host, "prompt": prompt, "context": context})

    def finish(self, answer: str, operations: list[dict], ok: bool = True) -> None:
        self.write("run_end", {"answer": answer, "operations": operations, "ok": ok})
        self.active = False
