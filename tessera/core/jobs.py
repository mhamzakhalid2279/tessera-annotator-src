"""
Background jobs.

Auto-annotating a folder takes minutes, not milliseconds, so it cannot happen
inside a request. Work runs on a worker thread and the browser polls for
progress, which means you can close the dialog, carry on labelling, and come
back to a finished result.

Two rules keep this safe:

  * A job only ever writes through core.store, which already writes atomically
    and one file per item. A crash mid-run leaves finished items intact.
  * Cancellation is cooperative — the worker checks a flag between items rather
    than being killed, so an item is never left half-written.

Jobs live in memory. Restarting Tessera forgets them, which is the honest
behaviour: the annotations they produced are on disk, and a half-finished run
should be restarted rather than resumed from an unknown point.
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from collections import OrderedDict

MAX_HISTORY = 40


class Cancelled(Exception):
    """Raised inside a worker when the user asks it to stop."""


class Job:
    def __init__(self, kind: str, title: str, total: int, project: str = ""):
        self.id = uuid.uuid4().hex[:12]
        self.kind = kind
        self.title = title
        self.project = project
        self.state = "running"           # running | done | failed | cancelled
        self.total = max(0, int(total))
        self.done = 0
        self.message = "Starting…"
        self.started = time.time()
        self.finished = 0.0
        self.error = ""
        self.result: dict = {}
        self.touched: list[str] = []     # item ids whose annotations changed
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    # ── worker side ────────────────────────────────────────────────────────

    def check(self):
        if self._cancel.is_set():
            raise Cancelled()

    def step(self, message: str = "", touched: str | None = None, advance: int = 1):
        self.check()
        with self._lock:
            self.done += advance
            if message:
                self.message = message
            if touched and touched not in self.touched:
                self.touched.append(touched)

    def note(self, message: str):
        with self._lock:
            self.message = message

    # ── caller side ────────────────────────────────────────────────────────

    def cancel(self):
        self._cancel.set()
        with self._lock:
            if self.state == "running":
                self.message = "Stopping after the current image…"

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def snapshot(self) -> dict:
        with self._lock:
            elapsed = (self.finished or time.time()) - self.started
            rate = self.done / elapsed if elapsed > 0 and self.done else 0
            left = (self.total - self.done) / rate if rate > 0 else 0
            return {
                "id": self.id, "kind": self.kind, "title": self.title,
                "project": self.project, "state": self.state,
                "total": self.total, "done": self.done,
                "message": self.message, "error": self.error,
                "elapsed": round(elapsed, 1),
                "eta": round(left, 1) if self.state == "running" else 0,
                "result": dict(self.result), "touched": list(self.touched),
            }


_JOBS: "OrderedDict[str, Job]" = OrderedDict()
_LOCK = threading.Lock()


def start(kind: str, title: str, total: int, worker, project: str = "") -> Job:
    """`worker(job)` runs on its own thread and may raise Cancelled."""
    job = Job(kind, title, total, project)

    def run():
        try:
            job.result = worker(job) or {}
            job.state = "cancelled" if job.cancelled else "done"
            if job.state == "done":
                job.message = "Finished."
        except Cancelled:
            job.state = "cancelled"
            job.message = f"Stopped after {job.done} of {job.total}."
        except Exception as exc:                        # noqa: BLE001
            job.state = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            job.message = "Failed."
            traceback.print_exc()
        finally:
            job.finished = time.time()

    with _LOCK:
        _JOBS[job.id] = job
        while len(_JOBS) > MAX_HISTORY:
            oldest = next(iter(_JOBS))
            if _JOBS[oldest].state == "running":
                break
            _JOBS.pop(oldest)

    threading.Thread(target=run, name=f"job-{kind}-{job.id}", daemon=True).start()
    return job


def get(job_id: str) -> Job | None:
    with _LOCK:
        return _JOBS.get(job_id)


def listing(project: str | None = None) -> list[dict]:
    with _LOCK:
        jobs = list(_JOBS.values())
    if project:
        jobs = [j for j in jobs if not j.project or j.project == project]
    jobs.sort(key=lambda j: j.started, reverse=True)
    return [j.snapshot() for j in jobs[:12]]


def has_running(kind: str | None = None) -> bool:
    with _LOCK:
        return any(j.state == "running" and (kind is None or j.kind == kind)
                   for j in _JOBS.values())
