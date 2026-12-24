"""
ainovel-agent 顶层包
定制化 AI 小说创作 Agent - 模块化乐高式整合架构
"""

__version__ = "1.0.0"
__author__ = "ainovel-agent team"

from .core.engine import Engine
from .core.scheduler import WorkflowScheduler, WorkflowMode
from .core.quality import SevenDimReviewer
from .core.checkpoint import CheckpointManager
from .data.database import Database
from .data.state_pool import GlobalStatePool
from .llm.router import LLMRouter

__all__ = [
    "Engine",
    "WorkflowScheduler",
    "WorkflowMode",
    "SevenDimReviewer",
    "CheckpointManager",
    "Database",
    "GlobalStatePool",
    "LLMRouter",
]
