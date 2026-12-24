"""
核心引擎 - 顶层封装（说明书 2.1 第 1 条：核心主引擎层）
将调度器、评审器、断点管理、记忆、文风、多 Agent 模块组装成统一 API
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ..config import ProjectConfig, get_config
from ..data import Database, Step, get_database, get_state_pool
from ..llm import LLMRouter
from .checkpoint import CheckpointManager
from .quality import ReviewReport, SevenDimReviewer
from .scheduler import (
    HITL_POINTS, WorkflowContext, WorkflowMode, WorkflowScheduler,
)

logger = logging.getLogger(__name__)


class Engine:
    """
    ainovel-agent 核心引擎

    整合：
    - WorkflowScheduler：流程调度（auto/semi/manual）
    - SevenDimReviewer：七维评审
    - CheckpointManager：断点续创
    - 插件槽：style / memory / agents（按需注入）

    使用：
        engine = Engine()
        engine.startup()
        ctx = engine.create_project(name="...", genre="...")
        engine.run_outline(ctx)
        engine.run_chapter(ctx, chapter_no=1, plot_points=[...])
    """

    def __init__(self, config_path: Optional[str] = None,
                llm: Optional[LLMRouter] = None,
                db: Optional[Database] = None):
        # 触发全局配置加载
        if config_path:
            from ..config import reset_config, get_config as _gc
            reset_config()
            import os
            os.environ["AINOVEL_CONFIG"] = config_path
            _gc(config_path)

        self.llm = llm or LLMRouter()
        self.db = db or get_database()
        self.state_pool = get_state_pool()
        self.scheduler = WorkflowScheduler(self.llm, self.db)
        self.reviewer = SevenDimReviewer(self.llm)
        self.checkpoint_mgr = CheckpointManager(self.db)
        # 插件槽（按需注入）
        self._style_plugin = None
        self._memory_plugin = None
        self._agent_plugin = None
        self._ready = False

    # ============ 生命周期 ============

    def startup(self) -> None:
        """初始化所有插件（按需启用）"""
        from ..config import get_config
        cfg = get_config()

        # 按模块开关装载
        if cfg.model_router.enabled_modules.get("memory", True):
            try:
                from ..memory import MemoryPlugin
                self._memory_plugin = MemoryPlugin(self.db, self.llm)
                self.scheduler.memory_plugin = self._memory_plugin
                logger.info("✓ 记忆插件已装载（Morpheus 等价实现）")
            except Exception as e:
                logger.warning(f"记忆插件装载失败: {e}")

        if cfg.model_router.enabled_modules.get("style", True):
            try:
                from ..style import StylePlugin
                self._style_plugin = StylePlugin(self.db, self.llm)
                self.scheduler.style_plugin = self._style_plugin
                logger.info("✓ 文风插件已装载（novel-harness 等价实现）")
            except Exception as e:
                logger.warning(f"文风插件装载失败: {e}")

        if cfg.model_router.enabled_modules.get("agent_pipeline", True):
            try:
                from ..agents import AgentPipeline
                self._agent_plugin = AgentPipeline(self.llm, self.db)
                self.scheduler.agent_plugin = self._agent_plugin
                logger.info("✓ 多 Agent 流水线已装载（Mo-Shen 等价实现）")
            except Exception as e:
                logger.warning(f"多 Agent 插件装载失败: {e}")

        self._ready = True
        logger.info("🚀 ainovel-agent 引擎已就绪")

    def shutdown(self) -> None:
        """关闭引擎，释放资源"""
        self._ready = False
        logger.info("引擎已关闭")

    # ============ 项目管理 ============

    def create_project(self, name: str, genre: str = "仙侠", **kwargs) -> WorkflowContext:
        """新建项目"""
        from ..config import ProjectConfig
        cfg = get_config().default_project
        cfg.name = name
        cfg.genre = genre
        for k, v in kwargs.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
        pid = self.db.create_project(name, genre, **kwargs)
        ctx = WorkflowContext(
            project_id=pid,
            project_cfg=cfg,
            mode=WorkflowMode(cfg.workflow_mode),
        )
        return ctx

    def load_project(self, project_id: int) -> Optional[WorkflowContext]:
        """加载已有项目"""
        p = self.db.get_project(project_id)
        if not p:
            return None
        # v1.4: 解析 genres
        import json
        try:
            genres = json.loads(p.get("genres") or "[]")
        except Exception:
            genres = []
        if not genres:
            genres = [p["genre"]] if p.get("genre") else ["仙侠"]
        try:
            focused_refs = json.loads(p.get("focused_references") or "[]")
        except Exception:
            focused_refs = []
        # v1.9: 解析 writing_rules
        try:
            writing_rules = json.loads(p.get("writing_rules") or "[]")
        except Exception:
            writing_rules = []
        cfg = ProjectConfig(
            name=p["name"], genre=genres[0] if genres else "仙侠",
            genres=genres,
            romance_type=p.get("romance_type") or "无情感线",
            target_words=p["target_words"], chapter_words=p["chapter_words"],
            plot_pace=p["plot_pace"], style_intensity=p["style_intensity"],
            review_strictness=p["review_strictness"],
            workflow_mode=p["workflow_mode"],
            focused_references=focused_refs,
            writing_rules=writing_rules,
        )
        ctx = WorkflowContext(
            project_id=project_id, project_cfg=cfg,
            mode=WorkflowMode(cfg.workflow_mode),
        )
        # 加载最新断点
        ckpt = self.checkpoint_mgr.load_latest(project_id)
        if ckpt:
            ctx.current_volume = ckpt.payload.get("current_volume", 1)
            ctx.current_chapter = ckpt.payload.get("current_chapter", 0)
        return ctx

    def list_projects(self) -> List[Dict[str, Any]]:
        return self.db.list_projects()

    # ============ 创作流程 API ============

    def run_worldview(self, ctx: WorkflowContext) -> str:
        """生成世界观"""
        return self.scheduler.generate_worldview(ctx)

    def run_outline(self, ctx: WorkflowContext) -> str:
        """生成大纲（触发 HITL 审核）"""
        return self.scheduler.generate_outline(ctx)

    def run_chapter(self, ctx: WorkflowContext, chapter_no: int,
                   plot_points: List[str],
                   prev_chapter_tail: str = "",
                   foreshadowings: Optional[List[str]] = None,
                   do_review: bool = True,
                   do_revise: bool = True) -> Dict[str, Any]:
        """完整单章创作流程：细纲→正文→评审→修正"""
        # 1. 细纲
        chapter_outline = self.scheduler.generate_chapter_outline(
            ctx, chapter_no, plot_points, prev_chapter_tail, foreshadowings,
        )
        # 2. 记忆摘要（如启用）
        memory_summary = ""
        if self._memory_plugin:
            memory_summary = self._memory_plugin.retrieve_relevant_memory(
                ctx.project_id, chapter_no, chapter_outline,
            )
        # 3. 正文
        chapter_content = self.scheduler.write_chapter(
            ctx, chapter_no, chapter_outline,
            memory_summary=memory_summary,
        )
        # 4. 评审
        review = None
        if do_review:
            ctx_summary = memory_summary
            if self._memory_plugin:
                ctx_summary = self._memory_plugin.build_context_summary(
                    ctx.project_id,
                )
            review = self.scheduler.review_chapter(
                ctx, chapter_no, chapter_content, ctx_summary,
            )
        # 5. 修正（若未通过）
        revised_content = chapter_content
        if do_revise and review and not review.passed:
            revised_content = self.scheduler.revise_chapter(
                ctx, chapter_no, chapter_content, review,
            )
        # 6. 显式保存断点
        self.scheduler.save_checkpoint(ctx)
        return {
            "chapter_no": chapter_no,
            "chapter_outline": chapter_outline,
            "chapter_content": revised_content,
            "review": review.to_dict() if review else None,
            "word_count": len(revised_content),
        }

    def resume_project(self, project_id: int) -> Dict[str, Any]:
        """从断点恢复"""
        return self.scheduler.resume(project_id)

    # ============ HITL 人工介入 ============

    def register_hitl_callback(self, callback) -> None:
        """注册 HITL 回调（UI 用于弹窗）"""
        self.scheduler.register_hitl_callback(callback)

    def approve_hitl(self, project_id: int,
                    modifications: Optional[dict] = None) -> dict:
        """人工审核通过"""
        return self.state_pool.approve_hitl(project_id, modifications)

    def reject_hitl(self, project_id: int, reason: str = "") -> dict:
        """人工驳回"""
        return self.state_pool.reject_hitl(project_id, reason)

    def get_pending_hitl(self, project_id: int) -> Optional[dict]:
        """获取待审核内容"""
        state = self.state_pool.get_state(project_id)
        return state.pending_review

    # ============ v1.6: 世界观交互式生成 ============

    def generate_worldview_candidates(self, project_id: int,
                                       count: int = 3) -> list:
        """v1.6: 生成多个世界观候选（1-2 句话总结）"""
        ctx = self.load_project(project_id)
        if not ctx:
            return []
        return self.scheduler.generate_worldview_candidates(ctx, count)

    def expand_worldview(self, project_id: int,
                         selected_summaries: list) -> str:
        """v1.6: 对选中的世界观候选进行详细补充"""
        ctx = self.load_project(project_id)
        if not ctx:
            return ""
        return self.scheduler.expand_worldview(ctx, selected_summaries)

    def suggest_worldview_modifications(self, project_id: int,
                                        worldview: str,
                                        user_feedback: str = "") -> str:
        """v1.6: 对世界观提供建议修改"""
        ctx = self.load_project(project_id)
        if not ctx:
            return ""
        return self.scheduler.suggest_worldview_modifications(
            ctx, worldview, user_feedback,
        )

    def merge_worldviews(self, project_id: int, worldviews: list) -> str:
        """v1.6: 融合多个世界观"""
        ctx = self.load_project(project_id)
        if not ctx:
            return ""
        return self.scheduler.merge_worldviews(ctx, worldviews)

    # ============ v1.7: 确认存入记忆库 ============

    def confirm_worldview(self, project_id: int, worldview: str) -> str:
        """
        v1.7: 确认世界观（AI 生成或人工填入），写入 L3 记忆
        后续大纲/细纲/正文生成时严格遵循此世界观
        """
        ctx = self.load_project(project_id)
        if not ctx:
            return f"❌ 项目不存在: {project_id}"
        if not worldview or not worldview.strip():
            return "❌ 世界观内容不能为空"
        ctx.worldview = worldview.strip()
        # 写入 L3 长期记忆
        if self.memory_plugin:
            self.memory_plugin.save_worldview(project_id, worldview.strip())
        self.db.log_event(project_id, "worldview_confirmed",
                         {"length": len(worldview)})
        return f"✓ 世界观已确认并存入记忆库（{len(worldview)} 字），后续创作将严格遵循"

    def confirm_outline(self, project_id: int, outline: str) -> str:
        """
        v1.7: 确认大纲（AI 生成或人工填入），存入数据库 + L3 记忆
        后续细纲/正文生成时严格遵循此大纲
        """
        ctx = self.load_project(project_id)
        if not ctx:
            return f"❌ 项目不存在: {project_id}"
        if not outline or not outline.strip():
            return "❌ 大纲内容不能为空"
        ctx.outline = outline.strip()
        # 存入数据库
        self.db.save_outline(
            project_id=project_id,
            volume=ctx.current_volume,
            arc=f"卷{ctx.current_volume}主弧",
            chapter_start=1, chapter_end=50,
            content=outline.strip(),
        )
        # 写入 L3 长期记忆
        if self.memory_plugin:
            self.db.save_memory(
                project_id=project_id,
                layer="L3", category="plot",
                content=f"【已确认大纲】\n{outline.strip()[:2000]}",
                source_chapter=0, importance=1.0,
            )
        self.db.log_event(project_id, "outline_confirmed",
                         {"length": len(outline)})
        return f"✓ 大纲已确认并存入记忆库（{len(outline)} 字），后续创作将严格遵循"

    def get_confirmed_worldview(self, project_id: int) -> str:
        """v1.7: 获取已确认的世界观（从 L3 记忆读取）"""
        if self.memory_plugin:
            return self.memory_plugin.get_worldview(project_id) or ""
        return ""

    def get_confirmed_outline(self, project_id: int) -> str:
        """v1.7: 获取已确认的大纲（从数据库读取最新）"""
        outline = self.db.get_latest_outline(project_id)
        if outline:
            return outline.get("content", "")
        return ""

    # ============ v1.9: 写作限制 ============

    def get_writing_rules(self, project_id: int) -> list:
        """v1.9: 获取项目写作限制"""
        return self.db.get_writing_rules(project_id)

    def set_writing_rules(self, project_id: int, rules: list) -> None:
        """v1.9: 设置项目写作限制"""
        self.db.set_writing_rules(project_id, rules)

    # ============ v1.6: 大纲/细纲建议修改 ============

    def suggest_outline_modifications(self, project_id: int,
                                      outline: str,
                                      user_feedback: str = "") -> str:
        """v1.6: 对大纲提供建议修改"""
        ctx = self.load_project(project_id)
        if not ctx:
            return ""
        return self.scheduler.suggest_outline_modifications(
            ctx, outline, user_feedback,
        )

    def suggest_chapter_outline_modifications(self, project_id: int,
                                               chapter_no: int,
                                               chapter_outline: str,
                                               user_feedback: str = "") -> str:
        """v1.6: 对细纲提供建议修改"""
        ctx = self.load_project(project_id)
        if not ctx:
            return ""
        return self.scheduler.suggest_chapter_outline_modifications(
            ctx, chapter_no, chapter_outline, user_feedback,
        )

    # ============ v1.6: 范文重新识别 ============

    def reidentify_corpus(self, ref_id: int) -> bool:
        """v1.6: 重新识别单篇范文的题材/作者"""
        if self._style_plugin:
            return self._style_plugin.reidentify_corpus(ref_id)
        return False

    def reidentify_all_unidentified_corpus(self) -> dict:
        """v1.6: 批量重新识别所有未识别的范文"""
        if self._style_plugin:
            return self._style_plugin.reidentify_all_unidentified()
        return {"success": 0, "failed": 0, "total": 0, "details": []}

    def check_unidentified_corpus(self) -> list:
        """v1.6: 检查哪些范文未识别"""
        if self._style_plugin:
            return self._style_plugin.check_unidentified_corpus()
        return []

    # ============ v1.1: 人设确认（细纲同步生成 → HITL → 写入 L3） ============

    def confirm_chapter_characters(self, project_id: int, chapter_no: int,
                                    confirmed: list) -> None:
        """v1.1: 人工确认本章人设提案后，写入 L3 记忆"""
        ctx = self.load_project(project_id)
        if not ctx:
            raise RuntimeError(f"项目不存在: {project_id}")
        self.scheduler.confirm_chapter_characters(ctx, chapter_no, confirmed)

    def get_proposed_characters(self, project_id: int,
                                chapter_no: int) -> list:
        """v1.1: 获取本章细纲生成的人设提案"""
        co = self.db.get_chapter_outline(project_id, chapter_no)
        if not co:
            return []
        return co.get("proposed_characters", [])

    # ============ v1.1: 写作指纹增量学习 ============

    def learn_from_user_edit(self, project_id: int, chapter_no: int,
                            original_text: str, revised_text: str) -> int:
        """v1.1: 用户编辑正文后调用，增量学习写作指纹"""
        if not self._style_plugin:
            return 0
        return self._style_plugin.learn_from_user_edit(
            project_id, chapter_no, original_text, revised_text,
        )

    def list_fingerprints(self, project_id: int) -> list:
        """v1.1: 列出项目的写作指纹历史"""
        if not self._style_plugin:
            return []
        return self._style_plugin.list_fingerprints(project_id)

    # ============ v1.1: 伏笔倒计时查询 ============

    def list_overdue_foreshadowings(self, project_id: int) -> list:
        """v1.1: 列出所有超期未呼应的伏笔"""
        return self.db.list_overdue_foreshadowings(project_id)

    def update_foreshadow_countdown(self, project_id: int,
                                    current_chapter: int) -> list:
        """v1.1: 根据当前章节更新伏笔超期状态，返回新超期的伏笔"""
        return self.db.update_overdue_foreshadowings(project_id, current_chapter)

    # ============ v1.1: 情感曲线查询 ============

    def get_emotion_curves(self, project_id: int) -> list:
        """v1.1: 获取所有章节的情感曲线，用于 WebUI 折线图"""
        chapters = self.db.list_chapters(project_id)
        result = []
        for ch in chapters:
            full = self.db.get_chapter(project_id, ch["chapter_no"])
            if full and full.get("emotion_curve"):
                ec = full["emotion_curve"]
                result.append({
                    "chapter_no": ch["chapter_no"],
                    "scores": ec.get("scores", {}),
                    "hook_score": full.get("hook_score", 0),
                    "review_score": ch.get("review_score", 0),
                })
        return result

    # ============ v1.1: LLM 用量与预算 ============

    def get_llm_usage_summary(self, project_id: int,
                             days: int = 7) -> dict:
        """v1.1: 获取近 N 天 LLM 用量统计"""
        return self.db.get_llm_usage_summary(project_id, days)

    def check_budget_exceeded(self, project_id: int) -> tuple:
        """v1.1: 检查今日 LLM 预算是否超限"""
        return self.db.check_budget_exceeded(project_id)

    def set_project_daily_budget(self, project_id: int,
                                 budget_cents: int) -> None:
        """v1.1: 设置项目每日 LLM 预算（单位：分）"""
        with self.db._conn() as conn:
            conn.execute(
                "UPDATE projects SET daily_budget_cents = ? WHERE id = ?",
                (budget_cents, project_id),
            )

    # ============ v1.1: 创作会话回放 ============

    def list_events(self, project_id: int, limit: int = 100,
                    event_type: Optional[str] = None) -> list:
        """v1.1: 列出项目的创作事件流，用于回放"""
        return self.db.list_events(project_id, limit, event_type)

    # ============ v1.1: 剧情事件因果图 ============

    def add_plot_event(self, project_id: int, chapter_no: int,
                      event_type: str, title: str,
                      description: str = "",
                      importance: str = "minor",
                      caused_by: list = None) -> int:
        """v1.1: 添加剧情事件"""
        if self._memory_plugin:
            return self._memory_plugin.add_plot_event(
                project_id, chapter_no, event_type, title,
                description, importance, caused_by,
            )
        return self.db.add_plot_event(
            project_id, chapter_no, event_type, title,
            description, importance, caused_by,
        )

    def list_plot_events(self, project_id: int,
                        status: Optional[str] = None) -> list:
        """v1.1: 列出剧情事件"""
        if self._memory_plugin:
            return self._memory_plugin.list_plot_events(project_id, status)
        return self.db.list_plot_events(project_id, status)

    def build_plot_mermaid(self, project_id: int) -> str:
        """v1.1: 生成剧情事件因果图的 Mermaid 代码"""
        if self._memory_plugin:
            return self._memory_plugin.build_plot_mermaid(project_id)
        return "（记忆插件未启用）"

    def resolve_plot_event(self, event_id: int) -> None:
        """v1.1: 标记剧情事件已解决"""
        if self._memory_plugin:
            self._memory_plugin.resolve_plot_event(event_id)
        else:
            self.db.resolve_plot_event(event_id)

    # ============ 插件访问 ============

    @property
    def style_plugin(self):
        return self._style_plugin

    @property
    def memory_plugin(self):
        return self._memory_plugin

    @property
    def agent_plugin(self):
        return self._agent_plugin
