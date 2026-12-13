"""Concurrent remux task queue with 1-4 workers, pause, cancel, and retry."""

from __future__ import annotations

from pathlib import Path
import re
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable
from uuid import uuid4

from mkv_hub.contracts import DuplicatePolicy, EpisodePlan, MuxBackend, MuxJob

_MPLS_NAME_RE = re.compile(r"^\d{5}(?:\.(?:mpls|mkv))?$", re.I)


def _clamp_concurrency(value: int) -> int:
    return max(1, min(4, int(value)))


def _clone_job(job: MuxJob) -> MuxJob:
    return replace(job)


def _resolve_job_title(plan: EpisodePlan, title: str | None = None) -> str:
    if title is not None:
        cleaned = title.strip()
        if cleaned and not _MPLS_NAME_RE.match(cleaned):
            return cleaned

    out_name = (plan.output_filename or "").strip()
    if plan.video.source_type in ("bdmv", "iso"):
        base = out_name[:-4] if out_name.lower().endswith(".mkv") else out_name
        if base and not _MPLS_NAME_RE.match(base):
            return base
        return (
            plan.video.project_name
            or plan.video.clean_title
            or (Path(plan.video.disc_root).name if plan.video.disc_root else "")
            or base
            or out_name
        )

    if _MPLS_NAME_RE.match(out_name) or out_name.lower().endswith(".mpls"):
        return plan.video.project_name or plan.video.clean_title or out_name
    return out_name


@dataclass(slots=True)
class _QueueEntry:
    job: MuxJob
    duplicate_policy: DuplicatePolicy | None = None
    paused: bool = False
    pause_requested: bool = False
    cancel_requested: bool = False


class MuxQueueManager:
    """Thread-safe batch remux queue supporting 1-4 concurrent workers."""

    def __init__(
        self,
        backend: MuxBackend,
        *,
        concurrency: int = 1,
        duplicate_policy: DuplicatePolicy = "rename",
        on_job_update: Callable[[MuxJob], None] | None = None,
    ) -> None:
        self._backend = backend
        self._concurrency = _clamp_concurrency(concurrency)
        self._duplicate_policy: DuplicatePolicy = duplicate_policy
        self._on_job_update = on_job_update

        self._cond = threading.Condition()
        self._entries: dict[str, _QueueEntry] = {}
        self._order: list[str] = []
        self._active = False
        self._paused_all = False
        self._running_count = 0

    @property
    def concurrency(self) -> int:
        with self._cond:
            return self._concurrency

    def set_concurrency(self, concurrency: int) -> int:
        with self._cond:
            self._concurrency = _clamp_concurrency(concurrency)
            self._dispatch_locked()
            self._cond.notify_all()
            return self._concurrency

    @property
    def duplicate_policy(self) -> DuplicatePolicy:
        with self._cond:
            return self._duplicate_policy

    def set_duplicate_policy(self, policy: DuplicatePolicy) -> None:
        with self._cond:
            self._duplicate_policy = policy

    def enqueue(
        self,
        plan: EpisodePlan,
        *,
        group_key: str | None = None,
        title: str | None = None,
        job_id: str | None = None,
        duplicate_policy: DuplicatePolicy | None = None,
    ) -> MuxJob:
        jid = job_id or uuid4().hex[:12]
        job = MuxJob(
            job_id=jid,
            group_key=group_key if group_key is not None else plan.video.group_key,
            video_id=plan.video.id,
            title=_resolve_job_title(plan, title),
            plan=plan,
            status="waiting",
            progress=0,
            output_path=plan.output_path,
            error_message="",
        )
        entry = _QueueEntry(job=job, duplicate_policy=duplicate_policy)
        with self._cond:
            if jid in self._entries:
                raise ValueError(f"Duplicate job_id: {jid}")
            self._entries[jid] = entry
            self._order.append(jid)
            snapshot = _clone_job(job)
            self._dispatch_locked()
            self._cond.notify_all()
        self._emit(snapshot)
        return snapshot

    def enqueue_many(
        self,
        plans: list[EpisodePlan],
        *,
        duplicate_policy: DuplicatePolicy | None = None,
    ) -> list[MuxJob]:
        snapshots: list[MuxJob] = []
        with self._cond:
            for plan in plans:
                jid = uuid4().hex[:12]
                job = MuxJob(
                    job_id=jid,
                    group_key=plan.video.group_key,
                    video_id=plan.video.id,
                    title=_resolve_job_title(plan),
                    plan=plan,
                    status="waiting",
                    progress=0,
                    output_path=plan.output_path,
                    error_message="",
                )
                self._entries[jid] = _QueueEntry(
                    job=job, duplicate_policy=duplicate_policy
                )
                self._order.append(jid)
                snapshots.append(_clone_job(job))
            self._dispatch_locked()
            self._cond.notify_all()
        for snap in snapshots:
            self._emit(snap)
        return snapshots

    def start(self) -> None:
        with self._cond:
            self._active = True
            self._paused_all = False
            self._dispatch_locked()
            self._cond.notify_all()

    def stop(
        self,
        *,
        cancel_running: bool = False,
        wait: bool = True,
        timeout: float | None = None,
    ) -> None:
        with self._cond:
            self._active = False
            if cancel_running:
                for jid in self._order:
                    entry = self._entries[jid]
                    if entry.job.status == "running":
                        entry.cancel_requested = True
            self._cond.notify_all()
        if wait:
            self.wait_all(timeout=timeout, include_waiting=False)

    def pause_all(self) -> None:
        with self._cond:
            self._paused_all = True
            self._cond.notify_all()

    def resume_all(self) -> None:
        with self._cond:
            self._paused_all = False
            for entry in self._entries.values():
                if entry.paused and entry.job.status == "waiting":
                    entry.paused = False
                    entry.pause_requested = False
            self._dispatch_locked()
            self._cond.notify_all()

    def pause_job(self, job_id: str) -> bool:
        with self._cond:
            entry = self._entries.get(job_id)
            if entry is None:
                return False
            if entry.job.status == "waiting":
                entry.paused = True
                return True
            if entry.job.status == "running":
                entry.paused = True
                entry.pause_requested = True
                return True
            return False

    def resume_job(self, job_id: str) -> bool:
        with self._cond:
            entry = self._entries.get(job_id)
            if entry is None or not entry.paused:
                return False
            entry.paused = False
            entry.pause_requested = False
            self._dispatch_locked()
            self._cond.notify_all()
            return True

    def is_job_paused(self, job_id: str) -> bool:
        with self._cond:
            entry = self._entries.get(job_id)
            return bool(entry and entry.paused)

    def cancel_job(self, job_id: str) -> bool:
        snapshot: MuxJob | None = None
        with self._cond:
            entry = self._entries.get(job_id)
            if entry is None:
                return False
            if entry.job.status == "waiting":
                entry.cancel_requested = True
                entry.paused = False
                entry.pause_requested = False
                entry.job.status = "cancelled"
                entry.job.error_message = "已取消"
                snapshot = _clone_job(entry.job)
                self._cond.notify_all()
            elif entry.job.status == "running":
                entry.cancel_requested = True
                entry.paused = False
                entry.pause_requested = False
                self._cond.notify_all()
            else:
                return False
        if snapshot is not None:
            self._emit(snapshot)
        return True

    def retry_job(self, job_id: str) -> bool:
        snapshot: MuxJob | None = None
        with self._cond:
            entry = self._entries.get(job_id)
            if entry is None or entry.job.status not in ("failed", "cancelled"):
                return False
            entry.cancel_requested = False
            entry.pause_requested = False
            entry.paused = False
            entry.job.status = "waiting"
            entry.job.progress = 0
            entry.job.error_message = ""
            snapshot = _clone_job(entry.job)
            self._dispatch_locked()
            self._cond.notify_all()
        self._emit(snapshot)
        return True

    def retry_failed(self) -> int:
        snapshots: list[MuxJob] = []
        with self._cond:
            for jid in self._order:
                entry = self._entries[jid]
                if entry.job.status in ("failed", "cancelled"):
                    entry.cancel_requested = False
                    entry.pause_requested = False
                    entry.paused = False
                    entry.job.status = "waiting"
                    entry.job.progress = 0
                    entry.job.error_message = ""
                    snapshots.append(_clone_job(entry.job))
            if snapshots:
                self._dispatch_locked()
                self._cond.notify_all()
        for snap in snapshots:
            self._emit(snap)
        return len(snapshots)

    def remove_job(self, job_id: str) -> bool:
        with self._cond:
            entry = self._entries.get(job_id)
            if entry is None or entry.job.status == "running":
                return False
            del self._entries[job_id]
            self._order = [j for j in self._order if j != job_id]
            self._cond.notify_all()
            return True

    def clear_completed(self) -> int:
        with self._cond:
            to_remove = [
                jid
                for jid in self._order
                if self._entries[jid].job.status in ("done", "cancelled")
            ]
            for jid in to_remove:
                del self._entries[jid]
            remove_set = set(to_remove)
            self._order = [j for j in self._order if j not in remove_set]
            self._cond.notify_all()
            return len(to_remove)

    def clear_all(self) -> int:
        with self._cond:
            to_remove = [
                jid
                for jid in self._order
                if self._entries[jid].job.status != "running"
            ]
            for jid in to_remove:
                del self._entries[jid]
            remove_set = set(to_remove)
            self._order = [j for j in self._order if j not in remove_set]
            self._cond.notify_all()
            return len(to_remove)

    def get_job(self, job_id: str) -> MuxJob | None:
        with self._cond:
            entry = self._entries.get(job_id)
            return _clone_job(entry.job) if entry else None

    def list_jobs(self) -> list[MuxJob]:
        with self._cond:
            return [_clone_job(self._entries[jid].job) for jid in self._order]

    def wait_all(
        self,
        timeout: float | None = None,
        *,
        include_waiting: bool = True,
    ) -> bool:
        deadline = None if timeout is None else (time.monotonic_ns() / 1e9 + timeout)
        with self._cond:
            while True:
                has_running = self._running_count > 0
                has_ready_waiting = False
                if include_waiting and self._active and not self._paused_all:
                    has_ready_waiting = any(
                        entry.job.status == "waiting"
                        and not entry.paused
                        and not entry.cancel_requested
                        for entry in self._entries.values()
                    )
                if not has_running and not has_ready_waiting:
                    return True
                if deadline is not None:
                    remaining = deadline - (time.monotonic_ns() / 1e9)
                    if remaining <= 0:
                        return False
                    self._cond.wait(timeout=remaining)
                else:
                    self._cond.wait(timeout=0.1)

    def _emit(self, job: MuxJob) -> None:
        if self._on_job_update is not None:
            self._on_job_update(job)

    def _dispatch_locked(self) -> None:
        if not self._active or self._paused_all:
            return
        while self._running_count < self._concurrency:
            next_entry: _QueueEntry | None = None
            for jid in self._order:
                entry = self._entries[jid]
                if (
                    entry.job.status == "waiting"
                    and not entry.paused
                    and not entry.cancel_requested
                ):
                    next_entry = entry
                    break
            if next_entry is None:
                break
            next_entry.job.status = "running"
            next_entry.job.progress = 0
            next_entry.job.error_message = ""
            self._running_count += 1
            worker = threading.Thread(
                target=self._run_entry,
                args=(next_entry,),
                daemon=True,
                name=f"mux-worker-{next_entry.job.job_id}",
            )
            worker.start()

    def _run_entry(self, entry: _QueueEntry) -> None:
        self._emit(_clone_job(entry.job))

        def _on_progress(pct: int) -> None:
            with self._cond:
                if entry.job.status != "running":
                    return
                clamped = max(0, min(100, int(pct)))
                if clamped == entry.job.progress:
                    return
                entry.job.progress = clamped
                snap = _clone_job(entry.job)
            self._emit(snap)

        def _cancel_check() -> bool:
            with self._cond:
                return entry.cancel_requested or entry.pause_requested

        with self._cond:
            policy = entry.duplicate_policy or self._duplicate_policy

        result = None
        exc_msg = ""
        try:
            result = self._backend.mux(
                entry.job.plan,
                duplicate_policy=policy,
                on_progress=_on_progress,
                cancel_check=_cancel_check,
            )
        except Exception as exc:  # noqa: BLE001
            exc_msg = str(exc) or "混流失败"

        final_snapshot: MuxJob
        with self._cond:
            if entry.cancel_requested:
                entry.job.status = "cancelled"
                entry.job.error_message = (
                    result.error_message if result and result.error_message else "已取消"
                )
            elif entry.pause_requested:
                entry.pause_requested = False
                entry.job.status = "waiting"
                entry.job.progress = 0
                entry.job.error_message = ""
            elif result is not None and result.success:
                entry.job.status = "done"
                entry.job.progress = 100
                entry.job.output_path = result.output_path
                entry.job.error_message = ""
            else:
                entry.job.status = "failed"
                entry.job.error_message = (
                    (result.error_message if result else "") or exc_msg or "混流失败"
                )

            final_snapshot = _clone_job(entry.job)
            self._running_count = max(0, self._running_count - 1)
            self._dispatch_locked()
            self._cond.notify_all()

        self._emit(final_snapshot)
