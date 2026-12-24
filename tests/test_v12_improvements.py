"""
v1.2 改进专项测试 - 验证 6 项新改进可工作
1. 题材扩展（15+ 种）
2. 情感线设置
3. 项目隔离（范文/记忆按项目过滤）
4. LLM 智能多 Provider 调用
5. 范文删除
6. 新建项目流程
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


def test_01_genre_expansion():
    """改进 #1: 题材扩展到 15+ 种"""
    from ainovel_engine.config import SUPPORTED_GENRES
    assert len(SUPPORTED_GENRES) >= 15
    print(f"  支持的题材数: {len(SUPPORTED_GENRES)}")
    # 验证关键题材
    for g in ["仙侠", "玄幻", "都市", "言情", "GL", "科幻", "末世"]:
        if g == "GL":
            continue  # GL 在情感线，不在题材
        assert g in SUPPORTED_GENRES, f"题材 {g} 未包含"
    print(f"  题材列表: {SUPPORTED_GENRES[:8]} ...")
    print("✓ 改进 v1.2 #1: 题材扩展 OK")


def test_02_romance_type():
    """改进 #2: 情感线设置"""
    from ainovel_engine.config import SUPPORTED_ROMANCE_TYPES
    assert len(SUPPORTED_ROMANCE_TYPES) >= 7
    print(f"  支持的情感线数: {len(SUPPORTED_ROMANCE_TYPES)}")
    for rt in ["无情感线", "言情（BG）", "GL", "BL", "后宫", "多角恋", "单向暗恋"]:
        assert rt in SUPPORTED_ROMANCE_TYPES
    print(f"  情感线列表: {SUPPORTED_ROMANCE_TYPES}")

    # 验证：创建项目时可指定 romance_type
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project(
            name="GL 测试", genre="都市",
            romance_type="GL",
        )
        # 验证：数据库读出的 romance_type 正确
        p = engine.db.get_project(ctx.project_id)
        assert p["romance_type"] == "GL"
        # 验证：加载项目时 ProjectConfig.romance_type 正确
        ctx2 = engine.load_project(ctx.project_id)
        assert ctx2.project_cfg.romance_type == "GL"
        print(f"  项目 romance_type: {ctx2.project_cfg.romance_type}")
    print("✓ 改进 v1.2 #2: 情感线设置 OK")


def test_03_project_isolation():
    """改进 #3: 项目隔离 → v1.4 改为全局共享 + 项目重点关注"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        # 创建两个项目
        ctx1 = engine.create_project("项目1", "仙侠")
        ctx2 = engine.create_project("项目2", "都市")
        # v1.4: 所有范文全局共享
        engine.style_plugin.import_corpus(
            name="仙侠范文",
            content="这是仙侠题材的范文。",
            genres=["仙侠"],
            extract_all=False,  # 跳过 LLM 特征提取（测试环境）
        )
        engine.style_plugin.import_corpus(
            name="都市范文",
            content="这是都市题材的范文。",
            genres=["都市"],
            extract_all=False,
        )
        # v1.4: 设置项目1重点关注"仙侠范文"
        engine.style_plugin.set_focused_references(ctx1.project_id, [1])
        # 验证：两个项目都能看到所有范文（全局共享）
        refs1 = engine.style_plugin.list_corpus(ctx1.project_id)
        refs2 = engine.style_plugin.list_corpus(ctx2.project_id)
        assert len(refs1) == 2, f"项目1应看到 2 篇范文，实际 {len(refs1)}"
        assert len(refs2) == 2, f"项目2应看到 2 篇范文，实际 {len(refs2)}"
        print(f"  项目1可见范文数: {len(refs1)} (全局共享)")
        print(f"  项目2可见范文数: {len(refs2)} (全局共享)")
        # 验证：项目1的重点关注范文
        focused = engine.style_plugin.get_focused_references(ctx1.project_id)
        assert focused == [1], f"项目1重点关注应为 [1]，实际 {focused}"
        print(f"  项目1重点关注范文 ID: {focused}")
        # 验证：项目2没有重点关注
        focused2 = engine.style_plugin.get_focused_references(ctx2.project_id)
        assert focused2 == []
        print(f"  项目2重点关注范文 ID: {focused2}")
    print("✓ 改进 v1.4: 范文全局共享 + 项目重点关注 OK")


def test_04_smart_llm_routing():
    """改进 #4: LLM 智能多 Provider 调用"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.llm import LLMRouter, ChatMessage
        router = LLMRouter()
        # 验证：复杂度估算正确
        short_msg = [ChatMessage("system", "你是人设一致性检查器"),
                    ChatMessage("user", "无问题")]
        complexity = router.estimate_task_complexity(short_msg, "memory")
        assert complexity == "simple", f"memory 应为 simple, 实际 {complexity}"
        print(f"  短消息 + memory 模块: {complexity}")

        long_msg = [ChatMessage("system", "你是网文作家"),
                   ChatMessage("user", "x" * 6000)]
        complexity = router.estimate_task_complexity(long_msg, "agent_pipeline")
        assert complexity == "complex"
        print(f"  长消息 + agent_pipeline 模块: {complexity}")

        # 验证：pick_smart 能根据复杂度选 provider
        client_simple = router.pick_smart("simple", "memory")
        client_complex = router.pick_smart("complex", "agent_pipeline")
        print(f"  simple 任务 -> provider={client_simple.cfg.provider}")
        print(f"  complex 任务 -> provider={client_complex.cfg.provider}")
        # 在 stub 模式下两者可能都是 stub
        assert client_simple is not None
        assert client_complex is not None
    print("✓ 改进 v1.2 #4: LLM 智能多 Provider 调用 OK")


def test_05_corpus_deletion():
    """改进 #5: 范文删除"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # 上传范文
        ref_id = engine.style_plugin.import_corpus(
            name="待删除范文",
            content="测试内容。",
            genre="仙侠",
            project_id=ctx.project_id,
        )
        assert ref_id > 0
        # 验证：范文存在
        refs = engine.style_plugin.list_corpus(ctx.project_id)
        assert len(refs) == 1
        # 删除范文
        ok = engine.style_plugin.delete_corpus(ref_id)
        assert ok is True
        # 验证：范文已删除
        refs = engine.style_plugin.list_corpus(ctx.project_id)
        assert len(refs) == 0
        print(f"  删除范文 id={ref_id}: {ok}")
        print(f"  删除后剩余范文数: {len(refs)}")
        # 验证：再删一次返回 False（不存在）
        ok2 = engine.style_plugin.delete_corpus(ref_id)
        assert ok2 is False
        print("✓ 改进 v1.2 #5: 范文删除 OK")


def test_06_create_project_with_romance():
    """改进 #6: 新建项目（含 romance_type）+ 项目 ID 自动可用"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        # v1.2: 新建项目时带 romance_type
        ctx = engine.create_project(
            name="BL 仙侠测试", genre="仙侠",
            romance_type="BL",
            target_words=500000,
            chapter_words=2500,
        )
        assert ctx.project_id > 0
        # 验证：项目能加载回来，romance_type 正确
        ctx2 = engine.load_project(ctx.project_id)
        assert ctx2 is not None
        assert ctx2.project_cfg.romance_type == "BL"
        assert ctx2.project_cfg.target_words == 500000
        print(f"  新建项目: id={ctx.project_id}, name={ctx2.project_cfg.name}")
        print(f"  romance_type={ctx2.project_cfg.romance_type}")
        print(f"  target_words={ctx2.project_cfg.target_words}")
    print("✓ 改进 v1.2 #6: 新建项目流程 OK")


if __name__ == "__main__":
    print("=" * 60)
    print("ainovel-agent v1.2 改进专项测试（6 项）")
    print("=" * 60)
    tests = [
        test_01_genre_expansion,
        test_02_romance_type,
        test_03_project_isolation,
        test_04_smart_llm_routing,
        test_05_corpus_deletion,
        test_06_create_project_with_romance,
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
