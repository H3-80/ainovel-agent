"""
七维质量智能评审 + v1.1 章末钩子检测 + 情感曲线 + 评审员 Agent 池
说明书 3.1 第 3 条 + 用户改进 #2/#3/#5/#7/#9
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..llm import ChatMessage, LLMRouter
from .prompts import CHAPTER_WRITE_PROMPT

logger = logging.getLogger(__name__)


SEVEN_DIMENSIONS = [
    ("人设一致性", "character_consistency"),
    ("伏笔呼应", "foreshadowing_resolution"),
    ("剧情逻辑", "plot_logic"),
    ("文笔流畅度", "writing_fluency"),
    ("节奏把控", "pacing"),
    ("世界观统一", "worldview_consistency"),
    ("无重复冗余", "non_redundancy"),
]

# v1.1: 情感曲线的 4 个维度
EMOTION_DIMENSIONS = ["紧张", "舒缓", "沉重", "欢快"]


@dataclass
class ReviewDimension:
    name_zh: str
    name_en: str
    score: float = 0.0  # 0-10
    issues: List[str] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)


@dataclass
class HookReview:
    """v1.1: 章末钩子评审"""
    score: float = 0.0  # 0-10
    has_suspense: bool = False       # 是否有悬念
    has_cliffhanger: bool = False     # 是否有断章
    has_emotion_peak: bool = False    # 是否有情绪爆点
    has_setup_next: bool = False      # 是否承上启下
    issues: List[str] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)
    needs_rewrite: bool = False        # 是否需要重写

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "has_suspense": self.has_suspense,
            "has_cliffhanger": self.has_cliffhanger,
            "has_emotion_peak": self.has_emotion_peak,
            "has_setup_next": self.has_setup_next,
            "issues": self.issues,
            "suggestions": self.suggestions,
            "needs_rewrite": self.needs_rewrite,
        }


@dataclass
class EmotionCurve:
    """v1.1: 章节情感曲线"""
    scores: Dict[str, float] = field(default_factory=lambda: {d: 0.0 for d in EMOTION_DIMENSIONS})
    summary: str = ""

    def to_dict(self) -> dict:
        return {"scores": self.scores, "summary": self.summary}


@dataclass
class ReviewReport:
    project_id: int
    chapter_no: int
    dimensions: List[ReviewDimension] = field(default_factory=list)
    overall_score: float = 0.0
    summary: str = ""
    passed: bool = False
    # v1.1: 新增字段
    hook_review: Optional[HookReview] = None
    emotion_curve: Optional[EmotionCurve] = None
    reviewer_name: str = "default"  # 哪个评审员
    weight: float = 1.0             # 在评审员池中的权重

    def to_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "chapter_no": self.chapter_no,
            "overall_score": self.overall_score,
            "passed": self.passed,
            "summary": self.summary,
            "reviewer_name": self.reviewer_name,
            "weight": self.weight,
            "dimensions": [
                {
                    "name_zh": d.name_zh,
                    "name_en": d.name_en,
                    "score": d.score,
                    "issues": d.issues,
                    "suggestions": d.suggestions,
                }
                for d in self.dimensions
            ],
            "hook_review": self.hook_review.to_dict() if self.hook_review else None,
            "emotion_curve": self.emotion_curve.to_dict() if self.emotion_curve else None,
        }


REVIEW_PROMPT = """你是一位资深网文审稿专家，请从以下七个维度对本章正文进行严格评审：

【作品名】{name}
【题材】{genre}
【章节号】第 {chapter_no} 章
【章节正文】
{chapter_content}

【前置人设/伏笔/世界观摘要】
{context_summary}

七维评审维度：
1. 人设一致性：人物性格、能力、关系、口头禅是否前后一致
2. 伏笔呼应：本章新埋伏笔是否合理；旧伏笔是否被呼应
3. 剧情逻辑：时间线、因果链是否成立
4. 文笔流畅度：句式、用词、节奏是否自然
5. 节奏把控：开篇/中段/高潮/收尾的节奏分配
6. 世界观统一：地名、势力、规则是否一致
7. 无重复冗余：是否有重复描写、啰嗦段落

请严格按以下 JSON 格式输出（不要任何 markdown 代码块标记，直接输出 JSON）：
{{
  "dimensions": [
    {{
      "name": "人设一致性",
      "score": 8.5,
      "issues": ["问题1", "问题2"],
      "suggestions": ["建议1", "建议2"]
    }},
    ...
  ],
  "overall_score": 8.1,
  "summary": "总体评语",
  "passed": true
}}

passed=true 当且仅当 overall_score >= 7.0 且无 critical 级别问题。"""


# v1.1: 章末钩子检测 prompt
HOOK_REVIEW_PROMPT = """你是一位网文留存专家。请评审以下章节末尾 300 字是否有"钩子"——能否吸引读者继续读下一章。

【章节末尾】
{chapter_tail}

请按以下 JSON 格式输出（直接输出 JSON，不要 markdown）：
{{
  "score": 7.5,
  "has_suspense": true,
  "has_cliffhanger": false,
  "has_emotion_peak": true,
  "has_setup_next": true,
  "issues": ["问题描述"],
  "suggestions": ["建议"],
  "needs_rewrite": false
}}

钩子强度评分标准：
- 9-10 分：极强钩子，读者无法停止阅读
- 7-8 分：合格钩子，能吸引读者继续
- 5-6 分：弱钩子，读者可能放弃
- 0-4 分：无钩子，必须重写

needs_rewrite=true 当 score < 6.0"""


# v1.1: 情感曲线分析 prompt
EMOTION_CURVE_PROMPT = """请分析以下章节正文的情感曲线，从四个维度打分（0-10）：

【章节正文】
{chapter_content}

输出 JSON（直接输出，不要 markdown）：
{{
  "scores": {{
    "紧张": 7.5,
    "舒缓": 3.0,
    "沉重": 5.0,
    "欢快": 2.0
  }},
  "summary": "本章情感以紧张为主，伴有少量沉重，无明显舒缓"
}}"""


# v1.1: 评审员 Agent 池 - 4 个视角
REVIEWER_POOL = [
    {
        "name": "保守派",
        "system_prompt": "你是保守派审稿员，专注查逻辑漏洞、人设矛盾、世界观冲突。打分严格，发现一个 critical 问题就直接判不通过。",
        "weight": 1.0,
        "tier": "lightweight",
    },
    {
        "name": "文学派",
        "system_prompt": "你是文学派审稿员，专注文笔流畅度、修辞美感、节奏韵律。对 AI 模板感零容忍。",
        "weight": 1.0,
        "tier": "lightweight",
    },
    {
        "name": "商业派",
        "system_prompt": "你是商业派审稿员，专注读者留存、钩子强度、爆点设计、章节末悬念。站在读者角度评分。",
        "weight": 1.2,  # 商业派权重略高
        "tier": "lightweight",
    },
    {
        "name": "老读者派",
        "system_prompt": "你是已读全文的老读者，专注与前文的一致性、伏笔呼应、人物成长曲线。任何与前面矛盾的细节都要扣分。",
        "weight": 1.1,
        "tier": "lightweight",
    },
]


class SevenDimReviewer:
    """七维质量智能评审 + v1.1 钩子 + 情感曲线 + 评审员池"""

    def __init__(self, llm: Optional[LLMRouter] = None,
                use_reviewer_pool: bool = False):
        self.llm = llm or LLMRouter()
        self.use_reviewer_pool = use_reviewer_pool

    def review(self, project_id: int, chapter_no: int,
              chapter_content: str, context_summary: str = "",
              project_name: str = "未命名", genre: str = "仙侠",
              strictness: float = 0.6) -> ReviewReport:
        """对一章正文进行评审（含七维 + 钩子 + 情感曲线）"""
        # 1. 七维评审（或评审员池）
        if self.use_reviewer_pool:
            report = self._review_with_pool(
                project_id, chapter_no, chapter_content,
                context_summary, project_name, genre, strictness,
            )
        else:
            report = self._review_single(
                project_id, chapter_no, chapter_content,
                context_summary, project_name, genre, strictness,
            )

        # 2. v1.1: 章末钩子检测
        try:
            report.hook_review = self._review_hook(
                project_id, chapter_no, chapter_content,
            )
            # 钩子强度影响 overall_score
            if report.hook_review.score < 6.0:
                report.overall_score = (report.overall_score * 0.7
                                       + report.hook_review.score * 0.3)
                report.passed = report.passed and False  # 钩子不合格也判不通过
        except Exception as e:
            logger.warning(f"章末钩子检测失败: {e}")

        # 3. v1.1: 情感曲线分析
        try:
            report.emotion_curve = self._analyze_emotion(
                project_id, chapter_no, chapter_content,
            )
        except Exception as e:
            logger.warning(f"情感曲线分析失败: {e}")

        return report

    def _review_single(self, project_id: int, chapter_no: int,
                     chapter_content: str, context_summary: str,
                     project_name: str, genre: str,
                     strictness: float) -> ReviewReport:
        prompt = REVIEW_PROMPT.format(
            name=project_name, genre=genre, chapter_no=chapter_no,
            chapter_content=chapter_content[:8000],
            context_summary=context_summary[:2000],
        )
        messages = [
            ChatMessage("system",
                       "你是一位严格的网文审稿专家，输出必须是纯 JSON。"),
            ChatMessage("user", prompt),
        ]
        try:
            raw = self.llm.chat(messages, tier="lightweight",
                              module="review", project_id=project_id,
                              chapter_no=chapter_no, temperature=0.3)
            data = self._extract_json(raw)
            report = self._parse_report(project_id, chapter_no, data, strictness)
        except Exception as e:
            logger.error(f"七维评审失败: {e}")
            report = ReviewReport(
                project_id=project_id, chapter_no=chapter_no,
                dimensions=[
                    ReviewDimension(zh, en, score=6.0,
                                   issues=["评审异常"],
                                   suggestions=["请检查 LLM 配置"])
                    for zh, en in SEVEN_DIMENSIONS
                ],
                overall_score=6.0,
                summary=f"评审异常：{e}",
                passed=False,
            )
        return report

    def _review_with_pool(self, project_id: int, chapter_no: int,
                        chapter_content: str, context_summary: str,
                        project_name: str, genre: str,
                        strictness: float) -> ReviewReport:
        """v1.1: 评审员 Agent 池 - 4 视角加权综合"""
        reports: List[ReviewReport] = []
        for reviewer in REVIEWER_POOL:
            prompt = REVIEW_PROMPT.format(
                name=project_name, genre=genre, chapter_no=chapter_no,
                chapter_content=chapter_content[:6000],  # 池模式缩短
                context_summary=context_summary[:1500],
            )
            messages = [
                ChatMessage("system", reviewer["system_prompt"]),
                ChatMessage("user", prompt + "\n\n请用 JSON 格式输出评审结果。"),
            ]
            try:
                raw = self.llm.chat(
                    messages, tier=reviewer["tier"], module="review",
                    project_id=project_id, chapter_no=chapter_no,
                    temperature=0.3,
                )
                data = self._extract_json(raw)
                r = self._parse_report(project_id, chapter_no, data, strictness)
                r.reviewer_name = reviewer["name"]
                r.weight = reviewer["weight"]
                reports.append(r)
            except Exception as e:
                logger.warning(f"评审员 {reviewer['name']} 失败: {e}")

        if not reports:
            return self._review_single(
                project_id, chapter_no, chapter_content,
                context_summary, project_name, genre, strictness,
            )

        # 加权综合
        total_weight = sum(r.weight for r in reports)
        weighted_score = sum(r.overall_score * r.weight for r in reports) / total_weight
        # 合并所有 dimensions（取平均分）
        dim_scores: Dict[str, list] = {}
        all_issues: List[str] = []
        all_suggestions: List[str] = []
        for r in reports:
            for d in r.dimensions:
                dim_scores.setdefault(d.name_zh, []).append(d.score)
                all_issues.extend(d.issues)
                all_suggestions.extend(d.suggestions)

        merged_dims: List[ReviewDimension] = []
        for zh, en in SEVEN_DIMENSIONS:
            scores = dim_scores.get(zh, [6.0])
            avg_score = sum(scores) / len(scores)
            merged_dims.append(ReviewDimension(
                name_zh=zh, name_en=en, score=avg_score,
                issues=list(set(all_issues))[:5],
                suggestions=list(set(all_suggestions))[:5],
            ))

        threshold = max(5.5, 8.5 - strictness * 2)
        passed = weighted_score >= threshold
        summary = f"评审员池综合（{len(reports)} 视角加权）：" + "；".join(
            f"{r.reviewer_name}={r.overall_score:.1f}" for r in reports
        )

        return ReviewReport(
            project_id=project_id, chapter_no=chapter_no,
            dimensions=merged_dims, overall_score=weighted_score,
            summary=summary, passed=passed,
            reviewer_name="pool",
        )

    def _review_hook(self, project_id: int, chapter_no: int,
                    chapter_content: str) -> HookReview:
        """v1.1: 章末钩子检测"""
        tail = chapter_content[-500:] if len(chapter_content) > 500 else chapter_content
        prompt = HOOK_REVIEW_PROMPT.format(chapter_tail=tail)
        messages = [
            ChatMessage("system", "你是网文留存专家，输出纯 JSON。"),
            ChatMessage("user", prompt),
        ]
        raw = self.llm.chat(messages, tier="lightweight",
                         module="review", project_id=project_id,
                         chapter_no=chapter_no, temperature=0.2)
        data = self._extract_json(raw)
        return HookReview(
            score=float(data.get("score", 0)),
            has_suspense=bool(data.get("has_suspense", False)),
            has_cliffhanger=bool(data.get("has_cliffhanger", False)),
            has_emotion_peak=bool(data.get("has_emotion_peak", False)),
            has_setup_next=bool(data.get("has_setup_next", False)),
            issues=data.get("issues", []),
            suggestions=data.get("suggestions", []),
            needs_rewrite=bool(data.get("needs_rewrite", False)),
        )

    def _analyze_emotion(self, project_id: int, chapter_no: int,
                       chapter_content: str) -> EmotionCurve:
        """v1.1: 情感曲线分析"""
        prompt = EMOTION_CURVE_PROMPT.format(
            chapter_content=chapter_content[:4000],
        )
        messages = [
            ChatMessage("system", "你是情感分析专家，输出纯 JSON。"),
            ChatMessage("user", prompt),
        ]
        raw = self.llm.chat(messages, tier="lightweight",
                         module="review", project_id=project_id,
                         chapter_no=chapter_no, temperature=0.3)
        data = self._extract_json(raw)
        scores = data.get("scores", {})
        # 补全缺失维度
        for dim in EMOTION_DIMENSIONS:
            if dim not in scores:
                scores[dim] = 0.0
        return EmotionCurve(
            scores={k: float(v) for k, v in scores.items()},
            summary=data.get("summary", ""),
        )

    @staticmethod
    def _extract_json(text: str) -> dict:
        text = text.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```$", "", text)
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            text = re.sub(r",\s*}", "}", text)
            text = re.sub(r",\s*]", "]", text)
            return json.loads(text)

    @staticmethod
    def _parse_report(project_id: int, chapter_no: int,
                     data: dict, strictness: float) -> ReviewReport:
        dims_data = data.get("dimensions", [])
        dims: List[ReviewDimension] = []
        for d in dims_data:
            zh = d.get("name", "")
            en = next((en for zh_, en in SEVEN_DIMENSIONS if zh_ == zh), "unknown")
            dims.append(ReviewDimension(
                name_zh=zh,
                name_en=en,
                score=float(d.get("score", 0)),
                issues=d.get("issues", []),
                suggestions=d.get("suggestions", []),
            ))

        existing_zh = {d.name_zh for d in dims}
        for zh, en in SEVEN_DIMENSIONS:
            if zh not in existing_zh:
                dims.append(ReviewDimension(zh, en, score=6.0,
                                           issues=["未评审"],
                                           suggestions=[]))

        overall = float(data.get("overall_score", 0))
        if overall == 0:
            overall = sum(d.score for d in dims) / len(dims) if dims else 0

        threshold = max(5.5, 8.5 - strictness * 2)
        passed = bool(data.get("passed", overall >= threshold))

        return ReviewReport(
            project_id=project_id, chapter_no=chapter_no,
            dimensions=dims, overall_score=overall,
            summary=data.get("summary", ""), passed=passed,
        )
