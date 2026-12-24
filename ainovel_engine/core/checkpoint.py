"""
断点续创管理器 - 说明书 3.1 第 4 条
每一步创作节点自动保存状态，崩溃/暂停后可精准恢复
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

from ..data import Database, get_database

logger = logging.getLogger(__name__)


@dataclass
class Checkpoint:
    """单次断点"""
    id: int
    project_id: int
    step: str
    chapter_no: Optional[int]
    payload: Dict[str, Any]


class CheckpointManager:
    """断点续创管理"""

    def __init__(self, db: Optional[Database] = None):
        self.db = db or get_database()

    def save(self, project_id: int, step: str,
            chapter_no: Optional[int], payload: Dict[str, Any]) -> int:
        """保存一个断点"""
        ckpt_id = self.db.save_checkpoint(project_id, step, chapter_no, payload)
        logger.info(
            f"断点已保存 project={project_id} step={step} "
            f"chapter={chapter_no} ckpt_id={ckpt_id}"
        )
        return ckpt_id

    def load_latest(self, project_id: int) -> Optional[Checkpoint]:
        """加载最近一次断点"""
        row = self.db.load_latest_checkpoint(project_id)
        if not row:
            return None
        return Checkpoint(
            id=row["id"],
            project_id=row["project_id"],
            step=row["step"],
            chapter_no=row.get("chapter_no"),
            payload=row.get("payload", {}),
        )

    def list_checkpoints(self, project_id: int, limit: int = 20):
        """列出断点历史"""
        # 数据库没有直接 API，但可以通过 events 拼凑
        # 这里简化返回最新一个
        ckpt = self.load_latest(project_id)
        return [ckpt] if ckpt else []

    def resume(self, project_id: int) -> Dict[str, Any]:
        """恢复到最近断点 - 返回恢复信息"""
        ckpt = self.load_latest(project_id)
        if not ckpt:
            return {
                "ok": False,
                "reason": "无历史断点",
                "project_id": project_id,
            }
        return {
            "ok": True,
            "project_id": project_id,
            "step": ckpt.step,
            "chapter_no": ckpt.chapter_no,
            "payload": ckpt.payload,
            "message": f"已恢复至 step={ckpt.step} chapter={ckpt.chapter_no}",
        }
