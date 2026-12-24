"""
Morpheus 胶水适配器
- 真实仓库位于 third_party/Morpheus（无 license，默认不启用）
- 本系统已通过自研 MemoryPlugin 实现三层记忆等价功能
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class MorpheusAdapter:
    """Morpheus 仓库胶水适配器（默认禁用，需用户自行确认 license）"""

    REPO_PATH = Path(__file__).resolve().parents[3] / "third_party" / "Morpheus"

    def __init__(self, enabled: bool = False):
        self.enabled = enabled
        self._available = self.REPO_PATH.exists()
        if self.enabled and not self._available:
            logger.warning("third_party/Morpheus 仓库未克隆（无 license 风险，默认不内置）")

    @property
    def available(self) -> bool:
        return self.enabled and self._available
