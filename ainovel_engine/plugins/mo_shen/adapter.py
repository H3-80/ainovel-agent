"""
Mo-Shen 墨神胶水适配器
- 真实仓库位于 third_party/Mo-Shen（MIT）
- 调用其多智能体流水线作为可选后端
"""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class MoShenAdapter:
    """Mo-Shen 墨神仓库胶水适配器"""

    REPO_PATH = Path(__file__).resolve().parents[3] / "third_party" / "Mo-Shen"

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._available = self._check_repo()

    def _check_repo(self) -> bool:
        if not self.REPO_PATH.exists():
            return False
        # 检查 Python 模块可导入
        try:
            sys.path.insert(0, str(self.REPO_PATH))
            import storyagents  # type: ignore
            sys.path.remove(str(self.REPO_PATH))
            return True
        except Exception as e:
            logger.info(f"third_party/Mo-Shen 模块未就绪: {e}")
            return False

    @property
    def available(self) -> bool:
        return self.enabled and self._available

    def run_pipeline(self, prompt: str, mode: str = "auto") -> Optional[Dict[str, Any]]:
        """调用真实 Mo-Shen 流水线"""
        if not self.available:
            return None
        try:
            sys.path.insert(0, str(self.REPO_PATH))
            from storyagents.pipeline import run as mo_run  # type: ignore
            result = mo_run(prompt, mode=mode)
            return result
        except Exception as e:
            logger.warning(f"调用 Mo-Shen 失败: {e}")
            return None
        finally:
            try:
                sys.path.remove(str(self.REPO_PATH))
            except ValueError:
                pass
