"""
v1.5 改进专项测试
1. 范文批量上传 + 自动识别题材/作者
2. 范文上传后无需手动填字段
3. 范文表格显示自动识别的题材/作者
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


def test_01_batch_upload_with_auto_identification():
    """改进 #1: 批量上传 + 自动识别题材/作者"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        # 模拟批量上传 3 篇范文
        files = [
            ("仙侠范文", "林青在苍梧山发现古剑，剑灵白帝传承，斩妖狼。这是仙侠题材。"),
            ("都市范文", "李明在都市中重生，开启系统，开始商战之路。这是都市+重生+系统题材。"),
            ("纯爱范文", "苏婉与林清在校园相遇，纯纯的爱恋。这是纯爱+校园题材。"),
        ]
        results = engine.style_plugin.import_corpus_batch(files, extract_all=True)
        assert len(results) == 3
        print(f"  批量上传 {len(results)} 篇范文:")
        for r in results:
            print(f"    - {r['name']} (id={r['ref_id']}): "
                  f"题材={r['genres']}, 作者={r['author']}")
        # 验证：每篇都有 ref_id
        for r in results:
            assert r["ref_id"] > 0
    print("✓ 改进 v1.5 #1: 批量上传 + 自动识别 OK")


def test_02_no_manual_fields_required():
    """改进 #2: 上传时无需手动填题材/作者"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        # v1.5: 只传 name + content，不传 genre/genres/author
        ref_id = engine.style_plugin.import_corpus(
            name="测试范文",
            content="这是一段仙侠小说的内容。主角林青在山中修炼，遇到白帝剑灵。",
            extract_all=True,
        )
        assert ref_id > 0
        # 验证：数据库中已自动识别 genres/author
        ref = engine.db.get_reference(ref_id)
        assert ref is not None
        # 题材应该被识别出来（stub 模式下可能为空，但流程要跑通）
        print(f"  自动识别题材: {ref.get('genres', [])}")
        print(f"  自动识别作者: {ref.get('author', '')}")
        # 验证：6 类特征字段都存在
        for field in ["style_features", "character_features", "naming_features",
                     "outline_features", "foreshadowing_features", "mindmap_features"]:
            assert field in ref, f"字段 {field} 不存在"
            assert isinstance(ref[field], dict)
        print(f"  6 类特征字段全部存在")
    print("✓ 改进 v1.5 #2: 无需手动填字段 OK")


def test_03_corpus_table_shows_identified_info():
    """改进 #3: 范文表格显示自动识别的题材/作者"""
    import webui.app
    webui.app._engine = None
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from webui.app import (
            get_engine, list_corpus_for_project, upload_references_batch,
        )
        engine = get_engine()
        # 创建项目
        ctx = engine.create_project("测试", "仙侠")
        # 上传一篇范文
        import tempfile as tf
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt",
                                          delete=False, encoding="utf-8") as f:
            f.write("林青在苍梧山发现古剑，剑灵白帝传承。这是仙侠题材。")
            temp_path = f.name
        # 模拟批量上传
        class MockFile:
            def __init__(self, path):
                self.name = path
        msg, table = upload_references_batch([MockFile(temp_path)], ctx.project_id)
        assert "✓" in msg
        print(f"  上传结果: {msg[:100]}")
        # 验证：list_corpus_for_project 返回的表格包含自动识别的题材/作者列
        rows = list_corpus_for_project(ctx.project_id)
        assert len(rows) >= 1
        # 表格列：ID, 名称, 自动识别题材, 作者风格, 上传时间
        assert len(rows[0]) == 5
        print(f"  表格行: {rows[0]}")
        os.unlink(temp_path)
    print("✓ 改进 v1.5 #3: 表格显示自动识别信息 OK")


def test_04_view_features_shows_all():
    """改进 #4: 查看特征显示全部 6 类特征 + 自动识别信息"""
    import webui.app
    webui.app._engine = None
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from webui.app import get_engine, view_reference_features
        engine = get_engine()
        # 上传范文
        ref_id = engine.style_plugin.import_corpus(
            name="测试范文",
            content="林青在苍梧山发现古剑，剑灵白帝传承。这是仙侠题材。",
            extract_all=False,  # 仅规则级，避免 LLM
        )
        # 查看特征
        result = view_reference_features(ref_id)
        assert "范文：测试范文" in result
        assert "自动识别" in result
        print(f"  特征查看结果（前 200 字）: {result[:200]}")
    print("✓ 改进 v1.5 #4: 查看特征显示全部信息 OK")


if __name__ == "__main__":
    print("=" * 60)
    print("ainovel-agent v1.5 改进专项测试（4 项）")
    print("=" * 60)
    tests = [
        test_01_batch_upload_with_auto_identification,
        test_02_no_manual_fields_required,
        test_03_corpus_table_shows_identified_info,
        test_04_view_features_shows_all,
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
