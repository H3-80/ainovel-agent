"""
长文持久化记忆插件 - 说明书 3.2.3
对应 Morpheus 仓库（无 license，仅参考 L1/L2/L3 设计，自研实现）

三层分级记忆：
- L1 短期：当前章节细节、临时上下文（每章后归档）
- L2 中期：人物剧情记忆、近期伏笔（卷内有效）
- L3 长期：世界观、核心人物档案、关键伏笔（全作品有效）

功能：
1. 三层分级记忆管理
2. 人设永久锁定
3. 伏笔自动记录与呼应
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..data import Database
from ..llm import ChatMessage, LLMRouter

logger = logging.getLogger(__name__)


# 记忆层级
LAYER_SHORT = "L1"   # 短期
LAYER_MID = "L2"     # 中期
LAYER_LONG = "L3"    # 长期

# 记忆类别
CAT_WORLD = "world"
CAT_CHARACTER = "character"
CAT_PLOT = "plot"
CAT_STYLE = "style"


@dataclass
class Memory:
    id: int
    project_id: int
    layer: str
    category: str
    content: str
    source_chapter: int
    importance: float
    is_archived: bool


class MemoryPlugin:
    """
    三层分级记忆管理（说明书 3.2.3）
    """

    def __init__(self, db: Database, llm: LLMRouter):
        self.db = db
        self.llm = llm

    # ============ 世界观（L3 长期） ============

    def save_worldview(self, project_id: int, worldview: str) -> int:
        """保存世界观为 L3 长期记忆"""
        return self.db.save_memory(
            project_id=project_id,
            layer=LAYER_LONG,
            category=CAT_WORLD,
            content=worldview,
            source_chapter=0,
            importance=1.0,
        )

    def get_worldview(self, project_id: int) -> Optional[str]:
        """读取世界观"""
        mems = self.db.list_memories(project_id, LAYER_LONG, CAT_WORLD)
        return mems[0]["content"] if mems else None

    # ============ 人物档案（L3 长期 + 人设永久锁定） ============

    def save_character(self, project_id: int, name: str,
                      chapter_no: int = 0, **kwargs) -> int:
        """保存人物档案（人设永久锁定）"""
        cid = self.db.save_character(project_id, name, **kwargs)
        # 同步到记忆层
        content = (
            f"【人物：{name}】\n"
            f"角色：{kwargs.get('role', '配角')}\n"
            f"性格：{kwargs.get('personality', '')}\n"
            f"能力：{kwargs.get('ability', '')}\n"
            f"关系：{kwargs.get('relationship', '')}\n"
            f"口头禅：{kwargs.get('catchphrase', '')}\n"
            f"背景：{kwargs.get('background', '')}"
        )
        self.db.save_memory(
            project_id=project_id,
            layer=LAYER_LONG,
            category=CAT_CHARACTER,
            content=content,
            source_chapter=chapter_no,
            importance=0.9,
        )
        return cid

    def get_characters(self, project_id: int) -> List[Dict[str, Any]]:
        return self.db.list_characters(project_id)

    def check_character_consistency(self, project_id: int,
                                    chapter_content: str) -> List[dict]:
        """检查本章是否有人设崩塌（说明书 3.2.3 第 2 条）"""
        issues = []
        characters = self.db.list_characters(project_id)
        for ch in characters:
            # 检查关键人设字段是否在章节中出现矛盾
            name = ch["name"]
            catchphrase = ch.get("catchphrase", "")
            if catchphrase and catchphrase in chapter_content:
                # 出现口头禅，OK
                continue
            # 简单检查人物是否出现
            if name in chapter_content and ch.get("personality"):
                # 用 LLM 检查人设一致性（轻量任务，可走本地模型）
                try:
                    issue = self._llm_check_consistency(ch, chapter_content)
                    if issue:
                        issues.append({"character": name, "issue": issue})
                except Exception:
                    pass
        return issues

    def check_dialogue_voice(self, project_id: int, chapter_no: int,
                            chapter_content: str) -> List[dict]:
        """
        v1.1: 多角色对话 voice 一致性检测
        - 抽取本章每个角色的代表台词
        - 与该角色历史台词样本比对
        - 检测风格漂移（同一人物在不同章节说话方式乱跳）
        """
        import re
        import json
        characters = self.db.list_characters(project_id)
        if not characters:
            return []

        # 抽取本章所有对话（中文引号 + 英文引号都识别）
        dialogue_pattern = re.compile(
            r'[\""]([^\""]{5,200})[\""]'
        )
        all_dialogues = dialogue_pattern.findall(chapter_content)
        if not all_dialogues:
            return []

        issues = []
        for char in characters:
            name = char["name"]
            # 找到本章中该角色说的对话（启发式：对话前 N 字内出现人物名）
            char_dialogues = []
            for i, dialogue in enumerate(all_dialogues):
                # 在 chapter_content 中定位该对话
                pos = chapter_content.find(dialogue)
                if pos < 0:
                    continue
                # 看对话前 80 字是否提到人物名
                context_before = chapter_content[max(0, pos - 80):pos]
                if name in context_before or name in dialogue:
                    char_dialogues.append(dialogue)
            if not char_dialogues:
                continue

            # 取前 3 句作为本章样本
            new_samples = char_dialogues[:3]

            # 与历史样本比对
            history_samples = char.get("voice_samples", [])
            if history_samples:
                # 用 LLM 检测风格漂移
                try:
                    drift = self._llm_check_voice_drift(
                        char, history_samples, new_samples,
                    )
                    if drift:
                        issues.append({
                            "character": name,
                            "chapter_no": chapter_no,
                            "issue": drift,
                            "new_samples": new_samples,
                        })
                except Exception as e:
                    logger.warning(f"voice drift 检测失败 ({name}): {e}")

            # 更新 voice_samples（保留最近 10 句）
            updated_samples = (history_samples + new_samples)[-10:]
            try:
                self.db.update_character_voice(char["id"], updated_samples)
            except Exception as e:
                logger.debug(f"更新 voice_samples 失败: {e}")

        return issues

    def _llm_check_voice_drift(self, character: dict,
                              history_samples: list,
                              new_samples: list) -> str:
        """v1.1: 用 LLM 检测同一角色新旧台词的风格漂移"""
        history_text = "\n".join(f"- {s}" for s in history_samples[:5])
        new_text = "\n".join(f"- {s}" for s in new_samples)
        prompt = f"""请检查人物「{character['name']}」的新台词与历史台词风格是否一致。

【人物档案】
- 性格：{character.get('personality', '')}
- 口头禅：{character.get('catchphrase', '')}

【历史台词】
{history_text or "（首次登场）"}

【本章新台词】
{new_text}

如果新台词与历史风格明显不一致（如人物突然变得啰嗦/文绉绉/语气突变），请用一句话指出；
如果一致，请输出"无问题"。
"""
        messages = [
            ChatMessage("system", "你是人物 voice 一致性检测器，简洁输出。"),
            ChatMessage("user", prompt),
        ]
        result = self.llm.chat(messages, tier="lightweight",
                           module="memory", temperature=0.2,
                           max_tokens=200)
        if "无问题" in result:
            return ""
        return result.strip()

    # ============ v1.1: 剧情事件因果图 ============

    def add_plot_event(self, project_id: int, chapter_no: int,
                     event_type: str, title: str,
                     description: str = "",
                     importance: str = "minor",
                     caused_by: list = None) -> int:
        """v1.1: 添加剧情事件，构建因果图"""
        return self.db.add_plot_event(
            project_id=project_id,
            chapter_no=chapter_no,
            event_type=event_type,
            title=title,
            description=description,
            importance=importance,
            caused_by=caused_by,
        )

    def resolve_plot_event(self, event_id: int) -> None:
        """v1.1: 标记剧情事件已解决"""
        self.db.resolve_plot_event(event_id)

    def list_plot_events(self, project_id: int,
                        status: Optional[str] = None) -> List[Dict[str, Any]]:
        """v1.1: 列出剧情事件"""
        return self.db.list_plot_events(project_id, status)

    def build_plot_mermaid(self, project_id: int,
                         max_events: int = 30) -> str:
        """v1.1: 生成剧情事件因果图的 Mermaid 代码"""
        events = self.db.list_plot_events(project_id)
        if not events:
            return "（暂无剧情事件）"
        # 取最重要的 max_events 个
        events = sorted(events, key=lambda e: (
            {"critical": 0, "major": 1, "minor": 2}.get(e["importance"], 3),
            e["chapter_no"],
        ))[:max_events]
        lines = ["graph TD"]
        # 节点
        for e in events:
            label = f'第{e["chapter_no"]}章 {e["title"]}'
            # 转义 Mermaid 特殊字符
            label = label.replace('"', "'").replace("[", "(").replace("]", ")")
            if e["status"] == "resolved":
                lines.append(f'    E{e["id"]}["{label} ✓"]')
            elif e["status"] == "abandoned":
                lines.append(f'    E{e["id"]}["{label} ✗"]')
            else:
                lines.append(f'    E{e["id"]}["{label}"]')
        # 因果边
        for e in events:
            for caused_by_id in (e.get("caused_by") or []):
                # 只画在本批事件中的边
                if any(ev["id"] == caused_by_id for ev in events):
                    lines.append(f"    E{caused_by_id} --> E{e['id']}")
        return "\n".join(lines)

    def _llm_check_consistency(self, character: dict, content: str) -> str:
        prompt = f"""请检查以下章节正文中，人物「{character['name']}」的人设是否一致。

【人物档案】
- 性格：{character.get('personality', '')}
- 能力：{character.get('ability', '')}
- 关系：{character.get('relationship', '')}
- 口头禅：{character.get('catchphrase', '')}

【章节正文片段】
{content[:3000]}

如发现人设矛盾，请用一句话指出；如一致，请输出"无问题"。
"""
        messages = [
            ChatMessage("system", "你是人设一致性检查器，简洁输出。"),
            ChatMessage("user", prompt),
        ]
        result = self.llm.chat(messages, tier="lightweight",
                            module="memory",
                            temperature=0.2, max_tokens=200)
        if "无问题" in result:
            return ""
        return result.strip()

    # ============ 章节记忆（L1 短期） ============

    def save_chapter_memory(self, project_id: int, chapter_no: int,
                          content: str) -> int:
        """保存章节正文为 L1 短期记忆"""
        # 提取关键事件（LLM 总结，走轻量模型）
        try:
            summary = self._llm_chapter_summary(content)
        except Exception:
            summary = content[:500]

        # 保存摘要为 L1
        mid = self.db.save_memory(
            project_id=project_id,
            layer=LAYER_SHORT,
            category=CAT_PLOT,
            content=f"【第{chapter_no}章 摘要】\n{summary}",
            source_chapter=chapter_no,
            importance=0.5,
        )

        # 若章节中有重要剧情变化（人物登场、伏笔埋设），升级为 L2
        self._auto_promote_to_l2(project_id, chapter_no, content, summary)

        # 归档旧的 L1 记忆（说明书 5.4 防冗余）
        if chapter_no > 5:
            archived = self.db.archive_old_memories(
                project_id, chapter_no - 3,
            )
            if archived:
                logger.info(f"已归档 {archived} 条 L1 旧记忆")
        return mid

    def _llm_chapter_summary(self, content: str) -> str:
        """LLM 总结章节关键事件"""
        prompt = f"""请用 200 字以内总结以下章节正文的关键信息：
- 出场人物
- 关键事件
- 重要场景
- 伏笔埋设/呼应

【章节正文】
{content[:5000]}
"""
        messages = [
            ChatMessage("system", "你是章节摘要生成器，简洁准确。"),
            ChatMessage("user", prompt),
        ]
        return self.llm.chat(messages, tier="lightweight",
                           module="memory",
                           temperature=0.3, max_tokens=400)

    def _auto_promote_to_l2(self, project_id: int, chapter_no: int,
                          content: str, summary: str) -> None:
        """自动将重要事件升级为 L2 中期记忆"""
        # 检测：是否出现新人物 / 新地点 / 重大事件
        if any(kw in content for kw in ["第一次", "新登场", "突然出现", "意外发现"]):
            self.db.save_memory(
                project_id=project_id,
                layer=LAYER_MID,
                category=CAT_PLOT,
                content=f"【第{chapter_no}章 重要事件】\n{summary}",
                source_chapter=chapter_no,
                importance=0.7,
            )

    # ============ 伏笔自动记录与呼应 ============

    def add_foreshadowing(self, project_id: int, chapter_no: int,
                        description: str,
                        importance: str = "minor",
                        expected_resolve_chapter: int = None,
                        deadline_chapter: int = None) -> int:
        """收录伏笔（v1.1: 含期望呼应章节 + 倒计时）"""
        fid = self.db.add_foreshadowing(
            project_id, chapter_no, description, importance,
            expected_resolve_chapter=expected_resolve_chapter,
            deadline_chapter=deadline_chapter,
        )
        # 同步到 L2 记忆
        self.db.save_memory(
            project_id=project_id,
            layer=LAYER_MID,
            category=CAT_PLOT,
            content=f"【伏笔】第{chapter_no}章埋设：{description}",
            source_chapter=chapter_no,
            importance=0.8 if importance == "critical" else 0.6,
        )
        self.db.log_event(project_id, "foreshadowing_added", {
            "chapter_no": chapter_no,
            "description": description[:200],
            "importance": importance,
            "deadline_chapter": deadline_chapter,
        })
        return fid

    def resolve_foreshadowing(self, project_id: int, fid: int,
                             chapter_no: int) -> None:
        """标记伏笔已呼应"""
        self.db.resolve_foreshadowing(project_id, fid, chapter_no)
        self.db.log_event(project_id, "foreshadowing_resolved", {
            "fid": fid,
            "chapter_no": chapter_no,
        })

    def list_foreshadowings(self, project_id: int,
                           status: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.db.list_foreshadowings(project_id, status)

    def auto_detect_foreshadowing(self, project_id: int, chapter_no: int,
                                  content: str) -> List[dict]:
        """用 LLM 自动检测本章是否埋设/呼应了伏笔"""
        # 取旧伏笔列表
        open_fs = self.db.list_foreshadowings(project_id, status="open")
        open_list = "\n".join(
            f"- [{f['id']}] 第{f['chapter_no_planted']}章：{f['description'][:100]}"
            for f in open_fs
        )
        prompt = f"""请检查以下章节正文：
1. 是否埋设了新伏笔？
2. 是否呼应了已有伏笔？

【已有未呼应伏笔】
{open_list or "（无）"}

【章节正文】
{content[:5000]}

输出 JSON：
{{
  "new_foreshadowings": [
    {{"description": "新伏笔描述", "importance": "minor|major|critical"}}
  ],
  "resolved_foreshadowing_ids": [1, 3, 5]
}}
"""
        messages = [
            ChatMessage("system", "你是伏笔检测器，输出纯 JSON。"),
            ChatMessage("user", prompt),
        ]
        try:
            import json
            result = self.llm.chat(messages, tier="lightweight",
                                  module="memory",
                                  temperature=0.2, max_tokens=400)
            # 提取 JSON
            start = result.find("{")
            end = result.rfind("}")
            if start >= 0 and end > start:
                data = json.loads(result[start:end + 1])
                # 自动收录新伏笔
                for nf in data.get("new_foreshadowings", []):
                    self.add_foreshadowing(
                        project_id, chapter_no,
                        nf.get("description", ""),
                        nf.get("importance", "minor"),
                    )
                # 自动标记已呼应
                for fid in data.get("resolved_foreshadowing_ids", []):
                    self.resolve_foreshadowing(project_id, fid, chapter_no)
                return data
        except Exception as e:
            logger.warning(f"伏笔自动检测失败: {e}")
        return {"new_foreshadowings": [], "resolved_foreshadowing_ids": []}

    # ============ 检索与构建上下文 ============

    def retrieve_relevant_memory(self, project_id: int, chapter_no: int,
                                chapter_outline: str = "") -> str:
        """检索与当前章节相关的记忆，构建 prompt 摘要"""
        parts = []
        # L3 世界观（取摘要）
        world = self.get_worldview(project_id)
        if world:
            parts.append(f"【世界观摘要】\n{world[:1000]}")
        # L3 人物档案
        characters = self.db.list_characters(project_id)
        if characters:
            char_lines = []
            for ch in characters[:8]:  # 最多 8 个
                char_lines.append(
                    f"- {ch['name']}（{ch.get('role', '配角')}）："
                    f"{(ch.get('personality', '') or '')[:40]}"
                )
            parts.append("【主要人物】\n" + "\n".join(char_lines))
        # L2 近期剧情（取最近 5 条）
        mid_mems = self.db.list_memories(project_id, LAYER_MID, CAT_PLOT)[:5]
        if mid_mems:
            mid_lines = [m["content"][:200] for m in mid_mems]
            parts.append("【近期剧情】\n" + "\n".join(mid_lines))
        # L1 短期记忆（最近 3 章）
        short_mems = self.db.list_memories(project_id, LAYER_SHORT, CAT_PLOT)[:3]
        if short_mems:
            short_lines = [m["content"][:300] for m in short_mems]
            parts.append("【近期章节】\n" + "\n".join(short_lines))
        # 未呼应伏笔（取 critical 的）
        open_fs = self.db.list_foreshadowings(project_id, status="open")
        critical_fs = [f for f in open_fs if f.get("importance") == "critical"][:5]
        if critical_fs:
            fs_lines = [
                f"- 第{f['chapter_no_planted']}章埋设：{f['description'][:80]}"
                for f in critical_fs
            ]
            parts.append("【待呼应伏笔】\n" + "\n".join(fs_lines))
        return "\n\n".join(parts)

    def build_context_summary(self, project_id: int) -> str:
        """构建完整的上下文摘要（用于评审时传入）"""
        return self.retrieve_relevant_memory(project_id, 0)

    # ============ 数据维护 ============

    def archive_old(self, project_id: int, before_chapter: int) -> int:
        """归档旧短期记忆，防止数据冗余卡顿（说明书 5.4）"""
        return self.db.archive_old_memories(project_id, before_chapter)

    def list_all_memories(self, project_id: int,
                         layer: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.db.list_memories(project_id, layer)
