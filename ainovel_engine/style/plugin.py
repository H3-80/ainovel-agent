"""
文风复刻 & 去 AI 化插件 - 说明书 3.2.1
对应 novel-harness 仓库（CC BY-NC-SA 4.0，仅参考结构不抄代码）
功能：
1. 范文 RAG 知识库（批量导入 + 特征提取）
2. 实时文风匹配创作（生成正文前检索范文风格特征）
3. AI 痕迹专项优化（去 AI 化后处理）
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..data import Database
from ..llm import ChatMessage, LLMRouter

logger = logging.getLogger(__name__)


# AI 写作常见模板化句式（用于去 AI 化后处理）
AI_PATTERNS = [
    # v1.9: 强制清理破折号和省略号（用户明确要求）
    (r"——", "替换为逗号或句号"),
    (r"──", "替换为逗号或句号"),
    (r"……", "替换为句号"),
    (r"\.\.\.\.\.\.", "替换为句号"),
    (r"\.\.\.", "替换为句号"),
    # 排比套话
    (r"不是.{1,30}?而是.{1,30}?，不是.{1,30}?而是.{1,30}?", "改写为更自然的句式"),
    (r"既.{1,15}?又.{1,15}?，既.{1,15}?又.{1,15}?", "简化为单句"),
    (r"从.{1,15}?到.{1,15}?，从.{1,15}?到.{1,15}?", "避免双排比"),
    # 总结性套话
    (r"总而言之[，,]?", "删去或改写"),
    (r"综上所述[，,]?", "删去或改写"),
    (r"换言之[，,]?", "改写为更自然的转折"),
    # 模板化转折
    (r"然而[，,]?\s*就在这时", "改用更自然的过渡"),
    (r"不仅.{1,30}?而且.{1,30}?", "拆分为两句"),
    # AI 偏好的"显然""不可否认"
    (r"显然[，,]?", "删除"),
    (r"不可否认[，,]?", "删除或改写"),
    (r"毋庸置疑[，,]?", "删除或改写"),
    # 比喻套路
    (r"宛如.{1,20}?般的.{1,20}", "替换为更具体的描写"),
    (r"仿佛.{1,20}?似的.{1,20}", "替换为更具体的描写"),
]

# AI 写作常见的"逻辑填空"过渡词
AI_TRANSITION_PHRASES = [
    "首先，", "其次，", "最后，", "第一，", "第二，",
    "一方面，", "另一方面，",
    "综上所述，", "总而言之，", "换言之，",
    "值得注意的是，", "需要指出的是，",
    "在某种程度上，", "从某种意义上说，",
]


@dataclass
class StyleFeatures:
    """范文文风特征"""
    sample_id: int
    avg_sentence_length: float = 0.0  # 平均句长（字）
    avg_paragraph_length: float = 0.0  # 平均段长
    dialogue_ratio: float = 0.0  # 对话占比
    description_ratio: float = 0.0  # 描写占比
    monologue_ratio: float = 0.0  # 独白占比
    common_words: List[str] = field(default_factory=list)  # 高频词
    common_phrases: List[str] = field(default_factory=list)  # 高频短语
    sentence_patterns: List[str] = field(default_factory=list)  # 句式样本
    punctuation_habits: Dict[str, int] = field(default_factory=dict)
    raw_summary: str = ""  # LLM 总结的文风描述

    def to_prompt_str(self) -> str:
        if not self.raw_summary:
            return ""
        return self.raw_summary

    def to_dict_safe(self) -> dict:
        """v1.4: 转为可序列化的 dict"""
        return {
            "avg_sentence_length": self.avg_sentence_length,
            "avg_paragraph_length": self.avg_paragraph_length,
            "dialogue_ratio": self.dialogue_ratio,
            "description_ratio": self.description_ratio,
            "monologue_ratio": self.monologue_ratio,
            "common_words": self.common_words,
            "common_phrases": self.common_phrases,
            "sentence_patterns": self.sentence_patterns,
            "punctuation_habits": self.punctuation_habits,
            "raw_summary": self.raw_summary,
        }


class StylePlugin:
    """
    文风复刻 & 去 AI 化插件（说明书 3.2.1）
    - import_corpus: 批量导入范文
    - extract_features: 提取文风特征
    - retrieve_style_features: 检索匹配风格的 prompt 片段
    - de_ai_post_process: 去 AI 化后处理
    """

    def __init__(self, db: Database, llm: LLMRouter):
        self.db = db
        self.llm = llm
        self._feature_cache: Dict[int, StyleFeatures] = {}

    # ============ 范文导入（v1.5: 极简上传 + 自动识别） ============

    def import_corpus(self, name: str, content: str,
                    genre: str = "", genres: list = None,
                    author: str = "",
                    project_id: Optional[int] = None,  # 兼容旧调用，忽略
                    extract_all: bool = True) -> int:
        """
        导入一篇范文（全局共享）
        v1.5: 用户只需上传文件 + 名称，其余（题材/作者/6类特征）全部由 LLM 自动识别
        - extract_all=True: 一次性识别题材+作者+6类特征（推荐，1 次 LLM 调用）
        - extract_all=False: 仅做规则级文笔统计（无 LLM）
        """
        # 先用文件名作为默认 name
        if not name:
            name = "未命名范文"

        # v1.5: 不再要求传 genres/author，先用占位保存
        ref_id = self.db.save_reference(
            name=name, content=content,
            genre=genre or "",
            genres=genres or [],
            author=author or "",
        )

        if extract_all:
            # 一次性识别题材/作者 + 提取 6 类特征
            features = self.extract_all_features(content)
            # 把识别到的 genres/author 写回数据库
            identified_genres = features.pop("identified_genres", [])
            identified_author = features.pop("identified_author", "")
            identified_summary = features.pop("identified_summary", "")
            if identified_genres or identified_author:
                with self.db._conn() as conn:
                    conn.execute(
                        "UPDATE reference_corpus SET genres = ?, author = ?, genre = ? "
                        "WHERE id = ?",
                        (json.dumps(identified_genres, ensure_ascii=False) if isinstance(identified_genres, list) else identified_genres,
                         identified_author,
                         identified_genres[0] if identified_genres else "",
                         ref_id),
                    )
        else:
            # 仅规则级文笔统计
            style_obj = self.extract_features(content)
            features = {"style_features": style_obj.to_dict_safe()}
        # 写回特征
        self.db.update_reference_features(ref_id, **features)
        logger.info(
            f"范文已导入: {name} (id={ref_id}, 长度={len(content)}, "
            f"特征数={len(features)})"
        )
        return ref_id

    def import_corpus_batch(self, files: list,
                            extract_all: bool = True) -> list:
        """
        v1.5: 批量上传范文
        files: [(name, content), ...] 或 [Path, ...]
        返回: [(ref_id, name, identified_genres), ...]
        """
        results = []
        for f in files:
            if isinstance(f, (str, Path)):
                path = Path(f)
                name = path.stem
                try:
                    content = path.read_text(encoding="utf-8")
                except Exception as e:
                    logger.warning(f"读取 {path} 失败: {e}")
                    continue
            elif isinstance(f, tuple) and len(f) == 2:
                name, content = f
            else:
                continue
            ref_id = self.import_corpus(name=name, content=content,
                                        extract_all=extract_all)
            # 获取识别结果
            ref = self.db.get_reference(ref_id)
            results.append({
                "ref_id": ref_id,
                "name": name,
                "genres": ref.get("genres", []) if ref else [],
                "author": ref.get("author", "") if ref else "",
            })
        return results

    def reidentify_corpus(self, ref_id: int) -> bool:
        """
        v1.6: 对已上传但未识别的范文重新识别题材/作者
        返回是否识别成功
        """
        ref = self.db.get_reference(ref_id)
        if not ref:
            return False
        content = ref.get("content", "")
        if not content:
            return False
        # 调用 extract_all_features 重新识别
        features = self.extract_all_features(content)
        identified_genres = features.pop("identified_genres", [])
        identified_author = features.pop("identified_author", "")
        # 写回
        if identified_genres or identified_author:
            with self.db._conn() as conn:
                conn.execute(
                    "UPDATE reference_corpus SET genres = ?, author = ?, genre = ? "
                    "WHERE id = ?",
                    (json.dumps(identified_genres, ensure_ascii=False),
                     identified_author,
                     identified_genres[0] if identified_genres else "",
                     ref_id),
                )
        # 同时更新特征
        self.db.update_reference_features(ref_id, **features)
        return bool(identified_genres or identified_author)

    def check_unidentified_corpus(self) -> list:
        """
        v1.6: 检查所有范文中哪些未识别题材/作者
        返回未识别的 ref_id 列表
        """
        refs = self.db.list_references()
        unidentified = []
        for r in refs:
            ref = self.db.get_reference(r["id"])
            if not ref:
                continue
            genres = ref.get("genres", [])
            if isinstance(genres, str):
                try:
                    genres = json.loads(genres)
                except Exception:
                    genres = [genres] if genres else []
            author = ref.get("author", "")
            if not genres and not author:
                unidentified.append(r["id"])
        return unidentified

    def reidentify_all_unidentified(self) -> dict:
        """
        v1.6: 批量重新识别所有未识别的范文
        返回 {success: int, failed: int, details: [...]}
        """
        unidentified = self.check_unidentified_corpus()
        success = 0
        failed = 0
        details = []
        for ref_id in unidentified:
            ok = self.reidentify_corpus(ref_id)
            ref = self.db.get_reference(ref_id)
            name = ref.get("name", "") if ref else ""
            if ok:
                success += 1
                details.append({
                    "ref_id": ref_id, "name": name,
                    "status": "success",
                    "genres": ref.get("genres", []) if ref else [],
                    "author": ref.get("author", "") if ref else "",
                })
            else:
                failed += 1
                details.append({
                    "ref_id": ref_id, "name": name,
                    "status": "failed",
                })
        return {"success": success, "failed": failed,
                "total": len(unidentified), "details": details}

    def list_corpus(self, project_id: Optional[int] = None,
                   include_global: bool = True) -> List[Dict[str, Any]]:
        """v1.5: 所有范文全局共享，列出全部"""
        return self.db.list_references()

    def delete_corpus(self, ref_id: int) -> bool:
        """删除范文"""
        return self.db.delete_reference(ref_id)

    def get_focused_references(self, project_id: int) -> list:
        """获取项目重点关注的范文 ID"""
        return self.db.get_focused_references(project_id)

    def set_focused_references(self, project_id: int, ref_ids: list) -> None:
        """设置项目重点关注的范文"""
        self.db.set_focused_references(project_id, ref_ids)

    # ============ 特征提取 ============

    def extract_features(self, content: str) -> StyleFeatures:
        """提取一篇文本的文风特征"""
        features = StyleFeatures(sample_id=0)

        # 1. 句长统计
        sentences = re.split(r"[。！？!?…]", content)
        sentences = [s.strip() for s in sentences if s.strip()]
        if sentences:
            features.avg_sentence_length = sum(len(s) for s in sentences) / len(sentences)

        # 2. 段长统计
        paragraphs = [p.strip() for p in content.split("\n") if p.strip()]
        if paragraphs:
            features.avg_paragraph_length = sum(len(p) for p in paragraphs) / len(paragraphs)

        # 3. 对话 / 描写 / 独白占比
        dialogue_chars = sum(len(m) for m in re.findall(r"[\"\"].*?[\"\"]", content))
        total = len(content) or 1
        features.dialogue_ratio = dialogue_chars / total
        features.monologue_ratio = 1 - features.dialogue_ratio - 0.1  # 粗估
        features.description_ratio = 1 - features.dialogue_ratio - features.monologue_ratio

        # 4. 高频词（去除停用词）
        words = re.findall(r"[\u4e00-\u9fff]{2,4}", content)
        word_freq: Dict[str, int] = {}
        for w in words:
            word_freq[w] = word_freq.get(w, 0) + 1
        # 过滤停用词
        stop_words = {"他们", "我们", "一个", "什么", "的话", "这样", "那样",
                     "因为", "所以", "但是", "虽然", "尽管", "然而", "于是",
                     "可是", "不过", "之后", "之前", "现在", "可能", "应该",
                     "可以", "已经", "正在", "一直", "一定", "一种", "这种",
                     "那种", "这里", "那里", "其中", "其他", "有些", "有些"}
        sorted_words = sorted(
            [(w, c) for w, c in word_freq.items() if w not in stop_words and c >= 3],
            key=lambda x: -x[1],
        )[:30]
        features.common_words = [w for w, _ in sorted_words]

        # 5. 标点习惯
        features.punctuation_habits = {
            "省略号": content.count("…") + content.count("..."),
            "破折号": content.count("——") + content.count("--"),
            "感叹号": content.count("！") + content.count("!"),
            "问号": content.count("？") + content.count("?"),
            "引号对": content.count("「") + content.count("「"),
        }

        # 6. 句式样本（取前 5 句作为代表）
        features.sentence_patterns = sentences[:5]

        # 7. LLM 总结文风（重活走 heavy 模型）
        try:
            summary = self._llm_summarize_style(content[:3000])
            features.raw_summary = summary
        except Exception as e:
            logger.warning(f"LLM 文风总结失败: {e}")
            features.raw_summary = self._rule_based_summary(features)

        return features

    def _llm_summarize_style(self, text: str) -> str:
        """用 LLM 总结一段范文的文风特征"""
        prompt = f"""请基于以下范文片段，总结作者的文风特征。请输出 5-8 条简明特征，便于后续指导 AI 写作。

【范文片段】
{text}

输出格式：
- 句式：xxx
- 用词：xxx
- 节奏：xxx
- 修辞：xxx
- 视角：xxx
- 情感：xxx
- 标点：xxx
- 其他：xxx
"""
        messages = [
            ChatMessage("system", "你是一位资深文学评论家，擅长文风分析。"),
            ChatMessage("user", prompt),
        ]
        return self.llm.chat(messages, tier="heavy", module="style",
                           temperature=0.4, max_tokens=800)

    def _rule_based_summary(self, features: StyleFeatures) -> str:
        """规则兜底的文风总结（无 LLM 时）"""
        return (
            f"- 句式：平均句长 {features.avg_sentence_length:.0f} 字\n"
            f"- 段落：平均段长 {features.avg_paragraph_length:.0f} 字\n"
            f"- 对话占比：{features.dialogue_ratio * 100:.0f}%\n"
            f"- 高频词：{'、'.join(features.common_words[:15])}\n"
            f"- 标点习惯：{features.punctuation_habits}"
        )

    # ============ 文风匹配检索 ============

    def extract_all_features(self, content: str, genres: list = None) -> dict:
        """
        v1.5: 一次性识别题材/作者 + 提取 6 类特征（token 优化 - 只调用 1 次 LLM）
        - 自动识别题材（identified_genres）
        - 自动识别作者风格（identified_author）
        - 自动生成范文摘要（identified_summary）
        - 提取 6 类特征：文笔文风/人设/起名/大纲/伏笔/思维导图

        Returns: dict 含 6 个特征字段 + 3 个识别字段
        """
        # 1. 文笔文风（规则 + LLM 总结）
        style_features_obj = self.extract_features(content)
        style_features = style_features_obj.to_dict_safe()

        # 2. 一次性 LLM 识别题材/作者 + 提取 5 类特征（节省 token）
        snippet = content[:3000]  # 限制长度节省 token
        prompt = f"""请基于以下范文片段，自动识别作品的题材和作者风格，并提取 5 类创作特征。

【范文片段】
{snippet}

请严格按以下 JSON 格式输出（不要 markdown 标记）：
{{
  "identified_genres": ["题材1", "题材2", "题材3"],
  "identified_author": "作者风格描述（如：网文老手/新手/文笔细腻型等）",
  "identified_summary": "100 字以内的范文内容摘要",
  "character_features": {{
    "protagonist_archetype": "主角原型（如：废柴逆袭/天才转世/穿越者）",
    "personality_traits": ["性格特征1", "性格特征2"],
    "character_relationships": "人物关系模式",
    "character_growth": "角色成长路径"
  }},
  "naming_features": {{
    "name_style": "起名风格（如：古风/现代/二次元/英文化）",
    "name_patterns": ["名字示例1", "名字示例2", "名字示例3"],
    "naming_conventions": "起名规律（如：双字名/三字名/带字辈）"
  }},
  "outline_features": {{
    "structure_type": "结构类型（如：线性推进/多线交织/倒叙插叙）",
    "pacing": "节奏特点",
    "climax_pattern": "高潮模式",
    "chapter_hook_style": "章末钩子风格"
  }},
  "foreshadowing_features": {{
    "foreshadowing_density": "伏笔密度（高/中/低）",
    "foreshadowing_types": ["伏笔类型1", "伏笔类型2"],
    "resolution_pattern": "呼应方式"
  }},
  "mindmap_features": {{
    "main_themes": ["核心主题1", "核心主题2"],
    "key_events": ["关键事件1", "关键事件2"],
    "world_structure": "世界观结构",
    "power_system": "力量体系（如有）"
  }}
}}

题材识别参考（可多选，最多 5 个）：
仙侠/玄幻/武侠/都市/言情/悬疑/治愈/科幻/历史/军事/游戏/奇幻/恐怖/轻小说/二次元/
青春/职场/无限流/穿越/重生/系统/星际/末世/纯爱/双洁/冰山/豪门/衍生/直播/求生/
公路/基建/群像/独狼/反派/学霸/女扮男装/娱乐圈/现代/古代/宫斗/皇宫/校园/商战/HE/BE/OE

如果某类特征在范文中不明显，对应字段填空字符串或空数组。
"""
        messages = [
            ChatMessage("system",
                       "你是资深网文分析专家，擅长从范文中自动识别题材/作者风格并提取创作特征。"
                       "严格按 JSON 输出，不要任何额外说明。"),
            ChatMessage("user", prompt),
        ]
        try:
            raw = self.llm.chat(messages, tier="heavy", module="style",
                              max_tokens=2000, temperature=0.3)
            # 解析 JSON
            import re
            text = raw.strip()
            if text.startswith("```"):
                text = re.sub(r"^```(?:json)?\s*", "", text)
                text = re.sub(r"\s*```$", "", text)
            start = text.find("{")
            end = text.rfind("}")
            if start >= 0 and end > start:
                text = text[start:end + 1]
            data = json.loads(text)
            return {
                "style_features": style_features,
                "identified_genres": data.get("identified_genres", []),
                "identified_author": data.get("identified_author", ""),
                "identified_summary": data.get("identified_summary", ""),
                "character_features": data.get("character_features", {}),
                "naming_features": data.get("naming_features", {}),
                "outline_features": data.get("outline_features", {}),
                "foreshadowing_features": data.get("foreshadowing_features", {}),
                "mindmap_features": data.get("mindmap_features", {}),
            }
        except Exception as e:
            logger.warning(f"LLM 多特征提取失败: {e}")
            # 兜底：只返回文笔文风 + 空识别结果
            return {
                "style_features": style_features,
                "identified_genres": genres or [],
                "identified_author": "",
                "identified_summary": "",
                "character_features": {},
                "naming_features": {},
                "outline_features": {},
                "foreshadowing_features": {},
                "mindmap_features": {},
            }

    def retrieve_style_features(self, genre: str = "",
                               genres: list = None,
                               project_id: Optional[int] = None) -> str:
        """
        v1.4: 检索匹配风格的 prompt 片段（用于正文生成时注入）
        - 优先项目重点关注范文
        - 其次全局范文（按题材匹配）
        - 优先用户写作指纹
        - 所有特征从 DB 缓存读取（零 token 消耗）
        """
        parts = []

        # v1.1: 优先用用户写作指纹
        if project_id:
            try:
                fp_features = self._get_user_fingerprint_features(project_id)
                if fp_features:
                    parts.append("【用户写作指纹（基于历史手改 diff）】")
                    parts.append(fp_features)
            except Exception as e:
                logger.debug(f"获取用户指纹失败: {e}")

        # v1.4: 范文检索（优先重点关注，其次全局匹配题材）
        refs = self.db.list_references()
        if refs:
            focused_ids = set()
            if project_id:
                focused_ids = set(self.db.get_focused_references(project_id))
            # 优先重点关注
            focused_refs = [r for r in refs if r["id"] in focused_ids]
            other_refs = [r for r in refs if r["id"] not in focused_ids]
            # 在 other 中按题材匹配
            if genres:
                matched = [r for r in other_refs
                          if any(g in (r.get("genres") or [r.get("genre")])
                                for g in genres)]
            else:
                matched = other_refs
            # 取前 3 个重点关注 + 前 2 个全局匹配
            selected = focused_refs[:3] + matched[:2]
            summaries = []
            for ref in selected:
                full = self.db.get_reference(ref["id"])
                if not full:
                    continue
                focus_label = "重点关注" if ref["id"] in focused_ids else "全局参考"
                # 文笔文风
                style = full.get("style_features", {})
                if style.get("raw_summary"):
                    summaries.append(
                        f"【{focus_label}：{ref['name']} - 文笔】\n"
                        f"{style['raw_summary']}"
                    )
                # 人设特征
                char = full.get("character_features", {})
                if char.get("protagonist_archetype"):
                    summaries.append(
                        f"【{focus_label}：{ref['name']} - 人设】\n"
                        f"主角原型：{char['protagonist_archetype']}；"
                        f"性格：{', '.join(char.get('personality_traits', []))}"
                    )
                # 起名风格
                naming = full.get("naming_features", {})
                if naming.get("name_style"):
                    summaries.append(
                        f"【{focus_label}：{ref['name']} - 起名】\n"
                        f"风格：{naming['name_style']}；"
                        f"示例：{', '.join(naming.get('name_patterns', [])[:3])}"
                    )
            if summaries:
                parts.append("\n\n".join(summaries))

        return "\n\n".join(parts) if parts else ""

    def _get_user_fingerprint_features(self, project_id: int) -> str:
        """v1.1: 获取用户的写作指纹特征（基于历史 diff 学习）"""
        try:
            unlearned = self.db.list_unlearned_fingerprints(project_id, limit=5)
            if not unlearned:
                return ""
            summaries = []
            for fp in unlearned[:3]:
                if fp.get("diff_summary"):
                    summaries.append(fp["diff_summary"])
            return "\n---\n".join(summaries)
        except Exception:
            return ""

    # ============ v1.1: 写作指纹增量学习 ============

    def learn_from_user_edit(self, project_id: int, chapter_no: int,
                            original_text: str, revised_text: str) -> int:
        """
        v1.1: 用户在 WebUI 编辑正文后调用，记录 diff 用于增量学习
        - 自动用 LLM 总结修改模式
        - 后续正文生成会自动注入这些"用户修改习惯"
        """
        if original_text == revised_text:
            return 0  # 无修改

        # 用 LLM 总结修改模式
        try:
            diff_summary = self._llm_summarize_diff(
                original_text, revised_text,
            )
        except Exception as e:
            logger.warning(f"diff 总结失败: {e}")
            diff_summary = "用户修改了部分内容（自动总结失败）"

        # 保存到 style_fingerprints 表
        try:
            fp_id = self.db.save_style_fingerprint(
                project_id=project_id,
                chapter_no=chapter_no,
                original_text=original_text,
                revised_text=revised_text,
                diff_summary=diff_summary,
                fingerprint_data={"timestamp": __import__("time").time()},
            )
            # 自动标记为已学入
            self.db.mark_fingerprint_learned(fp_id)
            logger.info(
                f"✓ 写作指纹增量学习：项目 {project_id} 第 {chapter_no} 章 "
                f"(fp_id={fp_id})"
            )
            return fp_id
        except Exception as e:
            logger.warning(f"保存写作指纹失败: {e}")
            return 0

    def _llm_summarize_diff(self, original: str, revised: str) -> str:
        """v1.1: 用 LLM 总结用户修改的模式"""
        # 取差异最大的部分（简化：取前 2000 字）
        orig_snippet = original[:2000]
        rev_snippet = revised[:2000]
        prompt = f"""请对比用户对 AI 生成内容的修改，总结用户的写作偏好（5 条以内）。

【AI 原文】
{orig_snippet}

【用户修改后】
{rev_snippet}

请总结用户在以下方面的修改习惯：
- 句式调整（如：用户偏好长句改短句？）
- 用词偏好（如：用户偏好哪些词？避免哪些词？）
- 描写详略（如：用户偏好增加/删除哪些描写？）
- 对话风格（如：对话更简洁/更详细？）
- 节奏调整（如：用户偏好加快/放慢节奏？）

只输出实际有差异的条目，每条一行，开头用"-"。
"""
        messages = [
            ChatMessage("system", "你是写作风格分析专家，简洁输出。"),
            ChatMessage("user", prompt),
        ]
        return self.llm.chat(messages, tier="lightweight",
                          module="style", temperature=0.3,
                          max_tokens=400)

    def list_fingerprints(self, project_id: int) -> List[Dict[str, Any]]:
        """v1.1: 列出项目的写作指纹历史"""
        return self.db.list_fingerprints(project_id)

    # ============ 去 AI 化后处理 ============

    def de_ai_post_process(self, content: str,
                          intensity: float = 0.7) -> str:
        """
        AI 痕迹专项优化（说明书 3.2.1 第 3 条）
        v1.9: 强制清理破折号和省略号
        intensity: 0-1，0 表示不处理，1 表示彻底改写
        """
        if intensity < 0.1 or not content:
            return content

        # v1.9: 强制清理破折号和省略号（不管 intensity）
        cleaned = content
        cleaned = cleaned.replace("——", "，")
        cleaned = cleaned.replace("──", "，")
        cleaned = cleaned.replace("……", "。")
        cleaned = cleaned.replace("...", "。")

        # 1. 规则级：标记并修正模板化句式
        flagged = []
        for pattern, advice in AI_PATTERNS:
            matches = re.findall(pattern, cleaned)
            if matches:
                flagged.append((pattern, advice, len(matches)))

        # 2. 简单替换：去 AI 过渡词
        for phrase in AI_TRANSITION_PHRASES:
            cleaned = cleaned.replace(phrase, "")

        # 3. 若问题较多且 intensity 较高，调 LLM 重写
        if flagged and intensity > 0.5:
            try:
                cleaned = self._llm_de_ai_rewrite(cleaned, flagged, intensity)
            except Exception as e:
                logger.warning(f"LLM 去 AI 化失败，保留规则清理结果: {e}")

        return cleaned

    def _llm_de_ai_rewrite(self, content: str,
                          flagged: list, intensity: float) -> str:
        """用 LLM 重写以消除 AI 痕迹"""
        issues = "\n".join(
            f"- 模式 `{p}`：{a}（出现 {c} 次）"
            for p, a, c in flagged[:8]
        )
        prompt = f"""请重写以下文本，消除 AI 模板感，使其更接近真人写作质感。

【原文】
{content[:6000]}

【检测到的 AI 痕迹】
{issues}

要求：
1. 保持情节、人物、信息完全不变
2. 仅修改有 AI 感的句式和用词
3. 强度：{intensity * 100:.0f}%（越高改写幅度越大）
4. 直接输出修改后的完整正文，不要任何解释
"""
        messages = [
            ChatMessage("system", "你是一位资深文字编辑，擅长去 AI 化。"),
            ChatMessage("user", prompt),
        ]
        return self.llm.chat(messages, tier="heavy", module="style",
                           temperature=0.6, max_tokens=6000)


def _features_to_json(features: StyleFeatures) -> str:
    import json
    return json.dumps({
        "avg_sentence_length": features.avg_sentence_length,
        "avg_paragraph_length": features.avg_paragraph_length,
        "dialogue_ratio": features.dialogue_ratio,
        "description_ratio": features.description_ratio,
        "monologue_ratio": features.monologue_ratio,
        "common_words": features.common_words,
        "common_phrases": features.common_phrases,
        "sentence_patterns": features.sentence_patterns,
        "punctuation_habits": features.punctuation_habits,
        "raw_summary": features.raw_summary,
    }, ensure_ascii=False)
