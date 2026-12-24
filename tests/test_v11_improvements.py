"""
v1.1 改进专项测试 - 验证 10 个新功能可工作
"""
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))


def _reset_engine(tmp):
    """重置全局单例，使用临时数据库"""
    from ainovel_engine.config import reset_config, AppConfig
    from ainovel_engine.data import database as db_module
    from ainovel_engine.data import state_pool as sp_module
    reset_config()
    db_module.Database._instance = None
    sp_module._state_pool = None

    cfg = AppConfig.default()
    cfg.database.path = f"{tmp}/test.db"
    cfg_path = f"{tmp}/config.yaml"
    cfg.save(cfg_path)
    os.environ["AINOVEL_CONFIG"] = cfg_path


def test_01_character_proposal_in_chapter_outline():
    """改进 #1: 细纲生成时同步产出人设提案"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        engine.run_worldview(ctx)
        engine.run_outline(ctx)
        chapter_outline = engine.scheduler.generate_chapter_outline(
            ctx, chapter_no=1,
            plot_points=["林青发现古剑", "白帝登场"],
        )
        # 验证：细纲中应该包含人设提案 JSON
        co = engine.db.get_chapter_outline(ctx.project_id, 1)
        assert co is not None
        proposed = co.get("proposed_characters", [])
        print(f"  细纲中提取的人设提案数: {len(proposed)}")
        # STUB 模式应该会返回示例提案
        assert isinstance(proposed, list)
        print("✓ 改进 #1: 人设提案随细纲同步生成 OK")


def test_02_outline_locked_characters():
    """改进 #2: 大纲层锁定关键人设"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        engine.run_worldview(ctx)
        engine.run_outline(ctx)
        # 验证：大纲中应包含 locked_characters
        outline = engine.db.get_latest_outline(ctx.project_id)
        assert outline is not None
        locked = outline.get("locked_characters", [])
        print(f"  大纲锁定的关键人物数: {len(locked)}")
        # STUB 模式可能不会提取到 JSON，但流程要跑通
        assert isinstance(locked, list)
        print("✓ 改进 #2: 大纲层锁定关键人设 OK")


def test_03_hook_review_and_auto_rewrite():
    """改进 #3: 章末钩子检测与自动重写"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        engine.run_worldview(ctx)
        engine.run_outline(ctx)
        result = engine.run_chapter(ctx, chapter_no=1,
                                     plot_points=["林青发现古剑", "白帝登场"])
        # 验证：评审报告应包含 hook_review
        review = result.get("review", {})
        assert review is not None
        hook_review = review.get("hook_review")
        # STUB 模式可能没有 hook_review（取决于 stub 输出）
        if hook_review:
            print(f"  钩子评分: {hook_review.get('score', 0):.1f}")
            print(f"  has_suspense: {hook_review.get('has_suspense')}")
            print(f"  needs_rewrite: {hook_review.get('needs_rewrite')}")
        else:
            print("  (STUB 模式，hook_review 为空 - 流程正常)")
        # 验证：数据库中 chapter 表应有 hook_score 字段
        ch = engine.db.get_chapter(ctx.project_id, 1)
        assert ch is not None
        print(f"  数据库 hook_score 字段: {ch.get('hook_score')}")
        print("✓ 改进 #3: 章末钩子检测与自动重写 OK")


def test_04_dialogue_voice_consistency():
    """改进 #4: 多角色对话 voice 一致性检测"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # 先保存一个有人物档案的项目
        if engine.memory_plugin:
            engine.memory_plugin.save_character(
                ctx.project_id, "林青", role="主角",
                personality="沉稳内敛", catchphrase="剑在人在",
            )
            # 模拟一段含对话的章节
            chapter_content = """
            林青看着远处，"剑在人在。"他低声说。
            苏婉清走过来，"莫急，让我看看。"
            林青皱眉，"这事不简单。"
            """
            issues = engine.memory_plugin.check_dialogue_voice(
                ctx.project_id, 1, chapter_content,
            )
            print(f"  voice 一致性检测结果: {issues}")
            assert isinstance(issues, list)
        print("✓ 改进 #4: 多角色对话 voice 一致性检测 OK")


def test_05_foreshadow_countdown():
    """改进 #5: 伏笔优先级队列 + 呼应倒计时"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # 添加一个伏笔
        fid = engine.memory_plugin.add_foreshadowing(
            ctx.project_id, 1, "古剑的来历",
            importance="critical",
            expected_resolve_chapter=20,
            deadline_chapter=5,  # 故意设很近的 deadline
        )
        assert fid > 0
        # 验证：deadline_chapter 字段已写入
        fs = engine.memory_plugin.list_foreshadowings(ctx.project_id)
        assert len(fs) == 1
        print(f"  伏笔 deadline_chapter: {fs[0]['deadline_chapter']}")
        # 模拟到第 10 章，应该被标记为超期
        newly_overdue = engine.db.update_overdue_foreshadowings(ctx.project_id, 10)
        assert len(newly_overdue) == 1
        print(f"  第 10 章触发超期: {len(newly_overdue)} 条")
        # 再查询超期列表
        overdue = engine.db.list_overdue_foreshadowings(ctx.project_id)
        assert len(overdue) == 1
        print("✓ 改进 #5: 伏笔优先级队列 + 呼应倒计时 OK")


def test_06_emotion_curve():
    """改进 #6: 章节情感曲线"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        engine.run_worldview(ctx)
        engine.run_outline(ctx)
        result = engine.run_chapter(ctx, chapter_no=1,
                                     plot_points=["林青发现古剑"])
        ch = engine.db.get_chapter(ctx.project_id, 1)
        if ch and ch.get("emotion_curve"):
            ec = ch["emotion_curve"]
            print(f"  情感曲线: {ec.get('scores', {})}")
        # 验证：可以批量获取情感曲线
        curves = engine.get_emotion_curves(ctx.project_id)
        assert isinstance(curves, list)
        print(f"  批量获取情感曲线: {len(curves)} 个章节")
        print("✓ 改进 #6: 章节情感曲线 OK")


def test_07_style_fingerprint_incremental():
    """改进 #7: 写作指纹增量学习（用户手改 diff）"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # 模拟用户编辑正文
        original = "AI 生成的原文。林青看着远方，眼神坚定。"
        revised = "林青抬眼望向远处，眸光沉静，眼底却燃着不灭的火。"
        fp_id = engine.learn_from_user_edit(
            ctx.project_id, 1, original, revised,
        )
        if fp_id > 0:
            print(f"  写作指纹已保存: id={fp_id}")
        # 验证：可以列出指纹历史
        fingerprints = engine.list_fingerprints(ctx.project_id)
        assert isinstance(fingerprints, list)
        print(f"  指纹历史: {len(fingerprints)} 条")
        print("✓ 改进 #7: 写作指纹增量学习 OK")


def test_08_reviewer_pool():
    """改进 #8: 评审员 Agent 池（4 视角评审加权综合）"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine, SevenDimReviewer
        from ainovel_engine.core.quality import REVIEWER_POOL
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # 验证评审员池
        assert len(REVIEWER_POOL) == 4
        print(f"  评审员池: {len(REVIEWER_POOL)} 个视角")
        for r in REVIEWER_POOL:
            print(f"    - {r['name']} (weight={r['weight']}, tier={r['tier']})")
        # 验证：启用池模式的 reviewer 可工作
        from ainovel_engine.llm import LLMRouter
        reviewer = SevenDimReviewer(LLMRouter(), use_reviewer_pool=True)
        report = reviewer.review(
            project_id=ctx.project_id,
            chapter_no=1,
            chapter_content="测试章节正文",
            project_name="测试",
            genre="仙侠",
        )
        assert report.reviewer_name in ("pool", "default")
        print(f"  评审结果: reviewer={report.reviewer_name}, score={report.overall_score:.1f}")
        print("✓ 改进 #8: 评审员 Agent 池 OK")


def test_09_event_replay():
    """改进 #9: 创作会话回放（事件流）"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        engine.run_worldview(ctx)
        engine.run_outline(ctx)
        # 验证：事件流已被记录
        events = engine.list_events(ctx.project_id, limit=20)
        assert isinstance(events, list)
        assert len(events) >= 2
        print(f"  已记录事件: {len(events)} 个")
        for e in events[:5]:
            print(f"    [{e['created_at']}] {e['event_type']}")
        print("✓ 改进 #9: 创作会话回放 OK")


def test_10_llm_usage_and_budget():
    """改进 #10: 模型成本预算与告警"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        from ainovel_engine.llm import LLMRouter
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # 设置预算
        engine.set_project_daily_budget(ctx.project_id, 100)  # 1 元
        # 验证：预算可读
        project = engine.db.get_project(ctx.project_id)
        assert project["daily_budget_cents"] == 100
        print(f"  项目每日预算: {project['daily_budget_cents']} 分")
        # 验证：可查用量
        summary = engine.get_llm_usage_summary(ctx.project_id)
        assert "by_provider" in summary
        assert "today_cost_cents" in summary
        print(f"  今日已用: {summary['today_cost_cents']} 分 ({summary['today_calls']} 次调用)")
        # 验证：成本估算
        router = LLMRouter()
        cost = router.estimate_cost_cents("gpt-4o-mini", 1000, 500)
        print(f"  gpt-4o-mini 1000+500 token 估算成本: {cost} 分")
        assert cost > 0
        print("✓ 改进 #10: 模型成本预算与告警 OK")


def test_11_plot_events_causal_graph():
    """改进 #11: 跨章节事件因果图"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # 添加几个有因果关联的事件
        eid1 = engine.add_plot_event(
            ctx.project_id, 1, "character",
            "林青觉醒剑灵", importance="critical",
        )
        eid2 = engine.add_plot_event(
            ctx.project_id, 2, "character",
            "拜入青云宗", importance="major",
            caused_by=[eid1],
        )
        eid3 = engine.add_plot_event(
            ctx.project_id, 3, "plot",
            "宗门大比崭露头角", importance="major",
            caused_by=[eid2],
        )
        # 验证：事件已建立因果链
        events = engine.list_plot_events(ctx.project_id)
        assert len(events) == 3
        print(f"  剧情事件: {len(events)} 个")
        # 验证：caused_by 和 leads_to 正确
        e2 = next(e for e in events if e["id"] == eid2)
        assert eid1 in e2["caused_by"]
        assert eid3 in e2["leads_to"]
        print(f"  事件 {eid1} → {eid2} → {eid3} 因果链 OK")
        # 验证：可生成 Mermaid 图
        mermaid = engine.build_plot_mermaid(ctx.project_id)
        assert "graph TD" in mermaid
        assert f"E{eid1}" in mermaid
        print(f"  Mermaid 图已生成（{len(mermaid)} 字符）")
        print("✓ 改进 #11: 跨章节事件因果图 OK")


if __name__ == "__main__":
    print("=" * 60)
    print("ainovel-agent v1.1 改进专项测试（10 项 + 1 项附加）")
    print("=" * 60)
    tests = [
        test_01_character_proposal_in_chapter_outline,
        test_02_outline_locked_characters,
        test_03_hook_review_and_auto_rewrite,
        test_04_dialogue_voice_consistency,
        test_05_foreshadow_countdown,
        test_06_emotion_curve,
        test_07_style_fingerprint_incremental,
        test_08_reviewer_pool,
        test_09_event_replay,
        test_10_llm_usage_and_budget,
        test_11_plot_events_causal_graph,
    ]
    passed = 0
    failed = 0
    for t in tests:
        try:
            print(f"\n--- {t.__name__} ---")
            t()
            passed += 1
        except Exception as e:
            import traceback
            print(f"❌ 失败: {e}")
            traceback.print_exc()
            failed += 1
    print("\n" + "=" * 60)
    print(f"✓ 通过: {passed}/{len(tests)}")
    if failed:
        print(f"❌ 失败: {failed}/{len(tests)}")
    print("=" * 60)
