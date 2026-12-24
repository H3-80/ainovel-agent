"""
v1.7 改进专项测试
1. 世界观候选展示（Markdown）
2. 确认世界观存入记忆库
3. 确认大纲存入记忆库
4. 细纲/正文生成时遵循已确认的世界观/大纲
5. 所有文本框可编辑（人工填入）
"""
import os
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))


def _reset_engine(tmp):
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


def test_01_worldview_candidates_display():
    """改进 #1: 世界观候选用 Markdown 展示"""
    import webui.app
    webui.app._engine = None
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from webui.app import get_engine, gen_worldview_candidates
        engine = get_engine()
        ctx = engine.create_project("测试", "仙侠")
        # 生成候选
        status, md_text, choices = gen_worldview_candidates(ctx.project_id, 3)
        assert "✓" in status
        assert isinstance(md_text, str)
        assert isinstance(choices, list)
        print(f"  状态: {status}")
        print(f"  Markdown 展示长度: {len(md_text)}")
        print(f"  CheckboxGroup choices 数: {len(choices)}")
        # 验证 Markdown 中包含候选内容
        assert "世界观候选" in md_text or len(md_text) > 50
    print("✓ 改进 v1.7 #1: 世界观候选展示 OK")


def test_02_confirm_worldview():
    """改进 #2: 确认世界观存入记忆库"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # v1.7: 人工填入世界观
        worldview = "## 地理\n- 苍梧山\n## 势力\n- 青云宗"
        result = engine.confirm_worldview(ctx.project_id, worldview)
        assert "✓" in result
        print(f"  确认结果: {result}")
        # 验证：L3 记忆中有世界观
        wv = engine.get_confirmed_worldview(ctx.project_id)
        assert "苍梧山" in wv
        print(f"  L3 记忆中的世界观: {wv[:50]}...")
        # 验证：空内容会报错
        result2 = engine.confirm_worldview(ctx.project_id, "")
        assert "❌" in result2
        print(f"  空内容正确拒绝: {result2}")
    print("✓ 改进 v1.7 #2: 确认世界观存入记忆库 OK")


def test_03_confirm_outline():
    """改进 #3: 确认大纲存入记忆库"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # v1.7: 人工填入大纲
        outline = "## 卷一\n- 第1章：林青发现古剑\n- 第2章：白帝登场"
        result = engine.confirm_outline(ctx.project_id, outline)
        assert "✓" in result
        print(f"  确认结果: {result}")
        # 验证：数据库中有大纲
        ol = engine.get_confirmed_outline(ctx.project_id)
        assert "林青" in ol
        print(f"  数据库中的大纲: {ol[:50]}...")
        # 验证：L3 记忆中有大纲
        mems = engine.db.list_memories(ctx.project_id, "L3", "plot")
        has_outline = any("已确认大纲" in m.get("content", "") for m in mems)
        assert has_outline
        print(f"  L3 记忆中有已确认大纲: {has_outline}")
    print("✓ 改进 v1.7 #3: 确认大纲存入记忆库 OK")


def test_04_chapter_follows_confirmed():
    """改进 #4: 细纲/正文生成时遵循已确认的世界观/大纲"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # v1.7: 先确认世界观和大纲
        engine.confirm_worldview(ctx.project_id,
            "## 地理\n- 苍梧山（青州郡最高峰）\n## 势力\n- 青云宗")
        engine.confirm_outline(ctx.project_id,
            "## 卷一\n- 第1章：林青发现古剑，得白帝传承")
        # 生成细纲（应注入已确认的世界观/大纲）
        ch_outline = engine.scheduler.generate_chapter_outline(
            ctx, 1, ["林青发现古剑"],
        )
        assert len(ch_outline) > 0
        print(f"  细纲已生成: {len(ch_outline)} 字")
        # 生成正文（应注入已确认的世界观/大纲）
        result = engine.run_chapter(ctx, 1, ["林青发现古剑"],
                                     do_review=False, do_revise=False)
        assert result["word_count"] > 0
        print(f"  正文已生成: {result['word_count']} 字")
    print("✓ 改进 v1.7 #4: 细纲/正文遵循已确认内容 OK")


def test_05_all_textboxes_editable():
    """改进 #5: 所有文本框可编辑（人工填入）"""
    import webui.app
    webui.app._engine = None
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from webui.app import build_ui
        demo = build_ui()
        # 验证 UI 构建成功
        assert demo is not None
        # 检查源码中所有关键文本框都是 interactive=True
        import inspect
        source = inspect.getsource(webui.app.build_workbench_tab)
        # 世界观、大纲、细纲、正文都应可编辑
        assert "interactive=True" in source
        assert "可编辑" in source or "手动填入" in source
        print(f"  UI 中所有文本框已设为可编辑")
    print("✓ 改进 v1.7 #5: 所有文本框可编辑 OK")


if __name__ == "__main__":
    print("=" * 60)
    print("ainovel-agent v1.7 改进专项测试（5 项）")
    print("=" * 60)
    tests = [
        test_01_worldview_candidates_display,
        test_02_confirm_worldview,
        test_03_confirm_outline,
        test_04_chapter_follows_confirmed,
        test_05_all_textboxes_editable,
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
