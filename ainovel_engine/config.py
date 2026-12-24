"""
配置加载器 - 统一管理 YAML/JSON 配置与环境变量覆盖
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, Optional

import yaml


@dataclass
class LLMProviderConfig:
    """单个 LLM 提供方配置"""
    provider: str = "openai"  # openai / zai / ollama / anthropic
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"
    # 分级调度：lightweight=轻量任务，heavy=核心创作
    tier: str = "heavy"
    max_tokens: int = 4096
    temperature: float = 0.7
    timeout: int = 120
    enabled: bool = True


@dataclass
class ModelRouterConfig:
    """分级模型调度策略"""
    # 轻量任务（记忆检索、格式校验、简单润色）走本地/便宜模型
    lightweight_provider: str = "ollama"
    # 核心任务（大纲、正文、文风复刻）走高精度模型
    heavy_provider: str = "openai"
    # 是否允许临时关闭非必要模块以降本
    allow_disable_modules: bool = True
    enabled_modules: Dict[str, bool] = field(default_factory=lambda: {
        "style": True,
        "memory": True,
        "review": True,
        "agent_pipeline": True,
    })


@dataclass
class DatabaseConfig:
    """SQLite 数据库配置"""
    path: str = "data/ainovel.db"
    # 是否启用 WAL 模式（并发读写更友好）
    wal_mode: bool = True
    # 历史数据归档阈值：单项目伏笔数超过此值触发归档
    archive_threshold: int = 500


@dataclass
class ProjectConfig:
    """单项目创作参数"""
    name: str = "未命名项目"
    genre: str = "仙侠"  # 兼容旧字段（取 genres 第一个）
    genres: list = None  # v1.4: 多题材（如 ["仙侠", "穿越", "重生"]）
    romance_type: str = "无情感线"  # v1.2: 无情感线 / 言情（BG） / GL / BL / 后宫 / 多角恋 / 单向暗恋
    target_words: int = 1_000_000  # 百万字长篇
    chapter_words: int = 3000  # 单章字数
    update_frequency: int = 1  # 每日更章数
    plot_pace: str = "medium"  # slow / medium / fast
    style_intensity: float = 0.7  # 文风强度 0-1
    review_strictness: float = 0.6  # AI 审核严格度 0-1
    workflow_mode: str = "semi"  # auto / semi / manual
    focused_references: list = None  # v1.4: 项目重点关注的范文 ID 列表
    writing_rules: list = None  # v1.9: 写作限制（如"不要使用破折号"）

    def __post_init__(self):
        if self.genres is None:
            self.genres = [self.genre] if self.genre else ["仙侠"]
        if self.focused_references is None:
            self.focused_references = []
        if self.writing_rules is None:
            self.writing_rules = []


# v1.4: 题材扩展（40+ 种），支持多选
SUPPORTED_GENRES = [
    # 主流网文
    "仙侠", "玄幻", "武侠", "都市", "言情", "悬疑", "治愈", "科幻", "历史", "军事",
    # 二次元 & 轻小说
    "游戏", "奇幻", "恐怖", "轻小说", "二次元", "青春", "职场",
    # 流派/设定
    "无限流", "穿越", "重生", "系统", "星际", "末世", "纯爱", "双洁", "冰山",
    "豪门", "衍生", "直播", "求生", "公路", "基建",
    # 人物/视角
    "群像", "独狼", "反派", "学霸", "女扮男装", "娱乐圈", "双强",
    # 时代/场景
    "现代", "古代", "宫斗", "皇宫", "校园", "商战",
    # 结局类型
    "HE", "BE", "OE",
]

# v1.2: 情感线类型
SUPPORTED_ROMANCE_TYPES = [
    "无情感线",      # 独狼 / 群像，无主线情感
    "言情（BG）",    # 男主女主
    "GL",           # girl love
    "BL",           # boy love
    "后宫",         # 一主多配
    "多角恋",       # 多人复杂情感
    "单向暗恋",     # 单向情感
]

# v1.9: 预设写作限制（去 AI 味）
PRESET_WRITING_RULES = [
    "不要使用破折号（——）",
    "不要使用省略号（……）",
    "不要使用排比句式",
    "不要使用'总而言之''综上所述'等总结性套话",
    "不要使用'显然''不可否认''毋庸置疑'等 AI 偏好词",
    "不要使用'宛如...般''仿佛...似的'等模板化比喻",
    "不要使用'首先''其次''最后'等列举式过渡",
    "对话要简洁，不要长篇大论",
    "描写要具体，不要空洞的形容词堆砌",
    "段落要短，每段不超过 5 句",
    "不要在段尾总结本段内容",
    "不要使用'然而'开头转折",
]


@dataclass
class AppConfig:
    """应用全局配置"""
    app_name: str = "ainovel-agent"
    version: str = "1.0.0"
    data_dir: str = "data"
    projects_dir: str = "data/projects"
    reference_corpus_dir: str = "data/reference_corpus"
    log_level: str = "INFO"

    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    model_router: ModelRouterConfig = field(default_factory=ModelRouterConfig)
    providers: Dict[str, LLMProviderConfig] = field(default_factory=dict)
    default_project: ProjectConfig = field(default_factory=ProjectConfig)

    @classmethod
    def default(cls) -> "AppConfig":
        cfg = cls()
        # 默认配一个 OpenAI 兼容 heavy 提供方 + 一个本地 ollama light 提供方
        cfg.providers["openai"] = LLMProviderConfig(
            provider="openai",
            api_key=os.environ.get("OPENAI_API_KEY", ""),
            base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            model=os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
            tier="heavy",
        )
        cfg.providers["ollama"] = LLMProviderConfig(
            provider="ollama",
            api_key="ollama",  # ollama 无需 key
            base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1"),
            model=os.environ.get("OLLAMA_MODEL", "qwen2.5:7b"),
            tier="lightweight",
            temperature=0.3,
        )
        return cfg

    @classmethod
    def load(cls, path: str | Path) -> "AppConfig":
        """从 YAML 或 JSON 加载配置，环境变量优先级最高"""
        path = Path(path)
        if not path.exists():
            cfg = cls.default()
            cfg.save(path)
            return cfg

        with open(path, "r", encoding="utf-8") as f:
            if path.suffix in (".yaml", ".yml"):
                raw = yaml.safe_load(f)
            else:
                raw = json.load(f)

        cfg = cls.default()
        if not isinstance(raw, dict):
            return cfg

        # 顶层字段
        for k in ("app_name", "version", "data_dir", "projects_dir",
                  "reference_corpus_dir", "log_level"):
            if k in raw:
                setattr(cfg, k, raw[k])

        # 数据库
        if "database" in raw:
            for k, v in raw["database"].items():
                if hasattr(cfg.database, k):
                    setattr(cfg.database, k, v)

        # 模型路由
        if "model_router" in raw:
            for k, v in raw["model_router"].items():
                if k == "enabled_modules":
                    cfg.model_router.enabled_modules.update(v)
                elif hasattr(cfg.model_router, k):
                    setattr(cfg.model_router, k, v)

        # 多提供方
        if "providers" in raw:
            for name, p_raw in raw["providers"].items():
                p = LLMProviderConfig(provider=name)
                for k, v in p_raw.items():
                    if hasattr(p, k):
                        # 环境变量优先
                        if k == "api_key":
                            env_key = f"{name.upper()}_API_KEY"
                            v = os.environ.get(env_key, v)
                        if k == "base_url":
                            env_key = f"{name.upper()}_BASE_URL"
                            v = os.environ.get(env_key, v)
                        if k == "model":
                            env_key = f"{name.upper()}_MODEL"
                            v = os.environ.get(env_key, v)
                        setattr(p, k, v)
                cfg.providers[name] = p

        # 默认项目参数
        if "default_project" in raw:
            for k, v in raw["default_project"].items():
                if hasattr(cfg.default_project, k):
                    setattr(cfg.default_project, k, v)

        return cfg

    def save(self, path: str | Path) -> None:
        """保存配置到 YAML"""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        data = self.to_dict()
        with open(path, "w", encoding="utf-8") as f:
            yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "app_name": self.app_name,
            "version": self.version,
            "data_dir": self.data_dir,
            "projects_dir": self.projects_dir,
            "reference_corpus_dir": self.reference_corpus_dir,
            "log_level": self.log_level,
            "database": asdict(self.database),
            "model_router": {
                "lightweight_provider": self.model_router.lightweight_provider,
                "heavy_provider": self.model_router.heavy_provider,
                "allow_disable_modules": self.model_router.allow_disable_modules,
                "enabled_modules": dict(self.model_router.enabled_modules),
            },
            "providers": {name: asdict(p) for name, p in self.providers.items()},
            "default_project": asdict(self.default_project),
        }
        return d


# 全局单例
_config: Optional[AppConfig] = None


def get_config(config_path: Optional[str] = None) -> AppConfig:
    """获取全局配置单例"""
    global _config
    if _config is None:
        if config_path is None:
            config_path = os.environ.get(
                "AINOVEL_CONFIG",
                "configs/config.yaml"
            )
        _config = AppConfig.load(config_path)
    return _config


def reset_config() -> None:
    """重置全局配置（测试用）"""
    global _config
    _config = None
