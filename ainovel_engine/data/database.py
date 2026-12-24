"""
SQLite 统一数据层 - 解决多组件数据格式割裂问题（说明书 2.1.3 / 5.1）
所有插件通过本层读写：项目、大纲、章节、人物、伏笔、记忆、断点状态、
                  章末钩子、情感曲线、伏笔倒计时、LLM 用量、剧情事件因果（v1.1 新增）
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..config import DatabaseConfig

logger = logging.getLogger(__name__)


# ========== Schema DDL ==========

SCHEMA_DDL = """
-- 项目表
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    genre TEXT,                              -- 兼容旧字段（第一个题材）
    genres TEXT DEFAULT '[]',                -- v1.4: 多题材 JSON 数组
    romance_type TEXT DEFAULT '无情感线',
    target_words INTEGER DEFAULT 1000000,
    chapter_words INTEGER DEFAULT 3000,
    plot_pace TEXT DEFAULT 'medium',
    style_intensity REAL DEFAULT 0.7,
    review_strictness REAL DEFAULT 0.6,
    workflow_mode TEXT DEFAULT 'semi',
    daily_budget_cents INTEGER DEFAULT 1000,
    focused_references TEXT DEFAULT '[]',     -- v1.4: 项目重点关注范文 ID JSON
    writing_rules TEXT DEFAULT '[]',          -- v1.9: 写作限制 JSON
    status TEXT DEFAULT 'draft',
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 世界观表
CREATE TABLE IF NOT EXISTS worldviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    category TEXT,
    content TEXT,
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 人物表
CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    role TEXT,
    age TEXT,
    gender TEXT,
    personality TEXT,
    ability TEXT,
    relationship TEXT,
    catchphrase TEXT,
    background TEXT,
    is_locked INTEGER DEFAULT 1,
    -- v1.1: 大纲层锁定字段
    locked_at_volume INTEGER,            -- 在第几卷大纲中被锁定
    locked_by_outline_id INTEGER,         -- 锁定该人物的 outline id
    locked_fields TEXT,                   -- 锁定的字段列表 JSON（不允许后续颠覆）
    -- v1.1: voice 指纹（用于对话一致性检测）
    voice_samples TEXT,                   -- 该角色的历史台词样本 JSON
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 大纲表（卷弧双层）
CREATE TABLE IF NOT EXISTS outlines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    volume INTEGER DEFAULT 1,
    arc TEXT,
    chapter_start INTEGER DEFAULT 1,
    chapter_end INTEGER DEFAULT 1,
    content TEXT,
    status TEXT DEFAULT 'draft',
    -- v1.1: 大纲层锁定关键人设
    locked_characters TEXT,              -- 锁定的关键人物骨架 JSON
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 章节细纲
CREATE TABLE IF NOT EXISTS chapter_outlines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    chapter_no INTEGER NOT NULL,
    title TEXT,
    summary TEXT,
    plot_points TEXT,
    foreshadowings TEXT,
    target_words INTEGER DEFAULT 3000,
    status TEXT DEFAULT 'draft',
    -- v1.1: 人设提案（细纲生成时同步产出，HITL 审核后写入 L3）
    proposed_characters TEXT,             -- 本章新登场/状态变化人物提案 JSON
    confirmed_characters TEXT,            -- 人工确认后的最终人物信息 JSON
    UNIQUE(project_id, chapter_no),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 正文章节
CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    chapter_no INTEGER NOT NULL,
    title TEXT,
    content TEXT,
    word_count INTEGER DEFAULT 0,
    review_score REAL,
    review_detail TEXT,
    -- v1.1: 章末钩子评分
    hook_score REAL,                       -- 章末钩子强度 0-10
    hook_review TEXT,                      -- 钩子评审详情 JSON
    hook_rewritten INTEGER DEFAULT 0,       -- 是否触发了自动重写
    -- v1.1: 情感曲线
    emotion_curve TEXT,                    -- 情感曲线 JSON {紧张, 舒缓, 沉重, 欢快}
    status TEXT DEFAULT 'draft',
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT DEFAULT (datetime('now', 'localtime')),
    UNIQUE(project_id, chapter_no),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 伏笔库（自动收录 + 呼应追踪 + 倒计时）
CREATE TABLE IF NOT EXISTS foreshadowings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    chapter_no_planted INTEGER,
    chapter_no_resolved INTEGER,
    description TEXT,
    status TEXT DEFAULT 'open',
    importance TEXT DEFAULT 'minor',
    -- v1.1: 伏笔优先级队列 + 呼应倒计时
    expected_resolve_chapter INTEGER,     -- 期望呼应章节
    deadline_chapter INTEGER,              -- 最晚呼应章节（超过即超期）
    is_overdue INTEGER DEFAULT 0,          -- 是否已超期（自动计算）
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 三层记忆（参考 Morpheus 设计，自研实现）
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    layer TEXT NOT NULL,
    category TEXT,
    content TEXT,
    source_chapter INTEGER,
    importance REAL DEFAULT 0.5,
    last_accessed TEXT,
    access_count INTEGER DEFAULT 0,
    is_archived INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 断点续创状态
CREATE TABLE IF NOT EXISTS checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    step TEXT NOT NULL,
    chapter_no INTEGER,
    payload TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 范文知识库（novel-harness RAG 用）
-- v1.4: 所有范文全局共享，项目通过 focused_references 选择重点关注
CREATE TABLE IF NOT EXISTS reference_corpus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    genre TEXT,
    genres TEXT DEFAULT '[]',                -- v1.4: 多题材标签
    author TEXT,
    content TEXT,
    style_features TEXT,                     -- 文笔文风特征 JSON
    character_features TEXT,                  -- v1.4: 人设特征 JSON
    naming_features TEXT,                     -- v1.4: 起名风格特征 JSON
    outline_features TEXT,                    -- v1.4: 大纲结构特征 JSON
    foreshadowing_features TEXT,              -- v1.4: 伏笔模式特征 JSON
    mindmap_features TEXT,                     -- v1.4: 思维导图特征 JSON
    uploaded_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- 创作事件流（用于回看 + 调试 + 创作会话回放）
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER,
    event_type TEXT NOT NULL,
    detail TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- v1.1: LLM 用量追踪（成本预算与告警）
CREATE TABLE IF NOT EXISTS llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    tier TEXT,                              -- heavy / lightweight
    module TEXT,                            -- memory / style / review / agent_pipeline
    chapter_no INTEGER,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    cost_cents INTEGER DEFAULT 0,           -- 费用（分）
    duration_ms INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

-- v1.1: 剧情事件因果图（跨章节事件链）
CREATE TABLE IF NOT EXISTS plot_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    chapter_no INTEGER NOT NULL,
    event_type TEXT,                        -- character / plot / item / world
    title TEXT NOT NULL,                    -- 事件标题
    description TEXT,                       -- 事件描述
    importance TEXT DEFAULT 'minor',        -- minor / major / critical
    caused_by TEXT,                         -- 前置事件 id 列表 JSON [1, 3, 5]
    leads_to TEXT,                          -- 后续事件 id 列表 JSON
    status TEXT DEFAULT 'active',           -- active / resolved / abandoned
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- v1.1: 写作指纹增量学习（用户手改 diff）
CREATE TABLE IF NOT EXISTS style_fingerprints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    chapter_no INTEGER NOT NULL,
    original_text TEXT,                     -- AI 原文
    revised_text TEXT,                       -- 用户修改后
    diff_summary TEXT,                       -- LLM 总结的修改模式
    fingerprint_data TEXT,                   -- loom-novel 提取的指纹 JSON
    learned INTEGER DEFAULT 0,               -- 是否已学入指纹库
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

-- 索引（说明书 5.4 优化数据库索引）
CREATE INDEX IF NOT EXISTS idx_chapters_project_no ON chapters(project_id, chapter_no);
CREATE INDEX IF NOT EXISTS idx_foreshadowings_project ON foreshadowings(project_id, status);
CREATE INDEX IF NOT EXISTS idx_memories_project_layer ON memories(project_id, layer, is_archived);
CREATE INDEX IF NOT EXISTS idx_checkpoints_project ON checkpoints(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_events_project ON events(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_usage_project_date ON llm_usage(project_id, created_at);
CREATE INDEX IF NOT EXISTS idx_plot_events_project ON plot_events(project_id, chapter_no);
CREATE INDEX IF NOT EXISTS idx_style_fingerprints_project ON style_fingerprints(project_id, chapter_no);
"""


class Database:
    """SQLite 数据库单例封装（线程安全）"""

    _instance: Optional["Database"] = None
    _lock = threading.Lock()

    def __init__(self, config: Optional[DatabaseConfig] = None):
        from ..config import get_config
        cfg = config or get_config().database
        self.db_path = cfg.path
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with self._conn() as conn:
            conn.executescript(SCHEMA_DDL)
            if cfg.wal_mode:
                conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
        # 自动迁移：补齐 v1.1 新字段（已存在的表 ALTER ADD COLUMN）
        self._auto_migrate()
        logger.info(f"数据库已就绪: {self.db_path}")

    def _auto_migrate(self) -> None:
        """自动给已存在的表补齐 v1.1/v1.2/v1.4 新增字段（idempotent）"""
        migrations = [
            # v1.1
            ("projects", "daily_budget_cents", "INTEGER DEFAULT 1000"),
            ("characters", "locked_at_volume", "INTEGER"),
            ("characters", "locked_by_outline_id", "INTEGER"),
            ("characters", "locked_fields", "TEXT"),
            ("characters", "voice_samples", "TEXT"),
            ("outlines", "locked_characters", "TEXT"),
            ("chapter_outlines", "proposed_characters", "TEXT"),
            ("chapter_outlines", "confirmed_characters", "TEXT"),
            ("chapters", "hook_score", "REAL"),
            ("chapters", "hook_review", "TEXT"),
            ("chapters", "hook_rewritten", "INTEGER DEFAULT 0"),
            ("chapters", "emotion_curve", "TEXT"),
            ("foreshadowings", "expected_resolve_chapter", "INTEGER"),
            ("foreshadowings", "deadline_chapter", "INTEGER"),
            ("foreshadowings", "is_overdue", "INTEGER DEFAULT 0"),
            # v1.2
            ("projects", "romance_type", "TEXT DEFAULT '无情感线'"),
            # v1.4
            ("projects", "genres", "TEXT DEFAULT '[]'"),
            ("projects", "focused_references", "TEXT DEFAULT '[]'"),
            ("reference_corpus", "genres", "TEXT DEFAULT '[]'"),
            ("reference_corpus", "character_features", "TEXT"),
            ("reference_corpus", "naming_features", "TEXT"),
            ("reference_corpus", "outline_features", "TEXT"),
            ("reference_corpus", "foreshadowing_features", "TEXT"),
            ("reference_corpus", "mindmap_features", "TEXT"),
            # v1.9
            ("projects", "writing_rules", "TEXT DEFAULT '[]'"),
        ]
        with self._conn() as conn:
            for table, col, definition in migrations:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
                    logger.info(f"已迁移字段: {table}.{col}")
                except sqlite3.OperationalError:
                    pass  # 字段已存在，跳过

    @contextmanager
    def _conn(self):
        if not hasattr(self._local, "conn") or self._local.conn is None:
            self._local.conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._local.conn.row_factory = sqlite3.Row
        conn = self._local.conn
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    # ====== 项目管理 ======

    def create_project(self, name: str, genre: str = "仙侠", **kwargs) -> int:
        # v1.4: 支持 genres 多题材（兼容旧 genre 单题材）
        genres = kwargs.get("genres")
        if genres is None:
            genres = [genre] if genre else ["仙侠"]
        elif isinstance(genres, str):
            genres = [genres]
        # genre 字段取第一个（兼容旧逻辑）
        if not genre:
            genre = genres[0] if genres else "仙侠"
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO projects (name, genre, genres, romance_type, "
                "target_words, chapter_words, plot_pace, style_intensity, "
                "review_strictness, workflow_mode, daily_budget_cents, "
                "focused_references, writing_rules) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name, genre,
                    json.dumps(genres, ensure_ascii=False),
                    kwargs.get("romance_type", "无情感线"),
                    kwargs.get("target_words", 1_000_000),
                    kwargs.get("chapter_words", 3000),
                    kwargs.get("plot_pace", "medium"),
                    kwargs.get("style_intensity", 0.7),
                    kwargs.get("review_strictness", 0.6),
                    kwargs.get("workflow_mode", "semi"),
                    kwargs.get("daily_budget_cents", 1000),
                    json.dumps(kwargs.get("focused_references", []), ensure_ascii=False),
                    json.dumps(kwargs.get("writing_rules", []), ensure_ascii=False),
                ),
            )
            pid = cur.lastrowid
            self.log_event(pid, "project_created",
                          {"name": name, "genres": genres})
            return pid

    def list_projects(self) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY updated_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def get_project(self, project_id: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            return dict(row) if row else None

    def update_project_status(self, project_id: int, status: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET status = ?, updated_at = ? WHERE id = ?",
                (status, time.strftime("%Y-%m-%d %H:%M:%S"), project_id),
            )

    # ====== 大纲（v1.1: 含 locked_characters） ======

    def save_outline(self, project_id: int, volume: int, arc: str,
                    chapter_start: int, chapter_end: int, content: str,
                    locked_characters: list = None) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO outlines (project_id, volume, arc, chapter_start, "
                "chapter_end, content, locked_characters) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    project_id, volume, arc, chapter_start, chapter_end, content,
                    json.dumps(locked_characters or [], ensure_ascii=False),
                ),
            )
            self.log_event(project_id, "outline_saved",
                          {"volume": volume, "arc": arc})
            return cur.lastrowid

    def get_latest_outline(self, project_id: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM outlines WHERE project_id = ? "
                "ORDER BY volume DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["locked_characters"] = json.loads(d.get("locked_characters") or "[]")
            return d

    # ====== 章节细纲（v1.1: 含 proposed_characters / confirmed_characters） ======

    def save_chapter_outline(self, project_id: int, chapter_no: int,
                            title: str, summary: str, plot_points: list,
                            foreshadowings: list, target_words: int = 3000,
                            proposed_characters: list = None) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO chapter_outlines (project_id, chapter_no, title, summary, "
                "plot_points, foreshadowings, target_words, proposed_characters) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(project_id, chapter_no) DO UPDATE SET "
                "title=excluded.title, summary=excluded.summary, "
                "plot_points=excluded.plot_points, foreshadowings=excluded.foreshadowings, "
                "target_words=excluded.target_words, "
                "proposed_characters=excluded.proposed_characters",
                (
                    project_id, chapter_no, title, summary,
                    json.dumps(plot_points, ensure_ascii=False),
                    json.dumps(foreshadowings, ensure_ascii=False),
                    target_words,
                    json.dumps(proposed_characters or [], ensure_ascii=False),
                ),
            )
            return cur.lastrowid

    def confirm_chapter_characters(self, project_id: int, chapter_no: int,
                                   confirmed: list) -> None:
        """人工确认本章人设提案"""
        with self._conn() as conn:
            conn.execute(
                "UPDATE chapter_outlines SET confirmed_characters = ? "
                "WHERE project_id = ? AND chapter_no = ?",
                (json.dumps(confirmed, ensure_ascii=False), project_id, chapter_no),
            )
            self.log_event(project_id, "chapter_characters_confirmed",
                          {"chapter_no": chapter_no, "count": len(confirmed)})

    def get_chapter_outline(self, project_id: int, chapter_no: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chapter_outlines "
                "WHERE project_id = ? AND chapter_no = ?",
                (project_id, chapter_no),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["plot_points"] = json.loads(d["plot_points"] or "[]")
            d["foreshadowings"] = json.loads(d["foreshadowings"] or "[]")
            d["proposed_characters"] = json.loads(d.get("proposed_characters") or "[]")
            d["confirmed_characters"] = json.loads(d.get("confirmed_characters") or "[]")
            return d

    # ====== 正文章节（v1.1: 含 hook_score / emotion_curve） ======

    def save_chapter(self, project_id: int, chapter_no: int, title: str,
                    content: str, review_score: float = 0.0,
                    review_detail: dict = None,
                    hook_score: float = None,
                    hook_review: dict = None,
                    hook_rewritten: bool = False,
                    emotion_curve: dict = None) -> int:
        word_count = len(content)
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO chapters (project_id, chapter_no, title, content, "
                "word_count, review_score, review_detail, hook_score, hook_review, "
                "hook_rewritten, emotion_curve) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(project_id, chapter_no) DO UPDATE SET "
                "title=excluded.title, content=excluded.content, "
                "word_count=excluded.word_count, review_score=excluded.review_score, "
                "review_detail=excluded.review_detail, "
                "hook_score=excluded.hook_score, hook_review=excluded.hook_review, "
                "hook_rewritten=excluded.hook_rewritten, "
                "emotion_curve=excluded.emotion_curve, "
                "updated_at=datetime('now', 'localtime')",
                (
                    project_id, chapter_no, title, content, word_count,
                    review_score,
                    json.dumps(review_detail or {}, ensure_ascii=False),
                    hook_score,
                    json.dumps(hook_review or {}, ensure_ascii=False),
                    1 if hook_rewritten else 0,
                    json.dumps(emotion_curve or {}, ensure_ascii=False),
                ),
            )
            self.log_event(project_id, "chapter_saved",
                          {"chapter_no": chapter_no, "word_count": word_count,
                           "hook_score": hook_score})
            return cur.lastrowid

    def get_chapter(self, project_id: int, chapter_no: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chapters WHERE project_id = ? AND chapter_no = ?",
                (project_id, chapter_no),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["review_detail"] = json.loads(d["review_detail"] or "{}")
            d["hook_review"] = json.loads(d.get("hook_review") or "{}")
            d["emotion_curve"] = json.loads(d.get("emotion_curve") or "{}")
            return d

    def list_chapters(self, project_id: int, limit: int = 100) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, project_id, chapter_no, title, word_count, "
                "review_score, hook_score, status, created_at "
                "FROM chapters WHERE project_id = ? "
                "ORDER BY chapter_no ASC LIMIT ?",
                (project_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # ====== 人物（v1.1: 含 voice_samples / locked_fields） ======

    def save_character(self, project_id: int, name: str, **kwargs) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO characters (project_id, name, role, age, gender, "
                "personality, ability, relationship, catchphrase, background, is_locked, "
                "locked_at_volume, locked_by_outline_id, locked_fields, voice_samples) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    project_id, name,
                    kwargs.get("role", "配角"),
                    kwargs.get("age", ""),
                    kwargs.get("gender", ""),
                    kwargs.get("personality", ""),
                    kwargs.get("ability", ""),
                    kwargs.get("relationship", ""),
                    kwargs.get("catchphrase", ""),
                    kwargs.get("background", ""),
                    1 if kwargs.get("is_locked", True) else 0,
                    kwargs.get("locked_at_volume"),
                    kwargs.get("locked_by_outline_id"),
                    json.dumps(kwargs.get("locked_fields", []), ensure_ascii=False),
                    json.dumps(kwargs.get("voice_samples", []), ensure_ascii=False),
                ),
            )
            return cur.lastrowid

    def update_character_voice(self, character_id: int, voice_samples: list) -> None:
        """更新角色的历史台词样本（用于 voice 一致性检测）"""
        with self._conn() as conn:
            conn.execute(
                "UPDATE characters SET voice_samples = ? WHERE id = ?",
                (json.dumps(voice_samples, ensure_ascii=False), character_id),
            )

    def check_character_lock(self, project_id: int, name: str,
                            new_fields: dict) -> Tuple[bool, list]:
        """
        检查修改是否违反锁定字段
        返回: (是否允许修改, 冲突字段列表)
        """
        with self._conn() as conn:
            row = conn.execute(
                "SELECT locked_fields FROM characters "
                "WHERE project_id = ? AND name = ? AND is_locked = 1",
                (project_id, name),
            ).fetchone()
            if not row:
                return True, []
            locked = json.loads(row["locked_fields"] or "[]")
            if not locked:
                return True, []
            conflicts = [f for f in locked if f in new_fields]
            return len(conflicts) == 0, conflicts

    def list_characters(self, project_id: int) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM characters WHERE project_id = ? ORDER BY id",
                (project_id,),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["locked_fields"] = json.loads(d.get("locked_fields") or "[]")
                d["voice_samples"] = json.loads(d.get("voice_samples") or "[]")
                result.append(d)
            return result

    # ====== 伏笔（v1.1: 含 expected_resolve_chapter / deadline_chapter / is_overdue） ======

    def add_foreshadowing(self, project_id: int, chapter_no_planted: int,
                         description: str, importance: str = "minor",
                         expected_resolve_chapter: int = None,
                         deadline_chapter: int = None) -> int:
        # 默认期望呼应章节 = 埋设章节 + 30
        if expected_resolve_chapter is None:
            expected_resolve_chapter = chapter_no_planted + 30
        # 默认 deadline = 埋设章节 + 80
        if deadline_chapter is None:
            deadline_chapter = chapter_no_planted + 80
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO foreshadowings (project_id, chapter_no_planted, "
                "description, importance, expected_resolve_chapter, deadline_chapter) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (project_id, chapter_no_planted, description, importance,
                 expected_resolve_chapter, deadline_chapter),
            )
            return cur.lastrowid

    def resolve_foreshadowing(self, project_id: int, foreshadow_id: int,
                             chapter_no_resolved: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE foreshadowings SET status='resolved', "
                "chapter_no_resolved=?, is_overdue=0 WHERE id=? AND project_id=?",
                (chapter_no_resolved, foreshadow_id, project_id),
            )

    def list_foreshadowings(self, project_id: int,
                           status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM foreshadowings WHERE project_id = ?"
        params: tuple = (project_id,)
        if status:
            sql += " AND status = ?"
            params = (project_id, status)
        sql += " ORDER BY chapter_no_planted"
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def update_overdue_foreshadowings(self, project_id: int,
                                     current_chapter: int) -> List[Dict[str, Any]]:
        """根据当前章节号更新伏笔超期状态，返回新超期的伏笔列表"""
        with self._conn() as conn:
            # 找出 deadline_chapter < current_chapter 但仍 open 且未标超期的
            rows = conn.execute(
                "SELECT * FROM foreshadowings "
                "WHERE project_id = ? AND status = 'open' "
                "AND is_overdue = 0 "
                "AND deadline_chapter < ?",
                (project_id, current_chapter),
            ).fetchall()
            newly_overdue = [dict(r) for r in rows]
            if newly_overdue:
                conn.execute(
                    "UPDATE foreshadowings SET is_overdue = 1 "
                    "WHERE project_id = ? AND status = 'open' "
                    "AND is_overdue = 0 AND deadline_chapter < ?",
                    (project_id, current_chapter),
                )
                for f in newly_overdue:
                    self.log_event(project_id, "foreshadowing_overdue", {
                        "fid": f["id"],
                        "planted": f["chapter_no_planted"],
                        "deadline": f["deadline_chapter"],
                        "current": current_chapter,
                    })
            return newly_overdue

    def list_overdue_foreshadowings(self, project_id: int) -> List[Dict[str, Any]]:
        """列出所有超期未呼应的伏笔"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM foreshadowings "
                "WHERE project_id = ? AND status = 'open' AND is_overdue = 1 "
                "ORDER BY deadline_chapter ASC",
                (project_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ====== 三层记忆 ======

    def save_memory(self, project_id: int, layer: str, category: str,
                   content: str, source_chapter: int = 0,
                   importance: float = 0.5) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO memories (project_id, layer, category, content, "
                "source_chapter, importance, last_accessed) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    project_id, layer, category, content, source_chapter,
                    importance,
                    time.strftime("%Y-%m-%d %H:%M:%S"),
                ),
            )
            return cur.lastrowid

    def list_memories(self, project_id: int, layer: Optional[str] = None,
                     category: Optional[str] = None,
                     include_archived: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM memories WHERE project_id = ?"
        params: list = [project_id]
        if layer:
            sql += " AND layer = ?"
            params.append(layer)
        if category:
            sql += " AND category = ?"
            params.append(category)
        if not include_archived:
            sql += " AND is_archived = 0"
        sql += " ORDER BY importance DESC, created_at DESC"
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    def archive_old_memories(self, project_id: int, before_chapter: int) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE memories SET is_archived = 1 "
                "WHERE project_id = ? AND layer = 'L1' "
                "AND source_chapter < ?",
                (project_id, before_chapter),
            )
            return cur.rowcount

    # ====== 断点续创 ======

    def save_checkpoint(self, project_id: int, step: str,
                       chapter_no: Optional[int], payload: dict) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO checkpoints (project_id, step, chapter_no, payload) "
                "VALUES (?, ?, ?, ?)",
                (project_id, step, chapter_no,
                 json.dumps(payload, ensure_ascii=False)),
            )
            return cur.lastrowid

    def load_latest_checkpoint(self, project_id: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM checkpoints WHERE project_id = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["payload"] = json.loads(d["payload"] or "{}")
            return d

    # ====== 范文知识库（v1.4: 全局共享 + 多特征字段） ======

    def save_reference(self, name: str, content: str, genre: str = "",
                      genres: list = None, author: str = "",
                      style_features: dict = None,
                      character_features: dict = None,
                      naming_features: dict = None,
                      outline_features: dict = None,
                      foreshadowing_features: dict = None,
                      mindmap_features: dict = None,
                      project_id: Optional[int] = None  # 兼容旧调用，v1.4 忽略
                      ) -> int:
        """v1.4: 所有范文全局共享，支持多特征字段"""
        if genres is None:
            genres = [genre] if genre else []
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO reference_corpus (name, genre, genres, author, "
                "content, style_features, character_features, naming_features, "
                "outline_features, foreshadowing_features, mindmap_features) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    name, genre,
                    json.dumps(genres, ensure_ascii=False),
                    author, content,
                    json.dumps(style_features or {}, ensure_ascii=False),
                    json.dumps(character_features or {}, ensure_ascii=False),
                    json.dumps(naming_features or {}, ensure_ascii=False),
                    json.dumps(outline_features or {}, ensure_ascii=False),
                    json.dumps(foreshadowing_features or {}, ensure_ascii=False),
                    json.dumps(mindmap_features or {}, ensure_ascii=False),
                ),
            )
            return cur.lastrowid

    def update_reference_features(self, ref_id: int, **features) -> None:
        """v1.4: 更新范文的多个特征字段（部分更新）"""
        allowed = ["style_features", "character_features", "naming_features",
                  "outline_features", "foreshadowing_features", "mindmap_features"]
        sets = []
        params = []
        for k, v in features.items():
            if k in allowed and v is not None:
                sets.append(f"{k} = ?")
                params.append(json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v)
        if not sets:
            return
        params.append(ref_id)
        with self._conn() as conn:
            conn.execute(
                f"UPDATE reference_corpus SET {', '.join(sets)} WHERE id = ?",
                tuple(params),
            )

    def list_references(self, project_id: Optional[int] = None,
                       include_global: bool = True) -> List[Dict[str, Any]]:
        """v1.4: 所有范文全局共享，列出全部"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, name, genre, genres, author, uploaded_at "
                "FROM reference_corpus "
                "ORDER BY uploaded_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_reference(self, ref_id: int) -> bool:
        """v1.4: 删除范文"""
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM reference_corpus WHERE id = ?", (ref_id,)
            )
            return cur.rowcount > 0

    def get_reference(self, ref_id: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM reference_corpus WHERE id = ?", (ref_id,)
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            for k in ["style_features", "character_features", "naming_features",
                     "outline_features", "foreshadowing_features", "mindmap_features"]:
                if k in d:
                    try:
                        d[k] = json.loads(d[k] or "{}")
                    except Exception:
                        d[k] = {}
            if "genres" in d:
                try:
                    d["genres"] = json.loads(d["genres"] or "[]")
                except Exception:
                    d["genres"] = []
            return d

    # v1.4: 项目重点关注范文
    def set_focused_references(self, project_id: int, ref_ids: list) -> None:
        """设置项目重点关注的范文 ID 列表"""
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET focused_references = ? WHERE id = ?",
                (json.dumps(ref_ids, ensure_ascii=False), project_id),
            )

    def get_focused_references(self, project_id: int) -> list:
        """获取项目重点关注的范文 ID 列表"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT focused_references FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            if not row:
                return []
            try:
                return json.loads(row["focused_references"] or "[]")
            except Exception:
                return []

    # v1.9: 写作限制
    def set_writing_rules(self, project_id: int, rules: list) -> None:
        """设置项目写作限制"""
        with self._conn() as conn:
            conn.execute(
                "UPDATE projects SET writing_rules = ? WHERE id = ?",
                (json.dumps(rules, ensure_ascii=False), project_id),
            )

    def get_writing_rules(self, project_id: int) -> list:
        """获取项目写作限制"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT writing_rules FROM projects WHERE id = ?",
                (project_id,),
            ).fetchone()
            if not row:
                return []
            try:
                return json.loads(row["writing_rules"] or "[]")
            except Exception:
                return []

    # ====== 事件流 ======

    def log_event(self, project_id: Optional[int], event_type: str,
                 detail: dict) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO events (project_id, event_type, detail) "
                "VALUES (?, ?, ?)",
                (project_id, event_type, json.dumps(detail, ensure_ascii=False)),
            )

    def list_events(self, project_id: int, limit: int = 50,
                   event_type: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM events WHERE project_id = ?"
        params: list = [project_id]
        if event_type:
            sql += " AND event_type = ?"
            params.append(event_type)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                try:
                    d["detail"] = json.loads(d["detail"] or "{}")
                except Exception:
                    d["detail"] = {}
                result.append(d)
            return result

    # ====== v1.1: LLM 用量追踪（成本预算与告警） ======

    def log_llm_usage(self, project_id: int, provider: str, model: str,
                     tier: str, module: str, chapter_no: int,
                     prompt_tokens: int, completion_tokens: int,
                     cost_cents: int, duration_ms: int) -> int:
        total = prompt_tokens + completion_tokens
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO llm_usage (project_id, provider, model, tier, module, "
                "chapter_no, prompt_tokens, completion_tokens, total_tokens, "
                "cost_cents, duration_ms) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, provider, model, tier, module, chapter_no,
                 prompt_tokens, completion_tokens, total, cost_cents, duration_ms),
            )
            return cur.lastrowid

    def get_llm_usage_summary(self, project_id: int,
                             days: int = 7) -> Dict[str, Any]:
        """获取近 N 天的 LLM 用量统计"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT provider, model, tier, module, "
                "SUM(prompt_tokens) as prompt_tokens, "
                "SUM(completion_tokens) as completion_tokens, "
                "SUM(total_tokens) as total_tokens, "
                "SUM(cost_cents) as cost_cents, "
                "COUNT(*) as call_count "
                "FROM llm_usage "
                "WHERE project_id = ? AND created_at >= "
                "datetime('now', ?) "
                "GROUP BY provider, model, tier, module "
                "ORDER BY cost_cents DESC",
                (project_id, f"-{days} days"),
            ).fetchall()
            today_rows = conn.execute(
                "SELECT SUM(cost_cents) as today_cost, COUNT(*) as today_calls "
                "FROM llm_usage "
                "WHERE project_id = ? AND created_at >= "
                "datetime('now', 'start of day')",
                (project_id,),
            ).fetchone()
            today_cost = today_rows["today_cost"] if today_rows and today_rows["today_cost"] else 0
            today_calls = today_rows["today_calls"] if today_rows and today_rows["today_calls"] else 0
            return {
                "by_provider": [dict(r) for r in rows],
                "today_cost_cents": today_cost,
                "today_calls": today_calls,
                "days": days,
            }

    def check_budget_exceeded(self, project_id: int) -> Tuple[bool, int, int]:
        """
        检查今日是否超出预算
        返回: (是否超限, 今日已用分, 预算分)
        """
        project = self.get_project(project_id)
        if not project:
            return False, 0, 0
        budget = project.get("daily_budget_cents", 1000)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT SUM(cost_cents) as today_cost "
                "FROM llm_usage "
                "WHERE project_id = ? AND created_at >= "
                "datetime('now', 'start of day')",
                (project_id,),
            ).fetchone()
            today_cost = row["today_cost"] if row and row["today_cost"] else 0
        return today_cost >= budget, today_cost, budget

    # ====== v1.1: 剧情事件因果图 ======

    def add_plot_event(self, project_id: int, chapter_no: int,
                     event_type: str, title: str,
                     description: str = "",
                     importance: str = "minor",
                     caused_by: list = None) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO plot_events (project_id, chapter_no, event_type, "
                "title, description, importance, caused_by) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project_id, chapter_no, event_type, title, description,
                 importance, json.dumps(caused_by or [], ensure_ascii=False)),
            )
            event_id = cur.lastrowid
            # 反向更新 caused_by 列表中的事件的 leads_to
            if caused_by:
                for cid in caused_by:
                    row = conn.execute(
                        "SELECT leads_to FROM plot_events WHERE id = ?",
                        (cid,),
                    ).fetchone()
                    if row:
                        leads = json.loads(row["leads_to"] or "[]")
                        if event_id not in leads:
                            leads.append(event_id)
                            conn.execute(
                                "UPDATE plot_events SET leads_to = ? WHERE id = ?",
                                (json.dumps(leads, ensure_ascii=False), cid),
                            )
            return event_id

    def resolve_plot_event(self, event_id: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE plot_events SET status = 'resolved' WHERE id = ?",
                (event_id,),
            )

    def list_plot_events(self, project_id: int,
                        status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM plot_events WHERE project_id = ?"
        params: list = [project_id]
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY chapter_no ASC"
        with self._conn() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["caused_by"] = json.loads(d.get("caused_by") or "[]")
                d["leads_to"] = json.loads(d.get("leads_to") or "[]")
                result.append(d)
            return result

    # ====== v1.1: 写作指纹增量学习 ======

    def save_style_fingerprint(self, project_id: int, chapter_no: int,
                              original_text: str, revised_text: str,
                              diff_summary: str = "",
                              fingerprint_data: dict = None) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO style_fingerprints (project_id, chapter_no, "
                "original_text, revised_text, diff_summary, fingerprint_data) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (project_id, chapter_no, original_text, revised_text,
                 diff_summary,
                 json.dumps(fingerprint_data or {}, ensure_ascii=False)),
            )
            return cur.lastrowid

    def mark_fingerprint_learned(self, fp_id: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE style_fingerprints SET learned = 1 WHERE id = ?",
                (fp_id,),
            )

    def list_unlearned_fingerprints(self, project_id: int,
                                   limit: int = 10) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM style_fingerprints "
                "WHERE project_id = ? AND learned = 0 "
                "ORDER BY chapter_no DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                try:
                    d["fingerprint_data"] = json.loads(d.get("fingerprint_data") or "{}")
                except Exception:
                    d["fingerprint_data"] = {}
                result.append(d)
            return result

    def list_fingerprints(self, project_id: int) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, project_id, chapter_no, diff_summary, learned, created_at "
                "FROM style_fingerprints WHERE project_id = ? "
                "ORDER BY chapter_no DESC",
                (project_id,),
            ).fetchall()
            return [dict(r) for r in rows]


def get_database(config: Optional[DatabaseConfig] = None) -> Database:
    if Database._instance is None:
        with Database._lock:
            if Database._instance is None:
                Database._instance = Database(config)
    return Database._instance
