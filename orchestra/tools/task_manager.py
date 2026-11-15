"""
OrchestraAI — Background Autonomous Task Manager
=================================================
Manages parallel, non-blocking, multi-step agentic execution:
- Spawns unsupervised long-running workflows in background worker threads.
- Enables concurrent execution (ask new queries or run parallel tasks while previous tasks progress).
- Streams live progress telemetry over EventBus and SSE.
- Alerts user proactively upon task completion and logs results to memory.
"""

import time
import uuid
import logging
import threading
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List, Optional, Callable

from .agentic_executor import AgenticExecutor
from ..router import ModelRouter
from ..events import event_bus

logger = logging.getLogger("orchestra.task_manager")


@dataclass
class BackgroundTask:
    """Represents an autonomous background task."""
    task_id: str
    goal: str
    status: str = "running"  # "running" | "completed" | "failed" | "cancelled"
    started_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    current_step: int = 0
    max_steps: int = 0
    current_thought: str = ""
    current_action: str = ""
    current_target: str = ""
    result: Optional[str] = None
    error: Optional[str] = None
    options: List[Dict[str, str]] = field(default_factory=list)
    executor: Optional[AgenticExecutor] = None

    def duration_seconds(self) -> float:
        end = self.finished_at or time.time()
        return max(0.0, end - self.started_at)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_s": round(self.duration_seconds(), 1),
            "current_step": self.current_step,
            "max_steps": self.max_steps,
            "current_thought": self.current_thought,
            "current_action": self.current_action,
            "current_target": self.current_target,
            "result": self.result,
            "error": self.error,
            "options": self.options,
        }


class BackgroundTaskManager:
    """Thread-safe orchestrator for concurrent autonomous background tasks."""

    _instance: Optional["BackgroundTaskManager"] = None
    _singleton_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> "BackgroundTaskManager":
        with cls._singleton_lock:
            if cls._instance is None:
                cls._instance = BackgroundTaskManager()
            return cls._instance

    def __init__(self, max_parallel_workers: int = 4):
        self.max_workers = max_parallel_workers
        self._pool = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix="DARKI-Worker")
        self._tasks: Dict[str, BackgroundTask] = {}
        self._lock = threading.RLock()

    def start_task(
        self,
        goal: str,
        router: ModelRouter,
        system_context: str = "",
        dynamic_steps: int = 25,
        on_complete_alert: bool = True,
    ) -> BackgroundTask:
        """Launch an autonomous agentic chain in the background and return immediately."""
        task_id = f"task_{uuid.uuid4().hex[:6]}"
        task = BackgroundTask(
            task_id=task_id,
            goal=goal,
            status="running",
            started_at=time.time(),
        )

        def _step_progress(step_data: Dict[str, Any]):
            with self._lock:
                task.current_step = step_data.get("step", task.current_step)
                task.max_steps = step_data.get("max_steps", task.max_steps)
                task.current_thought = step_data.get("thought", "")
                task.current_action = step_data.get("action", "")
                task.current_target = step_data.get("target", "")

            try:
                event_bus.emit(
                    "task_progress",
                    {
                        "task_id": task_id,
                        "goal": goal,
                        "step": task.current_step,
                        "max_steps": task.max_steps,
                        "thought": task.current_thought,
                        "action": task.current_action,
                        "target": task.current_target,
                    },
                )
            except Exception as e:
                logger.debug(f"[TaskManager] Progress emit failed: {e}")

        executor = AgenticExecutor(
            router=router,
            base_steps=dynamic_steps,
            absolute_max_steps=50,
            on_progress=_step_progress,
        )
        task.executor = executor

        with self._lock:
            self._tasks[task_id] = task

        logger.info(f"[TaskManager] Submitting background task #{task_id}: '{goal}'")
        self._pool.submit(self._worker_loop, task, executor, system_context, on_complete_alert)
        return task

    def _worker_loop(
        self,
        task: BackgroundTask,
        executor: AgenticExecutor,
        system_context: str,
        on_complete_alert: bool,
    ):
        """Worker thread executing the autonomous chain."""
        try:
            res_text, options = executor.execute_chain(user_goal=task.goal, system_context=system_context)
            with self._lock:
                task.finished_at = time.time()
                task.result = res_text
                task.options = options or []
                if executor.is_cancelled():
                    task.status = "cancelled"
                else:
                    task.status = "completed"

            # 1. Persist result into SQLite memory database
            try:
                from ..memory.database import MemoryDatabase
                db = MemoryDatabase()
                db.save_chat(
                    role="assistant",
                    content=res_text,
                    model_used="Agentic Background Worker",
                    provider="orchestra",
                    task_type="agentic_chain",
                )
            except Exception as db_err:
                logger.debug(f"[TaskManager] Could not save task result to memory: {db_err}")

            # 2. Emit UI completion action
            try:
                event_bus.emit(
                    "ui_action",
                    {
                        "action": "task_completed",
                        "task_id": task.task_id,
                        "goal": task.goal,
                        "status": task.status,
                        "duration_s": task.duration_seconds(),
                    },
                )
            except Exception as e:
                logger.debug(f"[TaskManager] UI action emit error: {e}")

            # 3. Emit proactive user notification if requested
            if on_complete_alert and task.status == "completed":
                clean_preview = res_text.split("\n\n")[0].replace("**", "").replace("`", "")[:120]
                alert_payload = {
                    "title": f"Task Completed",
                    "body": f"{clean_preview}",
                    "spoken_text": f"Hey Suyash, your task '{task.goal[:40]}' is completed!",
                    "task_id": task.task_id,
                }
                try:
                    event_bus.emit("proactive_alert", alert_payload)
                except Exception as e:
                    logger.debug(f"[TaskManager] Proactive alert emit error: {e}")

            logger.info(f"[TaskManager] Background task #{task.task_id} completed with status: {task.status}")

        except Exception as exc:
            logger.error(f"[TaskManager] Background task #{task.task_id} failed: {exc}", exc_info=True)
            with self._lock:
                task.finished_at = time.time()
                task.status = "failed"
                task.error = str(exc)

    def cancel_task(self, task_id: str) -> bool:
        """Cancel an in-flight background task."""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            if task.executor:
                task.executor.cancel()
            task.status = "cancelled"
            task.finished_at = time.time()
            return True

    def get_task(self, task_id: str) -> Optional[BackgroundTask]:
        with self._lock:
            return self._tasks.get(task_id)

    def list_tasks(self, include_finished: bool = True) -> List[Dict[str, Any]]:
        with self._lock:
            tasks = list(self._tasks.values())
        if not include_finished:
            tasks = [t for t in tasks if t.status == "running"]
        tasks.sort(key=lambda t: t.started_at, reverse=True)
        return [t.to_dict() for t in tasks]

    def get_active_count(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks.values() if t.status == "running")
