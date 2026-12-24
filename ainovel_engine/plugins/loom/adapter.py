"""
loom-novel 胶水适配器 - 写作指纹复刻
- 真实仓库位于 third_party/loom-novel（MIT）
- 调用其指纹学习模块
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class LoomNovelAdapter:
    """loom-novel 仓库胶水适配器"""

    REPO_PATH = Path(__file__).resolve().parents[3] / "third_party" / "loom-novel"

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._available = self._check_repo()

    def _check_repo(self) -> bool:
        if not self.REPO_PATH.exists():
            return False
        # 检查可导入
        import sys
        try:
            sys.path.insert(0, str(self.REPO_PATH))
            import loom  # type: ignore
            sys.path.remove(str(self.REPO_PATH))
            return True
        except Exception as e:
            logger.info(f"third_party/loom-novel 模块未就绪: {e}")
            return False

    @property
    def available(self) -> bool:
        return self.enabled and self._available

    def learn_fingerprint(self, user_history: str) -> Optional[Dict[str, Any]]:
        """学习用户写作指纹"""
        if not self.available:
            return None
        try:
            import sys
            sys.path.insert(0, str(self.REPO_PATH))
            from loom.fingerprint import learn  # type: ignore
            return learn(user_history)
        except Exception as e:
            logger.warning(f"调用 loom-novel 失败: {e}")
            return None
        finally:
            try:
                sys.path.remove(str(self.REPO_PATH))
            except ValueError:
                pass

    def apply_fingerprint(self, content: str,
                         fingerprint: Dict[str, Any]) -> Optional[str]:
        """应用用户写作指纹"""
        if not self.available:
            return None
        try:
            import sys
            sys.path.insert(0, str(self.REPO_PATH))
            from loom.fingerprint import apply as loom_apply  # type: ignore
            return loom_apply(content, fingerprint)
        except Exception as e:
            logger.warning(f"调用 loom-novel 失败: {e}")
            return None
        finally:
            try:
                sys.path.remove(str(self.REPO_PATH))
            except ValueError:
                pass
