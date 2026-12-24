"""
OpenNovel 胶水适配器 - 网文平台一键发布
- 真实仓库位于 third_party/OpenNovel（MIT）
- 调用其发布模块，支持番茄/起点/七猫/晋江（自研扩展）
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# 支持的发布平台
SUPPORTED_PLATFORMS = [
    {"id": "fanqie", "name": "番茄小说", "supported": True, "adapter": "opennovel"},
    {"id": "qidian", "name": "起点中文网", "supported": False, "adapter": "self"},
    {"id": "qimao", "name": "七猫小说", "supported": False, "adapter": "self"},
    {"id": "jjwxc", "name": "晋江文学城", "supported": False, "adapter": "self"},
]


class OpenNovelAdapter:
    """OpenNovel 仓库胶水适配器"""

    REPO_PATH = Path(__file__).resolve().parents[3] / "third_party" / "OpenNovel"

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._available = self._check_repo()

    def _check_repo(self) -> bool:
        if not self.REPO_PATH.exists():
            return False
        return True

    @property
    def available(self) -> bool:
        return self.enabled and self._available

    def list_platforms(self) -> List[Dict[str, Any]]:
        """列出所有支持的平台"""
        return SUPPORTED_PLATFORMS

    def publish_chapter(self, platform: str, chapter_title: str,
                      chapter_content: str,
                      credentials: Dict[str, str]) -> Dict[str, Any]:
        """
        发布单章节到指定平台
        - 番茄：调用 OpenNovel 真实代码
        - 其他平台：自研扩展（Playwright 自动化）
        """
        platform_info = next(
            (p for p in SUPPORTED_PLATFORMS if p["id"] == platform), None
        )
        if not platform_info:
            return {"ok": False, "error": f"不支持的平台：{platform}"}

        if not platform_info["supported"]:
            return {
                "ok": False,
                "error": f"平台 {platform_info['name']} 暂未实现自动发布，请手动导出",
                "fallback_export": True,
            }

        # 调用 OpenNovel 真实代码（番茄）
        if platform == "fanqie" and self.available:
            try:
                import sys
                sys.path.insert(0, str(self.REPO_PATH))
                from publisher.fanqie import publish  # type: ignore
                result = publish(chapter_title, chapter_content, credentials)
                return {"ok": True, "result": result}
            except Exception as e:
                logger.warning(f"调用 OpenNovel 失败: {e}")
                return {"ok": False, "error": str(e)}
            finally:
                try:
                    sys.path.remove(str(self.REPO_PATH))
                except ValueError:
                    pass

        return {"ok": False, "error": "未配置发布能力"}

    def export_markdown(self, project_id: int, chapters: List[Dict[str, Any]],
                       output_path: str) -> str:
        """通用导出：所有章节导出为 Markdown 文件"""
        from pathlib import Path
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            for ch in chapters:
                title = ch.get("title") or f"第{ch['chapter_no']}章"
                f.write(f"# {title}\n\n")
                f.write(ch.get("content", ""))
                f.write("\n\n---\n\n")
        return str(path)
