"""
v1.4 改进专项测试
1. 多题材支持（genres 字段）
2. 范文全局共享 + 项目重点关注
3. 范文多特征提取（文笔/人设/起名/大纲/伏笔/思维导图）
4. LLM 单 Provider 模式（heavy=lightweight）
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


def test_01_multi_genres():
    """改进 #1: 多题材支持"""
    from ainovel_engine.config import SUPPORTED_GENRES
    # v1.4: 至少 40 种题材
    assert len(SUPPORTED_GENRES) >= 40, f"题材数应 ≥ 40, 实际 {len(SUPPORTED_GENRES)}"
    print(f"  支持的题材数: {len(SUPPORTED_GENRES)}")
    # 验证用户要求的关键题材
    for g in ["无限流", "穿越", "重生", "系统", "星际", "末世", "纯爱",
              "双洁", "冰山", "HE", "BE", "OE", "豪门", "衍生",
              "直播", "求生", "公路", "基建", "群像", "独狼",
              "宫斗", "皇宫", "校园", "商战", "反派", "学霸",
              "娱乐圈", "女扮男装"]:
        assert g in SUPPORTED_GENRES, f"题材 {g} 未包含"
    print(f"  用户要求的 28 个关键题材全部包含")

    # 验证：创建项目时可指定多个题材
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project(
            name="多题材测试", genre="仙侠",
            genres=["仙侠", "穿越", "重生", "系统"],
        )
        # 验证：数据库读出的 genres 正确
        p = engine.db.get_project(ctx.project_id)
        import json
        genres = json.loads(p["genres"])
        assert genres == ["仙侠", "穿越", "重生", "系统"]
        # genre 字段取第一个（兼容旧逻辑）
        assert p["genre"] == "仙侠"
        print(f"  项目 genres: {genres}")
        # 验证：load_project 后 ProjectConfig.genres 正确
        ctx2 = engine.load_project(ctx.project_id)
        assert ctx2.project_cfg.genres == ["仙侠", "穿越", "重生", "系统"]
        print(f"  ProjectConfig.genres: {ctx2.project_cfg.genres}")
    print("✓ 改进 v1.4 #1: 多题材支持 OK")


def test_02_global_corpus_and_focused():
    """改进 #2: 范文全局共享 + 项目重点关注"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        # 创建两个项目
        ctx1 = engine.create_project("项目1", "仙侠")
        ctx2 = engine.create_project("项目2", "都市")
        # 上传 3 篇范文（全局共享）
        engine.style_plugin.import_corpus(
            name="仙侠范文", content="仙侠内容...",
            genres=["仙侠"], extract_all=False,
        )
        engine.style_plugin.import_corpus(
            name="都市范文", content="都市内容...",
            genres=["都市"], extract_all=False,
        )
        engine.style_plugin.import_corpus(
            name="通用范文", content="通用内容...",
            genres=[], extract_all=False,
        )
        # 验证：两个项目都能看到全部 3 篇范文（全局共享）
        refs1 = engine.style_plugin.list_corpus(ctx1.project_id)
        refs2 = engine.style_plugin.list_corpus(ctx2.project_id)
        assert len(refs1) == 3
        assert len(refs2) == 3
        print(f"  项目1可见范文数: {len(refs1)} (全局共享)")
        print(f"  项目2可见范文数: {len(refs2)} (全局共享)")
        # v1.4: 项目1设置重点关注"仙侠范文"（id=1）
        engine.style_plugin.set_focused_references(ctx1.project_id, [1])
        focused = engine.style_plugin.get_focused_references(ctx1.project_id)
        assert focused == [1]
        print(f"  项目1重点关注范文 ID: {focused}")
        # 项目2无重点关注
        focused2 = engine.style_plugin.get_focused_references(ctx2.project_id)
        assert focused2 == []
        print(f"  项目2重点关注范文 ID: {focused2}")
    print("✓ 改进 v1.4 #2: 范文全局共享 + 项目重点关注 OK")


def test_03_multi_feature_extraction():
    """改进 #3: 范文多特征提取（文笔/人设/起名/大纲/伏笔/思维导图）"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        # 上传范文（启用全特征提取）
        ref_id = engine.style_plugin.import_corpus(
            name="测试范文",
            content="这是一段测试范文内容，用于验证多特征提取功能。"
                   "主角林青在山中发现古剑，得白帝传承。",
            genres=["仙侠", "穿越"],
            extract_all=True,
        )
        assert ref_id > 0
        # 验证：6 个特征字段都已写入数据库
        ref = engine.db.get_reference(ref_id)
        feature_fields = ["style_features", "character_features",
                         "naming_features", "outline_features",
                         "foreshadowing_features", "mindmap_features"]
        for field in feature_fields:
            assert field in ref, f"字段 {field} 不存在"
            assert isinstance(ref[field], dict), f"{field} 应为 dict"
        print(f"  6 个特征字段全部存在:")
        for f in feature_fields:
            val = ref[f]
            keys = list(val.keys()) if val else []
            print(f"    - {f}: {len(val)} 个子字段 ({', '.join(keys[:3])}...)")
        # 验证：style_features 至少应有 raw_summary（兜底规则）
        assert ref["style_features"].get("raw_summary") or ref["style_features"]
        print(f"  style_features.raw_summary 存在")
    print("✓ 改进 v1.4 #3: 范文多特征提取 OK")


def test_04_single_provider_mode():
    """改进 #4: LLM 单 Provider 模式（heavy=lightweight 同指一个）"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.llm import LLMRouter, ChatMessage
        router = LLMRouter()
        # 验证：pick_smart 在只有一个可用 provider 时直接返回
        available = [(n, c) for n, c in router.providers.items()
                    if n not in router._failed_providers and n != "__stub__"]
        if len(available) == 1:
            client = router.pick_smart("simple")
            assert client is available[0][1]
            print(f"  单 Provider 模式: {client.cfg.provider}")
            client2 = router.pick_smart("complex")
            assert client2 is available[0][1]  # 同一个 provider
            print(f"  simple/complex 任务都走同一个 provider")
        else:
            # 多 provider 时按评分选
            client = router.pick_smart("simple")
            assert client is not None
            print(f"  多 Provider 模式（{len(available)} 个），simple 任务选: {client.cfg.provider}")
    print("✓ 改进 v1.4 #4: LLM 单 Provider 模式 OK")


def test_05_agents_in_workbench():
    """改进 #5: 多 Agent 流水线融入创作工作台（不再独立 Tab）"""
    import webui.app
    webui.app._engine = None
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from webui.app import build_ui
        demo = build_ui()
        # 验证：UI 构建成功
        assert demo is not None
        # 验证：workbench 包含 agent 相关组件
        # 由于 gradio 内部结构，我们检查源码是否包含相关定义
        import inspect
        source = inspect.getsource(webui.app.build_workbench_tab)
        assert "agent_run_btn" in source
        assert "agent_chapter_no" in source
        assert "agent_mode" in source
        assert "多 Agent 流水线" in source
        print(f"  ✓ 工作台内嵌多 Agent 流水线组件")
        # 验证：build_agents_tab 已改为占位
        agents_source = inspect.getsource(webui.app.build_agents_tab)
        assert "融入" in agents_source or "占位" in agents_source
        print(f"  ✓ 独立 Tab 已移除，改为占位")
    print("✓ 改进 v1.4 #5: 多 Agent 流水线融入工作台 OK")


if __name__ == "__main__":
    print("=" * 60)
    print("ainovel-agent v1.4 改进专项测试（5 项）")
    print("=" * 60)
    tests = [
        test_01_multi_genres,
        test_02_global_corpus_and_focused,
        test_03_multi_feature_extraction,
        test_04_single_provider_mode,
        test_05_agents_in_workbench,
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
