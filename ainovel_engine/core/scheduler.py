"""
工作流调度器 - 说明书 3.2.2 三档工作流 + v1.1 全部改进
- auto: 全自动 AI 创作
- semi: 半人工审核创作（推荐）
- manual: 全手动把控创作

驱动流程：世界观→大纲→[HITL+人设锁定]→细纲→[人设提案+HITL+写入L3]→
         正文→七维评审+钩子检测+情感曲线→[钩子不合格自动重写]→修正→[HITL]→存档
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from ..config import ProjectConfig
from ..data import Database, Step, get_database, get_state_pool
from ..llm import ChatMessage, LLMRouter
from .prompts import (
    CHAPTER_OUTLINE_PROMPT, CHAPTER_WRITE_PROMPT,
    OUTLINE_PROMPT, WORLDVIEW_PROMPT,
)
from .quality import ReviewReport, SevenDimReviewer

logger = logging.getLogger(__name__)


class WorkflowMode(str, Enum):
    AUTO = "auto"
    SEMI = "semi"
    MANUAL = "manual"


# 关键节点（说明书 3.2.2 第 3 条）
HITL_POINTS = {
    "outline_review": "大纲定稿审核",
    "key_plot_twist": "核心剧情转折审核",
    "character_setup": "人物人设调整审核",
    "chapter_critical": "关键章节审核",
}


@dataclass
class WorkflowContext:
    """单次工作流的上下文"""
    project_id: int
    project_cfg: ProjectConfig
    mode: WorkflowMode = WorkflowMode.SEMI
    # 当前流程位置
    step: Step = Step.IDLE
    current_volume: int = 1
    current_chapter: int = 0
    # 缓存的中间产物
    worldview: str = ""
    outline: str = ""
    last_review: Optional[ReviewReport] = None
    # HITL 等待队列
    pending_hitl: Optional[dict] = None


class WorkflowScheduler:
    """
    工作流调度器
    - 自动驱动创作全流程
    - 在 HITL 节点暂停，等待人工确认
    - 失败时通过断点续创恢复
    """

    def __init__(self, llm: Optional[LLMRouter] = None,
                db: Optional[Database] = None):
        self.llm = llm or LLMRouter()
        self.db = db or get_database()
        self.state_pool = get_state_pool()
        self.reviewer = SevenDimReviewer(self.llm)
        # 注册 HITL 回调
        self._hitl_callbacks: List[Callable] = []
        # 插件槽位（在 engine 中注入）
        self.style_plugin = None  # StylePlugin
        self.memory_plugin = None  # MemoryPlugin
        self.agent_plugin = None  # AgentPlugin

    def register_hitl_callback(self, callback: Callable) -> None:
        """注册 HITL 回调（被 UI 注入以弹窗确认）"""
        self._hitl_callbacks.append(callback)

    def _need_hitl(self, ctx: WorkflowContext, point: str) -> bool:
        """判断当前节点是否需要人工审核"""
        if ctx.mode == WorkflowMode.AUTO:
            return False
        if ctx.mode == WorkflowMode.MANUAL:
            return True
        # SEMI 模式：仅关键节点
        return point in ("outline_review", "key_plot_twist", "character_setup")

    def _hitl_pause(self, ctx: WorkflowContext, point: str,
                  content: str, summary: str = "") -> dict:
        """触发 HITL 暂停"""
        review_data = {
            "review_type": point,
            "review_name": HITL_POINTS.get(point, point),
            "subject": content[:5000],
            "summary": summary,
            "project_id": ctx.project_id,
        }
        self.state_pool.request_hitl_review(ctx.project_id, review_data)
        # 通知回调
        for cb in self._hitl_callbacks:
            try:
                cb(ctx.project_id, review_data)
            except Exception as e:
                logger.warning(f"HITL 回调异常: {e}")
        return review_data

    # ============ 主流程驱动 ============

    def generate_worldview(self, ctx: WorkflowContext) -> str:
        """生成世界观（兼容旧接口：直接生成完整世界观）"""
        self.state_pool.set_step(ctx.project_id, Step.OUTLINING)
        prompt = WORLDVIEW_PROMPT.format(
            genre="、".join(ctx.project_cfg.genres) if ctx.project_cfg.genres else ctx.project_cfg.genre,
            positioning="百万字长篇原创",
            target_words=ctx.project_cfg.target_words,
        )
        messages = [
            ChatMessage("system",
                       "你是一位资深网文世界观架构师，输出规范、详细。"),
            ChatMessage("user", prompt),
        ]
        worldview = self.llm.chat(messages, tier="heavy", module="memory",
                                project_id=ctx.project_id,
                                max_tokens=3000)
        ctx.worldview = worldview
        # 保存为 L3 长期记忆
        if self.memory_plugin:
            self.memory_plugin.save_worldview(ctx.project_id, worldview)
        self.db.log_event(ctx.project_id, "worldview_generated", {
            "length": len(worldview),
        })
        return worldview

    # ============ v1.6: 世界观交互式生成 ============

    def generate_worldview_candidates(self, ctx: WorkflowContext,
                                       count: int = 3) -> list:
        """
        v1.6: 生成多个世界观候选（1-2 句话总结）
        返回 [{"id": 0, "summary": "..."}, ...]
        """
        genres_str = "、".join(ctx.project_cfg.genres) if ctx.project_cfg.genres else ctx.project_cfg.genre
        prompt = f"""请为以下小说生成 {count} 个不同的世界观候选方案。
每个候选用 1-2 句话简明总结核心设定。

【作品名】{ctx.project_cfg.name}
【题材】{genres_str}
【情感线】{ctx.project_cfg.romance_type}
【目标字数】{ctx.project_cfg.target_words}

要求：
1. {count} 个候选要有明显差异（不同世界观核心）
2. 每个候选 1-2 句话，突出独特设定
3. 适合百万字长篇展开

输出格式（每行一个候选，编号开头）：
1. xxx
2. xxx
3. xxx
"""
        messages = [
            ChatMessage("system", "你是资深网文世界观架构师。"),
            ChatMessage("user", prompt),
        ]
        raw = self.llm.chat(messages, tier="heavy", module="memory",
                           project_id=ctx.project_id, max_tokens=800)
        # 解析候选列表
        candidates = []
        for line in raw.strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            # 匹配 "1. xxx" 或 "1、xxx" 格式
            import re
            m = re.match(r"^(\d+)[.、]\s*(.+)", line)
            if m:
                candidates.append({
                    "id": len(candidates),
                    "summary": m.group(2).strip(),
                })
        if not candidates:
            # 兜底：把整段作为 1 个候选
            candidates.append({"id": 0, "summary": raw.strip()[:200]})
        self.db.log_event(ctx.project_id, "worldview_candidates_generated",
                         {"count": len(candidates)})
        return candidates

    def expand_worldview(self, ctx: WorkflowContext,
                         selected_summaries: list) -> str:
        """
        v1.6: 对选中的世界观候选进行详细补充
        selected_summaries: 用户选中的候选 summary 列表
        返回详细的世界观设定
        """
        genres_str = "、".join(ctx.project_cfg.genres) if ctx.project_cfg.genres else ctx.project_cfg.genre
        summaries_text = "\n".join(f"- {s}" for s in selected_summaries)
        prompt = f"""请基于以下选中的世界观方向，生成详细的世界观设定。

【作品名】{ctx.project_cfg.name}
【题材】{genres_str}
【情感线】{ctx.project_cfg.romance_type}
【选中的世界观方向】
{summaries_text}

请输出以下五大类的世界观要素，每类至少 3 条：
1. 地理：主要场景、地名、风物
2. 势力：主要门派/势力/组织
3. 规则：力量体系/修炼体系/社会规则
4. 历史：重要历史事件、传说
5. 物品：核心道具、神器、禁忌物品

输出格式：
## 地理
- 名称：描述
...
## 势力
- 名称：描述
...
（其他类推）"""
        messages = [
            ChatMessage("system", "你是一位资深网文世界观架构师。"),
            ChatMessage("user", prompt),
        ]
        worldview = self.llm.chat(messages, tier="heavy", module="memory",
                                project_id=ctx.project_id, max_tokens=3000)
        ctx.worldview = worldview
        # 保存为 L3 长期记忆
        if self.memory_plugin:
            self.memory_plugin.save_worldview(ctx.project_id, worldview)
        self.db.log_event(ctx.project_id, "worldview_expanded",
                         {"length": len(worldview)})
        return worldview

    def suggest_worldview_modifications(self, ctx: WorkflowContext,
                                        worldview: str,
                                        user_feedback: str = "") -> str:
        """
        v1.6: 对世界观提供建议修改
        返回修改建议 + 修改后的世界观
        """
        genres_str = "、".join(ctx.project_cfg.genres) if ctx.project_cfg.genres else ctx.project_cfg.genre
        prompt = f"""请对以下世界观设定提供修改建议，并输出修改后的版本。

【题材】{genres_str}
【情感线】{ctx.project_cfg.romance_type}

【当前世界观】
{worldview[:3000]}

【用户修改要求】
{user_feedback or "请自行评估并提供优化建议"}

请输出：
## 修改建议
1. xxx
2. xxx
...

## 修改后的世界观
（完整输出修改后的世界观设定）"""
        messages = [
            ChatMessage("system", "你是资深网文世界观架构师。"),
            ChatMessage("user", prompt),
        ]
        result = self.llm.chat(messages, tier="heavy", module="memory",
                              project_id=ctx.project_id, max_tokens=3000)
        # 提取修改后的世界观
        if "## 修改后的世界观" in result:
            parts = result.split("## 修改后的世界观", 1)
            suggestions = parts[0].strip()
            new_worldview = parts[1].strip() if len(parts) > 1 else worldview
            # 更新 ctx 和 L3
            ctx.worldview = new_worldview
            if self.memory_plugin:
                self.memory_plugin.save_worldview(ctx.project_id, new_worldview)
            return f"{suggestions}\n\n---\n\n## 修改后的世界观\n{new_worldview}"
        return result

    def merge_worldviews(self, ctx: WorkflowContext,
                         worldviews: list) -> str:
        """
        v1.6: 融合多个世界观为一个
        """
        genres_str = "、".join(ctx.project_cfg.genres) if ctx.project_cfg.genres else ctx.project_cfg.genre
        wv_text = "\n\n---\n\n".join(
            f"【方案 {i+1}】\n{wv}" for i, wv in enumerate(worldviews)
        )
        prompt = f"""请将以下多个世界观方案融合为一个完整的世界观设定。

【题材】{genres_str}
【情感线】{ctx.project_cfg.romance_type}

【多个世界观方案】
{wv_text[:5000]}

要求：
1. 取各方案精华，融合为一个完整世界观
2. 保持设定一致性，不矛盾
3. 适合百万字长篇展开

输出格式：
## 地理
...
## 势力
...
（其他类推）"""
        messages = [
            ChatMessage("system", "你是资深网文世界观架构师。"),
            ChatMessage("user", prompt),
        ]
        merged = self.llm.chat(messages, tier="heavy", module="memory",
                              project_id=ctx.project_id, max_tokens=3000)
        ctx.worldview = merged
        if self.memory_plugin:
            self.memory_plugin.save_worldview(ctx.project_id, merged)
        self.db.log_event(ctx.project_id, "worldview_merged",
                         {"source_count": len(worldviews)})
        return merged

    def generate_outline(self, ctx: WorkflowContext) -> str:
        """生成大纲（卷弧双层 + v1.1 关键人设骨架 + v1.2 情感线 + v1.4 多题材）"""
        self.state_pool.set_step(ctx.project_id, Step.OUTLINING,
                                {"current_volume": ctx.current_volume})
        # v1.4: 支持多题材
        genres_str = "、".join(ctx.project_cfg.genres) if ctx.project_cfg.genres else ctx.project_cfg.genre
        prompt = OUTLINE_PROMPT.format(
            name=ctx.project_cfg.name,
            genre=genres_str,
            romance_type=ctx.project_cfg.romance_type,
            target_words=ctx.project_cfg.target_words,
            plot_pace=ctx.project_cfg.plot_pace,
            worldview=ctx.worldview or "（待生成）",
        )
        messages = [
            ChatMessage("system", "你是一位资深网文大纲架构师。"),
            ChatMessage("user", prompt),
        ]
        outline = self.llm.chat(messages, tier="heavy",
                               module="agent_pipeline",
                               project_id=ctx.project_id,
                               max_tokens=4000)
        ctx.outline = outline

        # v1.1: 从大纲中提取关键人物骨架
        locked_characters = self._extract_locked_characters(outline)

        # 保存（带 locked_characters）
        outline_id = self.db.save_outline(
            project_id=ctx.project_id,
            volume=ctx.current_volume,
            arc=f"卷{ctx.current_volume}主弧",
            chapter_start=1,
            chapter_end=50,
            content=outline,
            locked_characters=locked_characters,
        )

        # v1.1: 大纲审核通过后立即把关键人物写入 L3（人设永久锁定）
        # 注意：此处是"提案式锁定"，后续细纲只能补充细节，不能颠覆
        if self.memory_plugin and locked_characters:
            for char in locked_characters:
                try:
                    # 检查是否已存在同名人物
                    existing = [c for c in self.db.list_characters(ctx.project_id)
                               if c["name"] == char.get("name")]
                    if not existing:
                        # 新建人物档案
                        self.db.save_character(
                            project_id=ctx.project_id,
                            name=char.get("name", "未命名"),
                            role=char.get("role", "配角"),
                            relationship=char.get("relationship", ""),
                            locked_at_volume=ctx.current_volume,
                            locked_by_outline_id=outline_id,
                            locked_fields=char.get("locked_fields",
                                                 ["name", "role", "relationship"]),
                        )
                        # 同步到 L3 记忆
                        self.memory_plugin.save_character(
                            project_id=ctx.project_id,
                            name=char.get("name", "未命名"),
                            chapter_no=0,
                            role=char.get("role", "配角"),
                            relationship=char.get("relationship", ""),
                        )
                except Exception as e:
                    logger.warning(f"大纲层锁定人物失败: {e}")

        self.db.log_event(ctx.project_id, "outline_generated", {
            "volume": ctx.current_volume,
            "locked_characters_count": len(locked_characters),
        })

        # HITL: 大纲审核
        if self._need_hitl(ctx, "outline_review"):
            review_subject = outline
            if locked_characters:
                review_subject += "\n\n## v1.1 关键人物骨架\n" + json.dumps(
                    locked_characters, ensure_ascii=False, indent=2,
                )
            self._hitl_pause(ctx, "outline_review", review_subject,
                           f"卷{ctx.current_volume}大纲已生成（含 {len(locked_characters)} 个关键人物骨架），请审核")
        return outline

    def _extract_locked_characters(self, outline_text: str) -> list:
        """从大纲文本中提取关键人物骨架 JSON"""
        # 寻找 ```json ... ``` 块
        patterns = [
            r"```json\s*\n(\[[\s\S]*?\])\n```",
            r"```json\s*(\[[\s\S]*?\])```",
            r"关键人物骨架[\s\S]*?(\[[\s\S]*?\])",
        ]
        for pat in patterns:
            m = re.search(pat, outline_text)
            if m:
                try:
                    data = json.loads(m.group(1))
                    if isinstance(data, list):
                        return data
                except json.JSONDecodeError:
                    continue
        return []

    def _extract_proposed_characters(self, chapter_outline: str) -> list:
        """从细纲文本中提取本章人设提案 JSON"""
        # 寻找 ```json ... ``` 块
        patterns = [
            r"```json\s*\n(\[[\s\S]*?\])\n```",
            r"```json\s*(\[[\s\S]*?\])```",
            r"人设提案[\s\S]*?(\[[\s\S]*?\])",
        ]
        for pat in patterns:
            m = re.search(pat, chapter_outline)
            if m:
                try:
                    data = json.loads(m.group(1))
                    if isinstance(data, list):
                        return data
                except json.JSONDecodeError:
                    continue
        return []

    def generate_chapter_outline(self, ctx: WorkflowContext,
                                 chapter_no: int,
                                 plot_points: List[str],
                                 prev_chapter_tail: str = "",
                                 foreshadowings: List[str] = None) -> str:
        """生成单章细纲（v1.1: 同步产出人设提案 + v1.7: 严格遵循已确认的大纲）"""
        self.state_pool.set_step(ctx.project_id, Step.CHAPTER_OUTLINING,
                                {"current_chapter": chapter_no})
        ctx.current_chapter = chapter_no

        # v1.7: 从记忆库读取已确认的大纲，作为细纲生成的约束
        confirmed_outline = ""
        if self.memory_plugin:
            # L3 中的已确认大纲
            mems = self.db.list_memories(ctx.project_id, "L3", "plot")
            for m in mems:
                if "已确认大纲" in m.get("content", ""):
                    confirmed_outline = m["content"]
                    break
        if not confirmed_outline:
            # 兜底：从数据库 outlines 表读
            latest = self.db.get_latest_outline(ctx.project_id)
            if latest:
                confirmed_outline = latest.get("content", "")

        prompt = CHAPTER_OUTLINE_PROMPT.format(
            chapter_no=chapter_no,
            name=ctx.project_cfg.name,
            arc=f"卷{ctx.current_volume}",
            prev_chapter_tail=prev_chapter_tail[:1000] or "（首章）",
            plot_points="\n".join(f"- {p}" for p in plot_points),
            foreshadowings="\n".join(f"- {f}" for f in (foreshadowings or [])) or "无",
            target_words=ctx.project_cfg.chapter_words,
        )
        # v1.7: 在 prompt 中注入已确认的大纲作为约束
        if confirmed_outline:
            prompt = (
                f"【已确认的大纲（必须严格遵循，不得偏离）】\n"
                f"{confirmed_outline[:2000]}\n\n"
                f"{prompt}"
            )
        messages = [
            ChatMessage("system", "你是一位资深网文细纲撰写者。严格遵循已确认的大纲。"),
            ChatMessage("user", prompt),
        ]
        chapter_outline = self.llm.chat(messages, tier="heavy",
                                       module="agent_pipeline",
                                       project_id=ctx.project_id,
                                       chapter_no=chapter_no,
                                       max_tokens=2500)

        # v1.1: 从细纲中提取本章人设提案
        proposed_characters = self._extract_proposed_characters(chapter_outline)

        # 保存（带 proposed_characters）
        self.db.save_chapter_outline(
            project_id=ctx.project_id,
            chapter_no=chapter_no,
            title=f"第{chapter_no}章",
            summary=chapter_outline[:500],
            plot_points=plot_points,
            foreshadowings=foreshadowings or [],
            target_words=ctx.project_cfg.chapter_words,
            proposed_characters=proposed_characters,
        )

        # v1.1: 若有新登场人物提案，触发 HITL 审核人设
        if proposed_characters and self._need_hitl(ctx, "character_setup"):
            review_subject = chapter_outline + "\n\n## v1.1 本章人设提案\n" + json.dumps(
                proposed_characters, ensure_ascii=False, indent=2,
            )
            self._hitl_pause(
                ctx, "character_setup", review_subject,
                f"第{chapter_no}章细纲已生成（含 {len(proposed_characters)} 个人物提案），请审核人设",
            )

        self.db.log_event(ctx.project_id, "chapter_outline_generated",
                        {"chapter_no": chapter_no,
                         "proposed_characters_count": len(proposed_characters)})
        return chapter_outline

    def suggest_outline_modifications(self, ctx: WorkflowContext,
                                       outline: str,
                                       user_feedback: str = "") -> str:
        """
        v1.6: 对大纲提供建议修改
        返回修改建议 + 修改后的大纲
        """
        genres_str = "、".join(ctx.project_cfg.genres) if ctx.project_cfg.genres else ctx.project_cfg.genre
        prompt = f"""请对以下大纲提供修改建议，并输出修改后的大纲。

【作品名】{ctx.project_cfg.name}
【题材】{genres_str}
【情感线】{ctx.project_cfg.romance_type}

【当前大纲】
{outline[:4000]}

【用户修改要求】
{user_feedback or "请自行评估并提供优化建议（如：节奏、伏笔、人设、剧情逻辑等）"}

请输出：
## 修改建议
1. xxx
2. xxx
...

## 修改后的大纲
（完整输出修改后的大纲）"""
        messages = [
            ChatMessage("system", "你是资深网文大纲架构师。"),
            ChatMessage("user", prompt),
        ]
        result = self.llm.chat(messages, tier="heavy", module="agent_pipeline",
                              project_id=ctx.project_id, max_tokens=4000)
        # 提取修改后的大纲
        if "## 修改后的大纲" in result:
            parts = result.split("## 修改后的大纲", 1)
            suggestions = parts[0].strip()
            new_outline = parts[1].strip() if len(parts) > 1 else outline
            ctx.outline = new_outline
            # 更新数据库中的大纲
            self.db.save_outline(
                project_id=ctx.project_id,
                volume=ctx.current_volume,
                arc=f"卷{ctx.current_volume}主弧",
                chapter_start=1, chapter_end=50,
                content=new_outline,
            )
            self.db.log_event(ctx.project_id, "outline_modified",
                             {"length": len(new_outline)})
            return f"{suggestions}\n\n---\n\n## 修改后的大纲\n{new_outline}"
        return result

    def suggest_chapter_outline_modifications(self, ctx: WorkflowContext,
                                               chapter_no: int,
                                               chapter_outline: str,
                                               user_feedback: str = "") -> str:
        """
        v1.6: 对细纲提供建议修改
        返回修改建议 + 修改后的细纲
        """
        genres_str = "、".join(ctx.project_cfg.genres) if ctx.project_cfg.genres else ctx.project_cfg.genre
        prompt = f"""请对以下章节细纲提供修改建议，并输出修改后的细纲。

【作品名】{ctx.project_cfg.name}
【题材】{genres_str}
【章节号】第 {chapter_no} 章

【当前细纲】
{chapter_outline[:3000]}

【用户修改要求】
{user_feedback or "请自行评估并提供优化建议（如：情节推进、伏笔安排、人设一致性等）"}

请输出：
## 修改建议
1. xxx
2. xxx
...

## 修改后的细纲
（完整输出修改后的细纲）"""
        messages = [
            ChatMessage("system", "你是资深网文细纲撰写者。"),
            ChatMessage("user", prompt),
        ]
        result = self.llm.chat(messages, tier="heavy", module="agent_pipeline",
                              project_id=ctx.project_id,
                              chapter_no=chapter_no, max_tokens=2500)
        # 提取修改后的细纲
        if "## 修改后的细纲" in result:
            parts = result.split("## 修改后的细纲", 1)
            suggestions = parts[0].strip()
            new_outline = parts[1].strip() if len(parts) > 1 else chapter_outline
            # 更新数据库
            self.db.save_chapter_outline(
                project_id=ctx.project_id, chapter_no=chapter_no,
                title=f"第{chapter_no}章", summary=new_outline[:500],
                plot_points=[], foreshadowings=[],
                target_words=ctx.project_cfg.chapter_words,
            )
            self.db.log_event(ctx.project_id, "chapter_outline_modified",
                             {"chapter_no": chapter_no})
            return f"{suggestions}\n\n---\n\n## 修改后的细纲\n{new_outline}"
        return result

    def confirm_chapter_characters(self, ctx: WorkflowContext,
                                  chapter_no: int,
                                  confirmed: list) -> None:
        """v1.1: 人工确认本章人设后，写入 L3 记忆"""
        self.db.confirm_chapter_characters(
            ctx.project_id, chapter_no, confirmed,
        )
        if self.memory_plugin:
            for char in confirmed:
                if not isinstance(char, dict):
                    continue
                action = char.get("action", "new")
                name = char.get("name", "")
                if not name:
                    continue
                # 检查是否已存在
                existing = [c for c in self.db.list_characters(ctx.project_id)
                           if c["name"] == name]
                if action == "new" and not existing:
                    # v1.1: 检查是否违反大纲层锁定（同名人物不允许颠覆 role）
                    self.memory_plugin.save_character(
                        project_id=ctx.project_id,
                        name=name,
                        chapter_no=chapter_no,
                        role=char.get("role", "配角"),
                        personality=char.get("personality", ""),
                        ability=char.get("ability", ""),
                        relationship=char.get("relationship", ""),
                        catchphrase=char.get("catchphrase", ""),
                        background=char.get("background", ""),
                    )
                elif action == "update" and existing:
                    # 更新已有人物（不允许修改 locked_fields）
                    # 这里只追加 voice_samples，不修改 locked_fields
                    pass
        self.db.log_event(ctx.project_id, "chapter_characters_confirmed",
                        {"chapter_no": chapter_no, "count": len(confirmed)})

    def write_chapter(self, ctx: WorkflowContext, chapter_no: int,
                     chapter_outline: str,
                     memory_summary: str = "",
                     style_features: str = "") -> str:
        """生成单章正文（v1.1: voice 一致性 + v1.7: 严格遵循已确认的世界观/大纲）"""
        self.state_pool.set_step(ctx.project_id, Step.CHAPTER_WRITING,
                                {"current_chapter": chapter_no})
        ctx.current_chapter = chapter_no

        # 文风特征注入（如启用 novel-harness）
        if self.style_plugin and not style_features:
            style_features = self.style_plugin.retrieve_style_features(
                genres=ctx.project_cfg.genres or [ctx.project_cfg.genre],
                project_id=ctx.project_id,
            )

        # v1.7: 从记忆库读取已确认的世界观/大纲，注入 prompt
        confirmed_context = ""
        if self.memory_plugin:
            worldview = self.memory_plugin.get_worldview(ctx.project_id)
            if worldview:
                confirmed_context += f"【已确认的世界观（必须遵循）】\n{worldview[:1500]}\n\n"
            # 已确认大纲
            mems = self.db.list_memories(ctx.project_id, "L3", "plot")
            for m in mems:
                if "已确认大纲" in m.get("content", ""):
                    confirmed_context += f"【已确认的大纲（必须遵循）】\n{m['content'][:1500]}\n\n"
                    break

        # v1.9: 注入写作限制
        writing_rules = ctx.project_cfg.writing_rules or []
        if not writing_rules:
            writing_rules = self.db.get_writing_rules(ctx.project_id)
        rules_text = ""
        if writing_rules:
            rules_text = "\n【写作限制（必须严格遵守）】\n" + "\n".join(f"- {r}" for r in writing_rules)

        prompt = CHAPTER_WRITE_PROMPT.format(
            chapter_no=chapter_no,
            name=ctx.project_cfg.name,
            genre=ctx.project_cfg.genre,
            chapter_outline=chapter_outline,
            memory_summary=memory_summary or "（无前置记忆）",
            style_features=style_features or "（无文风特征注入）",
            target_words=ctx.project_cfg.chapter_words,
        )
        # v1.7: 在 prompt 前面注入已确认的世界观/大纲
        if confirmed_context:
            prompt = confirmed_context + prompt
        # v1.9: 追加写作限制
        prompt = prompt + rules_text
        messages = [
            ChatMessage("system",
                       "你是一位资深网文作家，文笔自然流畅，避免 AI 模板感。"
                       "严格遵循已确认的世界观和大纲。"),
            ChatMessage("user", prompt),
        ]
        chapter_content = self.llm.chat(messages, tier="heavy",
                                       module="agent_pipeline",
                                       project_id=ctx.project_id,
                                       chapter_no=chapter_no,
                                       max_tokens=6000)

        # 文风去 AI 化（如启用）
        if self.style_plugin:
            chapter_content = self.style_plugin.de_ai_post_process(
                chapter_content, ctx.project_cfg.style_intensity,
            )

        # 保存章节
        self.db.save_chapter(
            project_id=ctx.project_id,
            chapter_no=chapter_no,
            title=f"第{chapter_no}章",
            content=chapter_content,
        )

        # v1.1: voice 一致性检测（多角色对话风格漂移检测）
        if self.memory_plugin:
            try:
                voice_issues = self.memory_plugin.check_dialogue_voice(
                    ctx.project_id, chapter_no, chapter_content,
                )
                if voice_issues:
                    self.db.log_event(ctx.project_id, "voice_inconsistency_detected",
                                    {"chapter_no": chapter_no,
                                     "issues": voice_issues})
            except Exception as e:
                logger.warning(f"voice 一致性检测失败: {e}")

        # 写入记忆（短期）
        if self.memory_plugin:
            self.memory_plugin.save_chapter_memory(
                ctx.project_id, chapter_no, chapter_content,
            )

        # v1.1: 更新伏笔超期状态
        try:
            newly_overdue = self.db.update_overdue_foreshadowings(
                ctx.project_id, chapter_no,
            )
            if newly_overdue:
                logger.warning(
                    f"⚠️ 项目 {ctx.project_id} 第 {chapter_no} 章："
                    f"新增 {len(newly_overdue)} 条超期伏笔"
                )
        except Exception as e:
            logger.debug(f"伏笔倒计时更新失败（忽略）: {e}")

        self.db.log_event(ctx.project_id, "chapter_generated",
                        {"chapter_no": chapter_no,
                         "word_count": len(chapter_content)})
        return chapter_content

    def review_chapter(self, ctx: WorkflowContext, chapter_no: int,
                      chapter_content: str,
                      context_summary: str = "",
                      auto_rewrite_hook: bool = True) -> ReviewReport:
        """
        七维评审 + v1.1 章末钩子检测 + 情感曲线 + 钩子自动重写
        """
        self.state_pool.set_step(ctx.project_id, Step.REVIEWING,
                                {"current_chapter": chapter_no})
        report = self.reviewer.review(
            project_id=ctx.project_id,
            chapter_no=chapter_no,
            chapter_content=chapter_content,
            context_summary=context_summary,
            project_name=ctx.project_cfg.name,
            genre=ctx.project_cfg.genre,
            strictness=ctx.project_cfg.review_strictness,
        )
        ctx.last_review = report

        # v1.1: 钩子不合格自动重写最后 300 字
        hook_rewritten = False
        if (auto_rewrite_hook and report.hook_review
            and report.hook_review.needs_rewrite):
            try:
                chapter_content = self._rewrite_chapter_hook(
                    ctx, chapter_no, chapter_content,
                    report.hook_review.suggestions,
                )
                hook_rewritten = True
                # 重写后重新评审钩子
                from .quality import HookReview
                try:
                    new_hook = self.reviewer._review_hook(
                        ctx.project_id, chapter_no, chapter_content,
                    )
                    report.hook_review = new_hook
                except Exception:
                    pass
            except Exception as e:
                logger.warning(f"钩子自动重写失败: {e}")

        # 回写评审结果（含 hook_score + emotion_curve）
        ch = self.db.get_chapter(ctx.project_id, chapter_no)
        if ch:
            self.db.save_chapter(
                project_id=ctx.project_id, chapter_no=chapter_no,
                title=ch["title"] if ch else f"第{chapter_no}章",
                content=chapter_content,
                review_score=report.overall_score,
                review_detail=report.to_dict(),
                hook_score=report.hook_review.score if report.hook_review else None,
                hook_review=report.hook_review.to_dict() if report.hook_review else None,
                hook_rewritten=hook_rewritten,
                emotion_curve=(report.emotion_curve.to_dict()
                              if report.emotion_curve else None),
            )
        self.db.log_event(ctx.project_id, "review_completed",
                        {"chapter_no": chapter_no,
                         "score": report.overall_score,
                         "hook_score": (report.hook_review.score
                                       if report.hook_review else 0),
                         "hook_rewritten": hook_rewritten,
                         "passed": report.passed})

        # HITL: 关键章节（评分 < 7）需人工介入
        if not report.passed and self._need_hitl(ctx, "chapter_critical"):
            self._hitl_pause(ctx, "chapter_critical", chapter_content,
                           f"第{chapter_no}章评审未通过（{report.overall_score:.1f}/10），请人工介入")
        return report

    def _rewrite_chapter_hook(self, ctx: WorkflowContext, chapter_no: int,
                            chapter_content: str,
                            suggestions: list) -> str:
        """v1.1: 重写章节末尾，强化钩子"""
        # 取最后 500 字作为重写目标
        if len(chapter_content) < 600:
            tail_to_rewrite = chapter_content
            head = ""
        else:
            tail_to_rewrite = chapter_content[-500:]
            head = chapter_content[:-500]

        sugg_text = "\n".join(f"- {s}" for s in suggestions[:3]) or "增强悬念"
        prompt = f"""请重写以下章节末尾，强化章末钩子（悬念/断章/情绪爆点/承上启下）。

【当前章末】
{tail_to_rewrite}

【改进建议】
{sugg_text}

要求：
1. 字数控制在 300-500 字
2. 必须有明确的钩子（悬念/转折/未解之谜/情绪冲击）
3. 直接输出重写后的段落，不要任何解释
"""
        messages = [
            ChatMessage("system", "你是网文钩子专家，擅长设计章末悬念。"),
            ChatMessage("user", prompt),
        ]
        new_tail = self.llm.chat(messages, tier="heavy",
                              module="agent_pipeline",
                              project_id=ctx.project_id,
                              chapter_no=chapter_no,
                              max_tokens=1000)
        return head + new_tail

    def revise_chapter(self, ctx: WorkflowContext, chapter_no: int,
                      chapter_content: str,
                      review: ReviewReport,
                      modifications: str = "") -> str:
        """修正章节正文"""
        self.state_pool.set_step(ctx.project_id, Step.REVISING,
                                {"current_chapter": chapter_no})
        issues_text = "\n".join(
            f"- {d.name_zh}（{d.score:.1f}）：{'; '.join(d.issues)}"
            for d in review.dimensions if d.issues
        )
        prompt = f"""请基于评审意见，修正以下章节正文：

【原文】
{chapter_content}

【评审意见】
{issues_text}

【人工修改要求】
{modifications or "无"}

要求：
1. 仅修改有问题的部分，保持整体结构不变
2. 不要输出修改说明，直接输出修正后的完整正文
"""
        messages = [
            ChatMessage("system", "你是一位资深网文润色师。"),
            ChatMessage("user", prompt),
        ]
        revised = self.llm.chat(messages, tier="heavy",
                               module="agent_pipeline",
                               project_id=ctx.project_id,
                               chapter_no=chapter_no,
                               max_tokens=6000)
        self.db.save_chapter(
            project_id=ctx.project_id, chapter_no=chapter_no,
            title=f"第{chapter_no}章", content=revised,
            review_score=review.overall_score,
            review_detail=review.to_dict(),
        )
        self.db.log_event(ctx.project_id, "chapter_revised",
                        {"chapter_no": chapter_no})
        return revised

    def save_checkpoint(self, ctx: WorkflowContext,
                       step: Optional[str] = None,
                       payload: Optional[dict] = None) -> int:
        """显式保存断点"""
        ckpt_step = step or ctx.step.value
        ckpt_payload = payload or {
            "current_volume": ctx.current_volume,
            "current_chapter": ctx.current_chapter,
            "worldview_length": len(ctx.worldview),
            "outline_length": len(ctx.outline),
        }
        from .checkpoint import CheckpointManager
        ckpt_mgr = CheckpointManager(self.db)
        return ckpt_mgr.save(
            project_id=ctx.project_id, step=ckpt_step,
            chapter_no=ctx.current_chapter, payload=ckpt_payload,
        )

    def resume(self, project_id: int) -> Dict[str, Any]:
        """从断点恢复"""
        from .checkpoint import CheckpointManager
        ckpt_mgr = CheckpointManager(self.db)
        return ckpt_mgr.resume(project_id)
