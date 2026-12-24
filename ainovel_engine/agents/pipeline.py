"""
多智能体流水线插件 - 说明书 3.2.2
对应 Mo-Shen 墨神仓库（MIT，可克隆），自研 HITL 审核门

7 个专项 Agent：
1. 大纲师（OutlineAgent）
2. 细纲师（DetailOutlineAgent）
3. 正文写手（WriterAgent）
4. 纠错员（ProofreaderAgent）
5. 润色师（PolisherAgent）
6. 记忆校验员（MemoryValidatorAgent）
7. 排版员（FormatterAgent）

三档工作流：
- auto: 全自动 AI 创作（7 Agent 自动接力，无 HITL）
- semi: 半人工审核（大纲 + 关键剧情转折 2 个 HITL 节点）
- manual: 全手动把控（每步都暂停）
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Callable

from ..data import Database, Step, get_state_pool
from ..llm import ChatMessage, LLMRouter

logger = logging.getLogger(__name__)


class AgentRole(str, Enum):
    OUTLINE = "outline"          # 大纲师
    DETAIL = "detail"            # 细纲师
    WRITER = "writer"            # 正文写手
    PROOFREADER = "proofreader"  # 纠错员
    POLISHER = "polisher"        # 润色师
    MEMORY = "memory"            # 记忆校验员
    FORMATTER = "formatter"      # 排版员


@dataclass
class AgentResult:
    role: AgentRole
    output: str
    metadata: dict = field(default_factory=dict)
    needs_hitl: bool = False


class BaseAgent:
    """Agent 基类"""
    role: AgentRole = AgentRole.WRITER
    tier: str = "heavy"

    def __init__(self, llm: LLMRouter):
        self.llm = llm

    def system_prompt(self) -> str:
        return f"你是 {self.role.value} Agent。"

    def run(self, input_data: dict) -> AgentResult:
        raise NotImplementedError


class OutlineAgent(BaseAgent):
    """大纲师 Agent - 生成大纲"""
    role = AgentRole.OUTLINE
    tier = "heavy"

    def system_prompt(self) -> str:
        return ("你是资深网文大纲架构师，擅长卷弧双层结构、"
                "百万字长篇滚动规划。严格遵循已确认的世界观。")

    def run(self, input_data: dict) -> AgentResult:
        # v1.9: 如果已有已确认的大纲，直接使用，不再重新生成
        existing_outline = input_data.get("outline", "")
        if existing_outline and len(existing_outline) > 100:
            return AgentResult(role=self.role, output=existing_outline,
                          metadata={"volume": input_data.get("volume", 1),
                                   "reused": True})
        genre = input_data.get('genre', '仙侠')
        romance = input_data.get('romance_type', '无情感线')
        worldview = input_data.get('worldview', '')[:1000]
        rules = input_data.get('writing_rules', [])
        rules_text = "\n".join(f"- {r}" for r in rules) if rules else "无"
        prompt = f"""请基于以下信息生成大纲：
【题材】{genre}
【情感线】{romance}
【世界观】{worldview}
【字数目标】{input_data.get('target_words', 1000000)}
【创作节奏】{input_data.get('plot_pace', 'medium')}
【写作限制】
{rules_text}

输出 3-5 卷的卷弧双层大纲，每卷包含 8-15 个关键节点。
"""
        messages = [
            ChatMessage("system", self.system_prompt()),
            ChatMessage("user", prompt),
        ]
        output = self.llm.chat(messages, tier=self.tier,
                              module="agent_pipeline",
                              max_tokens=4000)
        return AgentResult(role=self.role, output=output,
                          metadata={"volume": input_data.get("volume", 1)})


class DetailOutlineAgent(BaseAgent):
    """细纲师 Agent - 生成单章细纲"""
    role = AgentRole.DETAIL
    tier = "heavy"

    def system_prompt(self) -> str:
        return "你是资深网文细纲撰写者，擅长拆解章节节点、埋设伏笔。"

    def run(self, input_data: dict) -> AgentResult:
        prompt = f"""请生成第 {input_data['chapter_no']} 章细纲：
【大纲】{input_data.get('outline', '')[:2000]}
【上一章末尾】{input_data.get('prev_tail', '')[:500]}

输出：主线、情节节点（5-8 个）、伏笔、字数目标。
"""
        messages = [
            ChatMessage("system", self.system_prompt()),
            ChatMessage("user", prompt),
        ]
        output = self.llm.chat(messages, tier=self.tier,
                              module="agent_pipeline",
                              max_tokens=2000)
        return AgentResult(role=self.role, output=output,
                          metadata={"chapter_no": input_data["chapter_no"]})


class WriterAgent(BaseAgent):
    """正文写手 Agent - 创作正文"""
    role = AgentRole.WRITER
    tier = "heavy"

    def system_prompt(self) -> str:
        return ("你是资深网文作家，文笔自然流畅，"
                "避免 AI 模板感，贴合真人写作质感。"
                "严格遵循已确认的世界观和大纲。")

    def run(self, input_data: dict) -> AgentResult:
        # v1.9: 注入写作限制
        rules = input_data.get("writing_rules", [])
        rules_text = ""
        if rules:
            rules_text = "\n【写作限制（必须严格遵守）】\n" + "\n".join(f"- {r}" for r in rules)
        # v1.9: 注入已确认的世界观
        worldview = input_data.get("worldview", "")
        wv_text = ""
        if worldview:
            wv_text = f"\n【已确认的世界观（必须遵循）】\n{worldview[:1500]}\n"
        prompt = f"""请基于以下细纲创作第 {input_data['chapter_no']} 章正文：
{wv_text}
【细纲】{input_data.get('chapter_outline', '')[:2000]}
【前置记忆】{input_data.get('memory_summary', '')[:1500]}
【文风特征】{input_data.get('style_features', '')[:1000]}
【字数目标】{input_data.get('target_words', 3000)}
{rules_text}

直接输出正文，不要任何解释性文字。
"""
        messages = [
            ChatMessage("system", self.system_prompt()),
            ChatMessage("user", prompt),
        ]
        output = self.llm.chat(messages, tier=self.tier,
                              module="agent_pipeline",
                              max_tokens=6000)
        return AgentResult(role=self.role, output=output,
                          metadata={"chapter_no": input_data["chapter_no"],
                                   "word_count": len(output)})


class ProofreaderAgent(BaseAgent):
    """纠错员 Agent - 检查错误"""
    role = AgentRole.PROOFREADER
    tier = "lightweight"

    def system_prompt(self) -> str:
        return "你是文字纠错员，专注于错别字、标点、语法错误。"

    def run(self, input_data: dict) -> AgentResult:
        content = input_data.get("content", "")
        prompt = f"""请检查以下文本的错误（错别字、标点、语法）：
{content[:5000]}

输出格式：
- 错误 1：原文片段 -> 修正
- 错误 2：原文片段 -> 修正
...
如无错误，输出"无错误"。
"""
        messages = [
            ChatMessage("system", self.system_prompt()),
            ChatMessage("user", prompt),
        ]
        output = self.llm.chat(messages, tier=self.tier,
                              module="agent_pipeline",
                              max_tokens=1000)
        return AgentResult(role=self.role, output=output,
                          metadata={"error_count": output.count("->")})


class PolisherAgent(BaseAgent):
    """润色师 Agent - 润色文笔"""
    role = AgentRole.POLISHER
    tier = "heavy"

    def system_prompt(self) -> str:
        return "你是资深文字润色师，擅长优化文笔、消除 AI 痕迹。"

    def run(self, input_data: dict) -> AgentResult:
        content = input_data.get("content", "")
        prompt = f"""请润色以下正文，使其更自然流畅，消除 AI 模板感：

{content[:5000]}

要求：保持情节不变，仅修改文笔。直接输出润色后正文。
"""
        messages = [
            ChatMessage("system", self.system_prompt()),
            ChatMessage("user", prompt),
        ]
        output = self.llm.chat(messages, tier=self.tier,
                              module="style",
                              max_tokens=6000)
        return AgentResult(role=self.role, output=output,
                          metadata={"polished": True})


class MemoryValidatorAgent(BaseAgent):
    """记忆校验员 Agent - 检查人设/伏笔一致性"""
    role = AgentRole.MEMORY
    tier = "lightweight"

    def system_prompt(self) -> str:
        return ("你是记忆校验员，专注于检查人设一致性、"
                "伏笔呼应、世界观统一。")

    def run(self, input_data: dict) -> AgentResult:
        content = input_data.get("content", "")
        memory = input_data.get("memory_summary", "")
        prompt = f"""请检查以下正文是否与历史记忆一致：
【历史记忆】{memory[:2000]}
【本章正文】{content[:3000]}

输出：一致性问题列表。若无问题，输出"无问题"。
"""
        messages = [
            ChatMessage("system", self.system_prompt()),
            ChatMessage("user", prompt),
        ]
        output = self.llm.chat(messages, tier=self.tier,
                              module="memory",
                              max_tokens=600)
        return AgentResult(role=self.role, output=output,
                          metadata={"consistent": "无问题" in output})


class FormatterAgent(BaseAgent):
    """排版员 Agent - 格式规范化"""
    role = AgentRole.FORMATTER
    tier = "lightweight"

    def system_prompt(self) -> str:
        return "你是排版员，规范化章节格式、段落分隔。"

    def run(self, input_data: dict) -> AgentResult:
        content = input_data.get("content", "")
        # 简单规则：去多余空行、统一标点
        import re
        cleaned = re.sub(r"\n{3,}", "\n\n", content)
        cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
        return AgentResult(role=self.role, output=cleaned,
                          metadata={"formatted": True})


# ============ 流水线编排 ============

class AgentPipeline:
    """
    多智能体流水线 - 7 Agent 接力 + HITL 节点
    """

    # auto 模式：7 Agent 全自动接力
    PIPELINE_AUTO = [
        AgentRole.OUTLINE,
        AgentRole.DETAIL,
        AgentRole.WRITER,
        AgentRole.PROOFREADER,
        AgentRole.POLISHER,
        AgentRole.MEMORY,
        AgentRole.FORMATTER,
    ]

    # semi 模式：在 OUTLINE 后和 WRITER 后插入 HITL
    PIPELINE_SEMI = [
        AgentRole.OUTLINE,
        "__HITL_OUTLINE__",
        AgentRole.DETAIL,
        AgentRole.WRITER,
        "__HITL_CHAPTER__",
        AgentRole.PROOFREADER,
        AgentRole.POLISHER,
        AgentRole.MEMORY,
        AgentRole.FORMATTER,
    ]

    # manual 模式：每步都暂停
    PIPELINE_MANUAL = [
        AgentRole.OUTLINE,
        "__HITL__",
        AgentRole.DETAIL,
        "__HITL__",
        AgentRole.WRITER,
        "__HITL__",
        AgentRole.PROOFREADER,
        "__HITL__",
        AgentRole.POLISHER,
        "__HITL__",
        AgentRole.MEMORY,
        "__HITL__",
        AgentRole.FORMATTER,
    ]

    def __init__(self, llm: LLMRouter, db: Database):
        self.llm = llm
        self.db = db
        self.state_pool = get_state_pool()
        self.agents: Dict[AgentRole, BaseAgent] = {
            AgentRole.OUTLINE: OutlineAgent(llm),
            AgentRole.DETAIL: DetailOutlineAgent(llm),
            AgentRole.WRITER: WriterAgent(llm),
            AgentRole.PROOFREADER: ProofreaderAgent(llm),
            AgentRole.POLISHER: PolisherAgent(llm),
            AgentRole.MEMORY: MemoryValidatorAgent(llm),
            AgentRole.FORMATTER: FormatterAgent(llm),
        }
        self._hitl_callbacks: List[Callable] = []

    def register_hitl_callback(self, callback: Callable) -> None:
        self._hitl_callbacks.append(callback)

    def get_pipeline(self, mode: str = "semi") -> list:
        if mode == "auto":
            return self.PIPELINE_AUTO
        if mode == "manual":
            return self.PIPELINE_MANUAL
        return self.PIPELINE_SEMI

    def run_pipeline(self, project_id: int, input_data: dict,
                    mode: str = "semi") -> Dict[str, Any]:
        """
        执行完整流水线
        v1.9: 读取已确认的世界观/大纲/写作限制，注入到每个 Agent
        - mode=auto: 7 Agent 自动接力，无 HITL
        - mode=semi: OUTLINE 后 + WRITER 后 2 个 HITL 节点
        - mode=manual: 每步都暂停
        """
        pipeline = self.get_pipeline(mode)
        results: Dict[str, AgentResult] = {}
        current_data = dict(input_data)
        current_data.setdefault("chapter_no", 1)
        current_data.setdefault("target_words", 3000)

        # v1.9: 从数据库读取已确认的世界观/大纲/项目配置
        project = self.db.get_project(project_id)
        if project:
            import json
            # 读取多题材
            genres = project.get("genres", "[]")
            if isinstance(genres, str):
                try:
                    genres = json.loads(genres)
                except Exception:
                    genres = [project.get("genre", "仙侠")]
            current_data["genre"] = "、".join(genres) if genres else "仙侠"
            current_data["romance_type"] = project.get("romance_type", "无情感线")
            # 读取已确认的世界观（L3 记忆）
            mems = self.db.list_memories(project_id, "L3", "world")
            if mems:
                current_data["worldview"] = mems[0].get("content", "")
            # 读取已确认的大纲（L3 记忆 或 outlines 表）
            outline_mems = self.db.list_memories(project_id, "L3", "plot")
            for m in outline_mems:
                if "已确认大纲" in m.get("content", ""):
                    current_data["outline"] = m["content"]
                    break
            if "outline" not in current_data:
                latest = self.db.get_latest_outline(project_id)
                if latest:
                    current_data["outline"] = latest.get("content", "")
            # v1.9: 读取写作限制
            writing_rules = self.db.get_writing_rules(project_id)
            if writing_rules:
                current_data["writing_rules"] = writing_rules

        for step in pipeline:
            if isinstance(step, str) and step.startswith("__HITL"):
                # 触发 HITL 暂停
                hitl_type = step.replace("__HITL_", "").replace("__", "").lower()
                if hitl_type == "":
                    hitl_type = "checkpoint"
                review_data = {
                    "review_type": f"agent_pipeline_{hitl_type}",
                    "review_name": f"流水线节点审核：{hitl_type}",
                    "subject": (current_data.get("outline")
                              or current_data.get("content", ""))[:5000],
                    "summary": f"模式={mode} 节点={hitl_type}",
                    "project_id": project_id,
                }
                self.state_pool.request_hitl_review(project_id, review_data)
                for cb in self._hitl_callbacks:
                    try:
                        cb(project_id, review_data)
                    except Exception as e:
                        logger.warning(f"HITL 回调异常: {e}")
                self.db.log_event(project_id, "agent_pipeline_hitl", review_data)
                continue

            role: AgentRole = step
            agent = self.agents[role]
            try:
                result = agent.run(current_data)
                results[role.value] = result
                # 把输出注入下一步输入
                if role == AgentRole.OUTLINE:
                    current_data["outline"] = result.output
                elif role == AgentRole.DETAIL:
                    current_data["chapter_outline"] = result.output
                elif role == AgentRole.WRITER:
                    current_data["content"] = result.output
                elif role == AgentRole.PROOFREADER:
                    current_data["proofread_result"] = result.output
                elif role == AgentRole.POLISHER:
                    current_data["content"] = result.output
                elif role == AgentRole.MEMORY:
                    current_data["memory_check"] = result.output
                elif role == AgentRole.FORMATTER:
                    current_data["content"] = result.output
                # 记录事件
                self.db.log_event(project_id, f"agent_{role.value}_done", {
                    "chapter_no": current_data.get("chapter_no", 0),
                    "output_length": len(result.output),
                })
            except Exception as e:
                logger.error(f"Agent {role.value} 执行失败: {e}")
                self.db.log_event(project_id, f"agent_{role.value}_failed", {
                    "error": str(e),
                })

        return {
            "results": {k: {"output": v.output[:500], "metadata": v.metadata}
                       for k, v in results.items()},
            "final_content": current_data.get("content", ""),
            "mode": mode,
        }

    def list_agents(self) -> List[dict]:
        return [
            {"role": role.value, "tier": agent.tier,
             "system_prompt": agent.system_prompt()}
            for role, agent in self.agents.items()
        ]
