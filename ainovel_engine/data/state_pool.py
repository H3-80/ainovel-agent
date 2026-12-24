"""
全局状态池 - 解决多插件状态不同步问题（说明书 2.1.3 状态同步）
所有插件实时读写同一份创作状态，避免数据漂移
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional

from .database import get_database


class Step(str, Enum):
    """创作流程步骤"""
    IDLE = "idle"
    OUTLINING = "outlining"
    OUTLINE_REVIEW = "outline_review"
    CHAPTER_OUTLINING = "chapter_outlining"
    CHAPTER_WRITING = "chapter_writing"
    REVIEWING = "reviewing"
    REVISING = "revising"
    HITL_PAUSED = "hitl_paused"
    DONE = "done"
    ERROR = "error"


@dataclass
class CreationState:
    """单项目的创作状态快照"""
    project_id: int
    step: Step = Step.IDLE
    current_volume: int = 1
    current_chapter: int = 0
    last_checkpoint_id: Optional[int] = None
    pending_review: Optional[dict] = None
    error_message: Optional[str] = None
    updated_at: float = field(default_factory=time.time)


class GlobalStatePool:
    """
    全局唯一创作状态池 - 所有插件实时读写同步
    线程安全，配合 SQLite 持久化
    """

    def __init__(self):
        self._states: Dict[int, CreationState] = {}
        self._lock = threading.RLock()
        self._listeners: list = []

    def get_state(self, project_id: int) -> CreationState:
        with self._lock:
            if project_id not in self._states:
                self._states[project_id] = CreationState(project_id=project_id)
            return self._states[project_id]

    def set_step(self, project_id: int, step: Step,
                extra: Optional[dict] = None) -> None:
        with self._lock:
            state = self.get_state(project_id)
            state.step = step
            state.updated_at = time.time()
            if extra:
                if "current_volume" in extra:
                    state.current_volume = extra["current_volume"]
                if "current_chapter" in extra:
                    state.current_chapter = extra["current_chapter"]
                if "pending_review" in extra:
                    state.pending_review = extra["pending_review"]
                if "error_message" in extra:
                    state.error_message = extra["error_message"]
                if "last_checkpoint_id" in extra:
                    state.last_checkpoint_id = extra["last_checkpoint_id"]
            self._notify(project_id, state)
            db = get_database()
            db.save_checkpoint(project_id, step.value, state.current_chapter, {
                "step": step.value,
                "current_volume": state.current_volume,
                "current_chapter": state.current_chapter,
                "pending_review": state.pending_review,
                "error_message": state.error_message,
            })

    def request_hitl_review(self, project_id: int,
                            review_data: dict) -> None:
        with self._lock:
            state = self.get_state(project_id)
            state.pending_review = review_data
            state.step = Step.HITL_PAUSED
            state.updated_at = time.time()
            self._notify(project_id, state)

        db = get_database()
        db.log_event(project_id, "hitl_paused", {
            "review_type": review_data.get("review_type"),
            "subject": review_data.get("subject"),
        })

    def approve_hitl(self, project_id: int,
                    modifications: Optional[dict] = None) -> dict:
        with self._lock:
            state = self.get_state(project_id)
            review = state.pending_review or {}
            state.pending_review = None
            state.step = Step.REVISING
            self._notify(project_id, state)
        db = get_database()
        db.log_event(project_id, "hitl_approved", {
            "review_type": review.get("review_type"),
            "modifications": modifications or {},
        })
        review["modifications"] = modifications or {}
        return review

    def reject_hitl(self, project_id: int,
                   reason: str = "") -> dict:
        with self._lock:
            state = self.get_state(project_id)
            review = state.pending_review or {}
            state.pending_review = None
            state.step = Step.REVISING
            self._notify(project_id, state)
        db = get_database()
        db.log_event(project_id, "hitl_rejected", {
            "review_type": review.get("review_type"),
            "reason": reason,
        })
        review["rejected"] = True
        review["reason"] = reason
        return review

    def register_listener(self, callback) -> None:
        self._listeners.append(callback)

    def _notify(self, project_id: int, state: CreationState) -> None:
        for cb in self._listeners:
            try:
                cb(project_id, state)
            except Exception:
                pass


_state_pool: Optional[GlobalStatePool] = None


def get_state_pool() -> GlobalStatePool:
    global _state_pool
    if _state_pool is None:
        _state_pool = GlobalStatePool()
    return _state_pool
