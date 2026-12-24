"""
核心引擎层 - 全流程调度（说明书 3.1）
对应 third_party/ainovel-cli（Go 版）的 Python 等价实现
负责：世界观→大纲→细纲→正文→评审→修正 闭环驱动
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..config import ProjectConfig, get_config
from ..data import Database, Step, get_database, get_state_pool
from ..llm import ChatMessage, LLMRouter

logger = logging.getLogger(__name__)


# ============ Prompt 模板（统一管理，便于迭代） ============

WORLDVIEW_PROMPT = """你是一位资深网文世界观架构师。
请基于以下信息，构建一份完整的世界观设定：

【题材】{genre}
【作品定位】{positioning}
【目标字数】{target_words} 字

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

OUTLINE_PROMPT = """你是一位资深网文大纲架构师。
请基于以下信息，生成一份百万字长篇大纲。

【作品名】{name}
【题材】{genre}
【情感线】{romance_type}
【目标字数】{target_words} 字
【创作节奏】{plot_pace}
【世界观摘要】
{worldview}

请按「卷弧双层滚动」机制生成：
- 将总字数划分为 3-5 个卷
- 每卷包含 1-3 个核心剧情弧
- 每卷列出 8-15 个关键章节节点

v1.2: 请根据「情感线」类型安排人物关系：
- 无情感线：聚焦主线剧情，群像或独狼路线
- 言情（BG）：男女主感情发展为主线之一
- GL/BL：同性情感线，注意符合题材气质
- 后宫：多女主/多男主与主角的情感交织
- 多角恋：复杂情感纠葛，需明确各角色立场
- 单向暗恋：一方默默付出，作为情感暗线

v1.1: 在大纲末尾，请额外列出本卷的「关键人物骨架」——
- 姓名、定位（主角/配角/反派）、与主角关系、本卷命运走向
- 后续细纲/正文阶段只允许补充细节，不允许颠覆这些骨架字段

输出格式：
# 大纲

## 卷一：xxx（第 1-N 章）
### 卷弧：xxx
- 章节 1：xxx
- 章节 2：xxx
...

## 卷二：xxx（第 N+1-M 章）
...

## 伏笔铺设
- xxx：埋设于卷 X，呼应于卷 Y
...

## v1.1: 关键人物骨架
```json
[
  {{
    "name": "林青",
    "role": "主角",
    "relationship": "主角本人",
    "fate_in_volume": "从山村少年成长为青云宗内门弟子",
    "locked_fields": ["name", "role", "relationship"]
  }},
  {{
    "name": "白帝",
    "role": "配角",
    "relationship": "林青的剑灵",
    "fate_in_volume": "传授剑灵印记给林青",
    "locked_fields": ["name", "role", "relationship"]
  }}
]
```
"""

CHAPTER_OUTLINE_PROMPT = """你是一位资深网文细纲撰写者。
请基于以下信息，生成第 {chapter_no} 章的细纲。

【作品名】{name}
【卷弧】{arc}
【上一章末尾】
{prev_chapter_tail}

【本章关键节点】
{plot_points}

【伏笔处理】
{foreshadowings}

【字数目标】{target_words} 字

v1.1: 请在细纲末尾同步产出「本章人设提案」——
- 本章新登场人物（姓名、性格、能力、与主角关系、口头禅）
- 本章已有人物的状态变化（如有）
- 这些提案将在 HITL 审核后写入 L3 记忆

请输出：
## 第 {chapter_no} 章 章节标题

### 主线
- 时间：xxx
- 地点：xxx
- 主要人物：xxx

### 情节节点
1. xxx
2. xxx
...

### 伏笔（埋/呼应）
- xxx

### 字数目标：{target_words} 字

### v1.1: 本章人设提案
```json
[
  {{
    "name": "苏婉清",
    "action": "new",
    "role": "女主",
    "personality": "温婉聪慧",
    "ability": "法修，治愈系",
    "relationship": "林青的引路人",
    "catchphrase": "莫急",
    "background": "青云宗内门弟子"
  }},
  {{
    "name": "林青",
    "action": "update",
    "changes": "觉醒剑灵印记，与白帝建立联系"
  }}
]
```
"""

CHAPTER_WRITE_PROMPT = """你是一位资深网文作家，擅长用贴合真人的笔触创作。
请基于以下细纲，创作第 {chapter_no} 章的正文。

【作品名】{name}
【题材】{genre}
【章节细纲】
{chapter_outline}

【前置记忆摘要】
{memory_summary}

【文风特征（如有）】
{style_features}

【字数目标】{target_words} 字

要求：
1. 严格按细纲推进情节，不偏离
2. 文笔流畅自然，避免 AI 模板感
3. 保持人设、世界观、伏笔一致
4. 章末留悬念或承上启下

直接输出正文，不要任何解释性文字。"""
