"""
v1.6 改进专项测试
1. 范文重新识别（reidentify）
2. 世界观交互式生成（候选→选择→补充→融合→建议修改）
3. 大纲建议修改
4. 细纲建议修改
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


def test_01_corpus_reidentify():
    """改进 #1: 范文重新识别"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        # 上传范文（extract_all=False，不识别）
        ref_id = engine.style_plugin.import_corpus(
            name="测试范文",
            content="林青在苍梧山发现古剑，这是仙侠题材。",
            extract_all=False,
        )
        # 验证：未识别
        ref = engine.db.get_reference(ref_id)
        genres = ref.get("genres", [])
        if isinstance(genres, str):
            import json
            genres = json.loads(genres)
        assert not genres or genres == []
        print(f"  上传后（未识别）: genres={genres}")
        # v1.6: 重新识别
        ok = engine.style_plugin.reidentify_corpus(ref_id)
        ref = engine.db.get_reference(ref_id)
        genres = ref.get("genres", [])
        if isinstance(genres, str):
            import json
            genres = json.loads(genres)
        print(f"  重新识别后: genres={genres}, success={ok}")
        # stub 模式下可能还是空，但流程要跑通
        assert isinstance(ok, bool)
        # 测试 check_unidentified
        unidentified = engine.style_plugin.check_unidentified_corpus()
        assert isinstance(unidentified, list)
        print(f"  未识别列表: {unidentified}")
        # 测试 reidentify_all
        result = engine.style_plugin.reidentify_all_unidentified()
        assert "success" in result and "failed" in result
        print(f"  批量重新识别: success={result['success']}, failed={result['failed']}")
    print("✓ 改进 v1.6 #1: 范文重新识别 OK")


def test_02_worldview_candidates():
    """改进 #2: 世界观交互式生成"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        # 1. 生成候选
        candidates = engine.generate_worldview_candidates(ctx.project_id, 3)
        assert isinstance(candidates, list)
        assert len(candidates) >= 1
        print(f"  生成 {len(candidates)} 个候选:")
        for c in candidates:
            print(f"    - {c['summary'][:60]}...")
        # 2. 补充详细
        summaries = [c["summary"] for c in candidates[:1]]
        worldview = engine.expand_worldview(ctx.project_id, summaries)
        assert len(worldview) > 0
        print(f"  补充详细世界观: {len(worldview)} 字")
        # 3. 建议修改
        result = engine.suggest_worldview_modifications(
            ctx.project_id, worldview, "增加魔道势力",
        )
        assert len(result) > 0
        print(f"  建议修改: {len(result)} 字")
        # 4. 融合
        merged = engine.merge_worldviews(ctx.project_id, [worldview, worldview])
        assert len(merged) > 0
        print(f"  融合后: {len(merged)} 字")
    print("✓ 改进 v1.6 #2: 世界观交互式生成 OK")


def test_03_outline_modifications():
    """改进 #3: 大纲建议修改"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        engine.run_worldview(ctx)
        outline = engine.run_outline(ctx)
        # v1.6: 建议修改
        result = engine.suggest_outline_modifications(
            ctx.project_id, outline, "第一卷节奏太慢",
        )
        assert len(result) > 0
        print(f"  大纲建议修改: {len(result)} 字")
        # 验证包含建议和修改后的大纲
        assert "修改" in result or "大纲" in result
    print("✓ 改进 v1.6 #3: 大纲建议修改 OK")


def test_04_chapter_outline_modifications():
    """改进 #4: 细纲建议修改"""
    with tempfile.TemporaryDirectory() as tmp:
        _reset_engine(tmp)
        from ainovel_engine.core import Engine
        engine = Engine()
        engine.startup()
        ctx = engine.create_project("测试", "仙侠")
        engine.run_worldview(ctx)
        engine.run_outline(ctx)
        ch_outline = engine.scheduler.generate_chapter_outline(
            ctx, 1, ["林青发现古剑"],
        )
        # v1.6: 建议修改
        result = engine.suggest_chapter_outline_modifications(
            ctx.project_id, 1, ch_outline, "增加伏笔",
        )
        assert len(result) > 0
        print(f"  细纲建议修改: {len(result)} 字")
    print("✓ 改进 v1.6 #4: 细纲建议修改 OK")


if __name__ == "__main__":
    print("=" * 60)
    print("ainovel-agent v1.6 改进专项测试（4 项）")
    print("=" * 60)
    tests = [
        test_01_corpus_reidentify,
        test_02_worldview_candidates,
        test_03_outline_modifications,
        test_04_chapter_outline_modifications,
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
