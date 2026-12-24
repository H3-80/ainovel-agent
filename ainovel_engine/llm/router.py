"""
LLM 路由层 - OpenAI 兼容客户端 + 分级模型调度策略
- 轻量任务（记忆检索、格式校验、简单润色）走本地/便宜模型
- 核心任务（大纲、正文、文风复刻）走高精度模型
- 支持临时关闭非必要模块以降本（说明书 5.2）
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from openai import OpenAI

from ..config import LLMProviderConfig, ModelRouterConfig, get_config

logger = logging.getLogger(__name__)


@dataclass
class ChatMessage:
    """统一消息结构（兼容 OpenAI 格式）"""
    role: str  # system / user / assistant
    content: str

    def to_dict(self) -> Dict[str, str]:
        return {"role": self.role, "content": self.content}


class LLMClient:
    """单个 LLM 提供方客户端"""

    def __init__(self, provider_cfg: LLMProviderConfig):
        self.cfg = provider_cfg
        self._client: Optional[OpenAI] = None
        # v1.1: 最近一次调用的 token 使用量
        self.last_prompt_tokens: int = 0
        self.last_completion_tokens: int = 0
        if provider_cfg.enabled and provider_cfg.api_key:
            try:
                self._client = OpenAI(
                    api_key=provider_cfg.api_key or "stub",
                    base_url=provider_cfg.base_url,
                    timeout=provider_cfg.timeout,
                )
            except Exception as e:
                logger.warning(f"LLM 客户端初始化失败 provider={provider_cfg.provider}: {e}")

    @property
    def available(self) -> bool:
        return self._client is not None

    def chat(
        self,
        messages: List[ChatMessage] | List[Dict[str, str]],
        *,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        stream: bool = False,
        **kwargs,
    ) -> str:
        if self._client is None:
            raise RuntimeError(f"LLM 客户端未初始化或不可用: provider={self.cfg.provider}")

        msgs = [m.to_dict() if isinstance(m, ChatMessage) else m for m in messages]
        resp = self._client.chat.completions.create(
            model=self.cfg.model,
            messages=msgs,
            temperature=temperature if temperature is not None else self.cfg.temperature,
            max_tokens=max_tokens or self.cfg.max_tokens,
            stream=stream,
            **kwargs,
        )
        if stream:
            chunks: List[str] = []
            for chunk in resp:
                delta = chunk.choices[0].delta.content if chunk.choices else None
                if delta:
                    chunks.append(delta)
            text = "".join(chunks)
        else:
            text = resp.choices[0].message.content or ""

        # v1.1: 记录 token 使用量（粗略估算 prompt + completion）
        try:
            usage = getattr(resp, "usage", None)
            if usage is not None:
                self.last_prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
                self.last_completion_tokens = getattr(usage, "completion_tokens", 0) or 0
            else:
                # OpenAI 不返回 usage 时，按字数估算
                self.last_prompt_tokens = sum(len(m.get("content", "")) for m in msgs) // 2
                self.last_completion_tokens = len(text) // 2
        except Exception:
            self.last_prompt_tokens = 0
            self.last_completion_tokens = 0
        return text

    def chat_with_retry(
        self,
        messages: List[ChatMessage],
        *,
        retries: int = 2,
        backoff: float = 1.5,
        **kwargs,
    ) -> str:
        last_err: Optional[Exception] = None
        for attempt in range(retries + 1):
            try:
                return self.chat(messages, **kwargs)
            except Exception as e:
                last_err = e
                logger.warning(
                    f"LLM 调用失败 provider={self.cfg.provider} attempt={attempt + 1}: {e}"
                )
                if attempt < retries:
                    time.sleep(backoff ** (attempt + 1))
        raise RuntimeError(f"LLM 调用最终失败: {last_err}")


class LLMRouter:
    """
    分级模型路由器 - 按任务级别自动选择 provider
    v1.1: 增加 token 用量记录 + 成本预算告警
    """

    # 主流模型成本（每 1M token 价格，单位：美元）
    # 来源：2026-07 各官方价格页
    COST_TABLE_USD_PER_M = {
        # OpenAI
        "gpt-4o": (5.0, 15.0),       # (input, output) per 1M tokens
        "gpt-4o-mini": (0.15, 0.6),
        "gpt-4-turbo": (10.0, 30.0),
        "gpt-3.5-turbo": (0.5, 1.5),
        # Anthropic
        "claude-3-5-sonnet": (3.0, 15.0),
        "claude-3-5-haiku": (0.8, 4.0),
        # 国产
        "glm-4.5": (0.6, 2.2),
        "glm-4.6": (0.6, 2.2),
        "deepseek-chat": (0.14, 0.28),
        "moonshot-v1-8k": (1.7, 1.7),
        # 本地（零成本）
        "qwen2.5:7b": (0.0, 0.0),
        "llama3.2:8b": (0.0, 0.0),
    }

    # 汇率：1 USD ≈ 7.2 CNY（按需调整）
    USD_TO_CENTS_CNY = 720  # 1 USD = 720 分（人民币）

    def __init__(self, config: Optional[ModelRouterConfig] = None):
        app_cfg = get_config()
        self.router_cfg = config or app_cfg.model_router
        self.providers: Dict[str, LLMClient] = {}
        self._failed_providers: set = set()  # 健康检查失败后加入
        for name, p_cfg in app_cfg.providers.items():
            client = LLMClient(p_cfg)
            if client.available:
                self.providers[name] = client
                logger.info(f"LLM provider 已就绪: {name} (model={p_cfg.model})")
            else:
                logger.warning(
                    f"LLM provider 不可用: {name}（请检查 API_KEY/BASE_URL）"
                )

        # 永远确保 stub 可用作为最终兜底
        self._stub = _StubClient()
        if not self.providers:
            logger.warning("无可用 LLM provider，将使用 stub 模式（返回示例文本）")
            self.providers["__stub__"] = self._stub

    def estimate_cost_cents(self, model: str,
                            prompt_tokens: int, completion_tokens: int) -> int:
        """估算单次调用成本（分，人民币）"""
        if not prompt_tokens and not completion_tokens:
            return 0
        costs = self.COST_TABLE_USD_PER_M.get(model, (0.5, 1.5))  # 默认低估
        in_cost_usd = prompt_tokens / 1_000_000 * costs[0]
        out_cost_usd = completion_tokens / 1_000_000 * costs[1]
        total_usd = in_cost_usd + out_cost_usd
        # 至少 1 分（避免精度丢失为 0）
        cents = int(total_usd * self.USD_TO_CENTS_CNY)
        return cents if cents > 0 else (1 if total_usd > 0 else 0)

    def pick(self, tier: str = "heavy") -> LLMClient:
        if tier == "lightweight":
            name = self.router_cfg.lightweight_provider
        else:
            name = self.router_cfg.heavy_provider
        # 跳过已失败的
        if name in self._failed_providers or name not in self.providers:
            # 找一个未失败的
            for n, c in self.providers.items():
                if n not in self._failed_providers:
                    name = n
                    break
            else:
                # 全部失败，用 stub
                return self._stub
        return self.providers[name]

    def pick_smart(self, task_complexity: str = "medium",
                  module: Optional[str] = None,
                  estimate_tokens: int = 1000) -> LLMClient:
        """
        v1.2: 智能多 Provider 调用
        v1.4: 当只有一个 Provider 时（heavy=lightweight），全部走该 Provider
        - task_complexity: simple / medium / complex
        - 简单任务走最便宜的可用 provider（优先 lightweight）
        - 复杂任务走最贵的可用 provider（优先 heavy）
        - 中等任务按 token 估算决定
        """
        # 按"成本-能力"评分对可用 provider 排序
        available = [(n, c) for n, c in self.providers.items()
                    if n not in self._failed_providers and n != "__stub__"]
        if not available:
            return self._stub

        # v1.4: 只有一个可用 Provider 时直接返回（heavy/lightweight 同指一个）
        if len(available) == 1:
            return available[0][1]

        # 给每个 provider 打分：简单任务偏好低成本，复杂任务偏好高能力
        def score_provider(name: str, client: LLMClient) -> float:
            model = client.cfg.model
            costs = self.COST_TABLE_USD_PER_M.get(model, (0.5, 1.5))
            avg_cost = (costs[0] + costs[1]) / 2
            tier = client.cfg.tier
            if task_complexity == "simple":
                cost_w, ability_w = 0.8, 0.2
            elif task_complexity == "complex":
                cost_w, ability_w = 0.2, 0.8
            else:
                cost_w, ability_w = 0.5, 0.5
            cost_score = 1.0 / (avg_cost + 0.01)
            ability_score = 1.0 if tier == "heavy" else 0.5
            return cost_w * cost_score + ability_w * ability_score * 10

        available.sort(key=lambda x: -score_provider(x[0], x[1]))
        return available[0][1]

    def estimate_task_complexity(self, messages: List[ChatMessage],
                                module: Optional[str] = None) -> str:
        """v1.2: 根据消息长度和模块自动估算任务复杂度"""
        # 计算总字符数（粗略估算 token 数）
        total_chars = sum(len(m.content) for m in messages
                        if isinstance(m, ChatMessage))
        # 模块复杂度映射
        module_complexity = {
            "memory": "simple",          # 记忆检索/校验
            "review": "simple",          # 评审走轻量
            "style": "medium",           # 文风总结
            "agent_pipeline": "complex", # 大纲/细纲/正文
            "checkpoint": "simple",
        }
        if module and module in module_complexity:
            base = module_complexity[module]
            # 但如果消息特别长，升级复杂度
            if total_chars > 5000 and base == "simple":
                return "medium"
            return base
        # 无 module 时按消息长度判断
        if total_chars > 5000:
            return "complex"
        if total_chars > 1000:
            return "medium"
        return "simple"

    def module_enabled(self, module_name: str) -> bool:
        if not self.router_cfg.allow_disable_modules:
            return True
        return self.router_cfg.enabled_modules.get(module_name, True)

    def chat(
        self,
        messages: List[ChatMessage],
        *,
        tier: str = "heavy",
        module: Optional[str] = None,
        project_id: Optional[int] = None,
        chapter_no: Optional[int] = None,
        **kwargs,
    ) -> str:
        if module and not self.module_enabled(module):
            logger.info(f"模块 {module} 已禁用，跳过 LLM 调用")
            return ""

        # v1.2: 预算检查
        if project_id:
            try:
                from ..data import get_database
                db = get_database()
                exceeded, used, budget = db.check_budget_exceeded(project_id)
                if exceeded:
                    logger.warning(
                        f"项目 {project_id} 今日 LLM 预算超限 "
                        f"({used}/{budget} 分)，本次调用降级到 stub"
                    )
                    self._stub.last_prompt_tokens = 0
                    self._stub.last_completion_tokens = 0
                    return self._stub.chat(messages, **kwargs)
            except Exception as e:
                logger.debug(f"预算检查失败（忽略）: {e}")

        # v1.2: 智能选择 provider（替代旧的 pick(tier)）
        task_complexity = self.estimate_task_complexity(messages, module)
        client = self.pick_smart(task_complexity=task_complexity, module=module)
        logger.debug(
            f"LLM 调用: module={module} complexity={task_complexity} "
            f"-> provider={client.cfg.provider} (model={client.cfg.model})"
        )

        start_time = time.time()
        try:
            result = client.chat_with_retry(messages, **kwargs)
            # v1.1: 记录 LLM 用量
            if project_id is not None and client is not self._stub:
                self._log_usage(
                    project_id=project_id, client=client,
                    tier=client.cfg.tier, module=module or "unknown",
                    chapter_no=chapter_no,
                    duration_ms=int((time.time() - start_time) * 1000),
                )
            return result
        except Exception as e:
            logger.warning(f"provider {client.cfg.provider} 不可用: {e}，回退到 stub")
            if client is not self._stub:
                self._failed_providers.add(client.cfg.provider)
            return self._stub.chat(messages, **kwargs)

    def _log_usage(self, project_id: int, client: "LLMClient",
                  tier: str, module: str, chapter_no: Optional[int],
                  duration_ms: int) -> None:
        """记录单次 LLM 用量到数据库"""
        try:
            from ..data import get_database
            db = get_database()
            prompt_t = client.last_prompt_tokens
            completion_t = client.last_completion_tokens
            cost_cents = self.estimate_cost_cents(
                client.cfg.model, prompt_t, completion_t
            )
            db.log_llm_usage(
                project_id=project_id,
                provider=client.cfg.provider,
                model=client.cfg.model,
                tier=tier,
                module=module,
                chapter_no=chapter_no or 0,
                prompt_tokens=prompt_t,
                completion_tokens=completion_t,
                cost_cents=cost_cents,
                duration_ms=duration_ms,
            )
        except Exception as e:
            logger.debug(f"记录 LLM 用量失败（忽略）: {e}")

    def chat_stream(
        self,
        messages: List[ChatMessage],
        *,
        tier: str = "heavy",
        module: Optional[str] = None,
        chunk_size: int = 32,
    ):
        if module and not self.module_enabled(module):
            return
        client = self.pick(tier)
        text = client.chat_with_retry(messages)
        for i in range(0, len(text), chunk_size):
            yield text[i : i + chunk_size]


class _StubClient(LLMClient):
    """无可用 LLM 时的兜底 stub"""

    def __init__(self):
        self.cfg = LLMProviderConfig(provider="__stub__", api_key="stub")
        self._client = None
        # stub 模式不消耗 token
        self.last_prompt_tokens = 0
        self.last_completion_tokens = 0

    @property
    def available(self) -> bool:
        return True

    def chat(self, messages, **kwargs) -> str:
        # 解析 system + user 消息，按 system 精确路由
        sys_msg = ""
        user_msg = ""
        for m in messages:
            if isinstance(m, ChatMessage):
                if m.role == "system":
                    sys_msg = m.content
                elif m.role == "user":
                    user_msg = m.content
            elif isinstance(m, dict):
                if m.get("role") == "system":
                    sys_msg = m.get("content", "")
                elif m.get("role") == "user":
                    user_msg = m.get("content", "")

        # 优先按 system 消息精确路由（避免 user prompt 中关键词冲突）
        if "审稿" in sys_msg or "JSON" in sys_msg or "纯 JSON" in sys_msg:
            return _STUB_REVIEW_JSON
        if "世界观架构师" in sys_msg:
            return _STUB_WORLDVIEW
        if "大纲架构师" in sys_msg:
            return _STUB_OUTLINE
        if "细纲撰写者" in sys_msg:
            return _STUB_DETAILED_OUTLINE
        if "网文作家" in sys_msg:
            return _STUB_CHAPTER
        if "文字纠错" in sys_msg:
            return "无错误"
        if "润色" in sys_msg or "去 AI" in sys_msg:
            # 润色返回原文（去 AI 化未触发实际改写）
            return user_msg[:6000] if user_msg else ""
        if "记忆校验" in sys_msg or "一致性检查" in sys_msg:
            return "无问题"
        if "排版" in sys_msg:
            return user_msg if user_msg else ""
        if "文风" in sys_msg or "文学评论" in sys_msg:
            return _STUB_STYLE_SUMMARY
        if "摘要" in sys_msg or "总结" in sys_msg:
            return _STUB_SUMMARY
        if "人设" in sys_msg or "伏笔" in sys_msg:
            return _STUB_FORESHADOW_JSON

        # 兜底：按 user 消息关键词
        combined = sys_msg + "\n" + user_msg
        if "正文" in combined:
            return _STUB_CHAPTER
        if "大纲" in combined:
            return _STUB_OUTLINE
        if "细纲" in combined:
            return _STUB_DETAILED_OUTLINE
        if "世界观" in combined:
            return _STUB_WORLDVIEW

        return "[STUB 模式] 当前未配置可用 LLM provider。请在 configs/config.yaml 中配置 OPENAI_API_KEY 或 OLLAMA_BASE_URL 后重启服务。"

    def chat_with_retry(self, messages, **kwargs) -> str:
        return self.chat(messages, **kwargs)


_STUB_WORLDVIEW = """## 世界观（STUB 模式示例）

### 地理
- 青州郡：大陆东方偏远郡县，多山多林
- 苍梧山：青州郡最高峰，传说有上古剑仙隐居
- 青云宗：位于苍梧山主峰，青州郡最大修真门派
- 魔教总坛幽冥谷：大陆西北蛮荒之地

### 势力
- 青云宗：正道魁首，掌门苍梧真人
- 魔教：以幽冥谷为根基，圣女月华
- 散修联盟：自由修士组成
- 皇家禁军：凡人王朝的修士军团

### 规则
- 修炼境界：练气、筑基、金丹、元婴、化神、合体、大乘
- 剑修专修剑道，速度极快
- 法修专修法术，控制力强
- 体修专修肉身，抗打击

### 历史
- 三百年前：剑尊白帝陨落，剑道衰微
- 一百年前：正魔大战，青云宗掌门重伤
- 现在：剑道传承断绝，新剑修难觅

### 物品
- 白帝剑：上古剑尊白帝的本命飞剑，已断为半截
- 青云印：青云宗掌门信物
- 幽冥令：魔教教主信物
- 镇魔塔：镇压魔教老祖的法宝
"""

_STUB_SUMMARY = """【章节摘要】
本章主要人物：林青、林父、神秘老者白帝
关键事件：林青发现古剑，得白帝传承，激发剑灵之力斩杀妖狼
重要场景：青州郡苍梧山、林家村、白帝洞府
伏笔埋设：古剑来历、白帝身份、林青眉心印记觉醒条件
"""

_STUB_STYLE_SUMMARY = """- 句式：短句为主，平均 12 字/句
- 用词：偏古典，多用四字短语，少有现代俚语
- 节奏：开篇慢节奏铺垫，结尾留悬念
- 修辞：善用比喻（剑光如水）、白描手法为主
- 视角：第三人称限知视角
- 情感：克制内敛，少有大段抒情
- 标点：常用省略号表达未尽之意
- 其他：场景描写细致，人物对话简练有力
"""

_STUB_FORESHADOW_JSON = """{
  "new_foreshadowings": [
    {"description": "古剑的真实来历尚未揭示", "importance": "major"}
  ],
  "resolved_foreshadowing_ids": []
}
"""

_STUB_OUTLINE = """# 大纲（STUB 模式示例）

## 卷一：青云起步
- 主角林青出生于偏远山村，机缘巧合下得到一柄无名古剑
- 拜入青云宗外门，结识好友赵云霄、师姐苏婉清
- 因古剑显灵，意外激活上古剑灵「白帝」，获得传承
- 在宗门大比中崭露头角，被内门长老收为亲传弟子

## 卷二：江湖风云
- 林青下山历练，卷入正魔大战的漩涡
- 与魔教圣女月华相遇，二人相知相惜
- 揭开古剑「白帝」的来历——乃上古剑尊转世

## 卷三：天道之争
- 三界大劫将至，林青担起拯救苍生之责
- 与昔日好友赵云霄因理念不合而决裂
- 最终证道剑尊，开创太平盛世
"""

_STUB_DETAILED_OUTLINE = """## 第 1 章细纲：山村少年

### 主线
- 时间：暮春三月，傍晚
- 地点：青州郡苍梧山脚下林家村
- 主要人物：林青（15 岁）、林父（铁匠）、神秘老者

### 情节节点
1. 林青在山中砍柴，偶然发现一柄断裂古剑
2. 古剑发出微弱光芒，引林青入山洞
3. 山洞中遇神秘老者，老者自称「白帝」
4. 白帝临终前将剑灵印记传入林青眉心
5. 林青下山时遭遇妖狼袭击，激发剑灵之力将其斩杀
6. 林父发现异状，决定送林青上青云宗

### 伏笔
- 古剑的来历（埋点 1）
- 老者「白帝」的真实身份（埋点 2）
- 林青眉心印记的觉醒条件（埋点 3）

### 字数目标：3000 字
"""

_STUB_CHAPTER = """第一章 山村少年

暮春三月的青州郡，山樱将落未落。

林青背着柴捆，沿着蜿蜒的山道一步步往回走。他今年十五岁，个子却比同龄人高出半头，一双眼睛清亮如溪水，眉间隐有一道若有若无的青色印记——那是他出生时便有的胎记，村里人都说像剑锋。

"再走两里地就到家了。"他低声对自己说，把肩上柴捆往上提了提。

山道两旁的松柏在暮色里投下深浅不一的影子。林青走惯了这条路，闭着眼都能数出哪一段有凸起的树根、哪一段碎石最易打滑。可今日他不愿闭眼——日落前的余晖把整片苍梧山染成了胭脂色，连平日里灰扑扑的松针都泛着金光，美得不像话。

就在这时，他看见了那柄剑。

确切地说，是半截剑。

剑身从松树根下露出来，断口处凝着暗褐色的锈迹，看上去已埋在土里许多年。林青本想绕过去——农家人最忌讳捡来历不明的物件——可他的脚却像被什么牵着，鬼使神差地停了下来。

"就瞧一眼。"他自言自语，放下柴捆，蹲下身去。

指尖触到剑身的瞬间，那柄断剑骤然亮起。一缕极淡的白光从锈迹下渗出来，沿着剑脊游走，像活物一般。林青吓得想缩手，却发现自己的手掌已牢牢贴在剑身上，撕不开、扯不回。

白光越来越盛，从他指缝间流泻而出，蜿蜒着没入山道旁的灌木丛，仿佛在为他指引什么方向。

林青深吸一口气，咬牙站了起来。他不知道自己为何要跟着那道光走，只觉得心底有个声音在催促：快些，再快些，再晚就来不及了。

白光引他穿过灌木丛，绕过一块长满青苔的巨石，最后停在一处被藤蔓遮蔽的山洞前。

洞口窄小，仅容一人侧身而入。林青犹豫了片刻，最终俯身钻了进去。

洞内出乎意料地宽敞。中央一块青石板上盘膝坐着一位老者，须发皆白，面容清癯，身上道袍已朽烂大半，露出底下干枯如柴的肌肤。林青心猛地一沉——这人看上去，分明已死去多时。

可就在他想要退出的刹那，老者睁开了眼。

那双眼眸里有星辰流转，有剑光吞吐，看得林青心口发紧，连呼吸都忘了。

"你来了。"老者的声音苍老而温和，"我等了你，整整三百年。"

林青张了张嘴，没能说出话。

老者微微一笑，抬起枯瘦的手，指了指自己眉心："白帝之名，今日托付于你。从此以后，山高水长，剑在人在。"

指尖点落。

林青只觉眉心一烫，无数画面如潮水般涌入——他看见九天之上的剑光，看见一位白衣剑客立于云端，看见那剑客陨落前最后一抹回望的目光，看见了三百年岁月、万千场厮杀、千万句未出口的诀别。

待他回过神来，山洞已空无一人。

唯有那柄断剑，安安静静地躺在他手心，断口处不再有锈，而是泛着莹莹白光，像在对他笑。

林青怔怔地走出山洞。

天已全黑。山道下方传来一声凄厉的狼嚎。

他下意识握紧了剑。

握剑的瞬间，他感觉到体内有什么东西被点燃了。那是一种陌生的、滚烫的力量，沿着血脉一路烧到指尖，最后从断剑的剑锋冲了出去——

一道雪白剑光划破夜色，将扑上来的妖狼凌空斩为两半。

林青呆呆地站在原地，看着那柄断剑，许久，才低声说了一句：

"白帝……"
"""

_STUB_REVIEW_JSON = """{
  "dimensions": [
    {
      "name": "人设一致性",
      "score": 8.5,
      "issues": ["白帝的登场节奏稍快"],
      "suggestions": ["在第 2 章增加铺垫"]
    },
    {
      "name": "伏笔呼应",
      "score": 7.5,
      "issues": ["印记觉醒条件未明确"],
      "suggestions": ["第 3 章补充"]
    },
    {
      "name": "剧情逻辑",
      "score": 9.0,
      "issues": [],
      "suggestions": []
    },
    {
      "name": "文笔流畅度",
      "score": 8.0,
      "issues": ["部分段落句式偏长"],
      "suggestions": ["拆分长句"]
    },
    {
      "name": "节奏把控",
      "score": 7.5,
      "issues": ["妖狼战斗节奏略快"],
      "suggestions": ["适当延长"]
    },
    {
      "name": "世界观统一",
      "score": 9.0,
      "issues": [],
      "suggestions": []
    },
    {
      "name": "无重复冗余",
      "score": 9.0,
      "issues": [],
      "suggestions": []
    }
  ],
  "overall_score": 8.4,
  "summary": "整体质量良好，情节推进合理，但白帝登场节奏需优化。",
  "passed": true
}
"""

_STUB_REVIEW = """## 七维质量评审报告（STUB 模式示例）

| 维度 | 评分 | 说明 |
|------|------|------|
| 人设一致性 | 8/10 | 林青形象塑造清晰，但剑灵「白帝」的出场铺垫略显仓促 |
| 伏笔呼应 | 7/10 | 三处埋点已埋下，但第 3 章需呼应「印记觉醒条件」 |
| 剧情逻辑 | 9/10 | 时间线清晰，情节推进合理 |
| 文笔流畅度 | 8/10 | 描写细腻，但部分段落句式偏长，可优化 |
| 节奏把控 | 7/10 | 开篇节奏适中，结尾处妖狼战斗节奏略快 |
| 世界观统一 | 9/10 | 青州郡、青云宗等设定一致，无矛盾 |
| 无重复冗余 | 9/10 | 无明显冗余，描写精炼 |

### 综合评分：8.1 / 10

### 主要问题
1. 白帝的登场节奏太快，建议在第 2-3 章增加铺垫
2. 妖狼战斗可适当延长，增加紧张感

### 修改建议
- 在第 2 章插入白帝梦境片段，铺垫角色心理
- 第 3 章扩展战斗描写，加入林青第一次御剑的细节
"""
