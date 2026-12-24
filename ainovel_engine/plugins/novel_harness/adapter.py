"""
novel-harness 胶水适配器
- 真实仓库位于 third_party/novel-harness（CC BY-NC-SA 4.0，仅参考结构）
- 本系统已通过自研 StylePlugin 实现等价功能
- 此胶水层提供「调用真实仓库」的开关：当用户已自行安装 novel-harness 并希望启用时
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class NovelHarnessAdapter:
    """
    novel-harness 仓库胶水适配器
    - 默认不启用真实仓库调用（NC 协议风险）
    - 启用后通过 subprocess 调用其 CLI
    """

    REPO_PATH = Path(__file__).resolve().parents[3] / "third_party" / "novel-harness"

    def __init__(self, enabled: bool = False):
        self.enabled = enabled
        self._available = self._check_repo()

    def _check_repo(self) -> bool:
        if not self.REPO_PATH.exists():
            logger.info("third_party/novel-harness 仓库未找到（CC NC 协议，默认不内置）")
            return False
        return True

    @property
    def available(self) -> bool:
        return self.enabled and self._available

    def extract_features(self, text: str) -> Optional[str]:
        """调用真实 novel-harness 提取文风特征"""
        if not self.available:
            return None
        try:
            result = subprocess.run(
                ["python", "-m", "novel_harness", "extract", "--stdin"],
                input=text.encode("utf-8"),
                capture_output=True, timeout=60,
                cwd=str(self.REPO_PATH),
            )
            if result.returncode == 0:
                return result.stdout.decode("utf-8")
        except Exception as e:
            logger.warning(f"调用 novel-harness 失败: {e}")
        return None

    def de_ai(self, text: str) -> Optional[str]:
        """调用真实 novel-harness 去 AI 化"""
        if not self.available:
            return None
        try:
            result = subprocess.run(
                ["python", "-m", "novel_harness", "de-ai", "--stdin"],
                input=text.encode("utf-8"),
                capture_output=True, timeout=120,
                cwd=str(self.REPO_PATH),
            )
            if result.returncode == 0:
                return result.stdout.decode("utf-8")
        except Exception as e:
            logger.warning(f"调用 novel-harness 失败: {e}")
        return None
