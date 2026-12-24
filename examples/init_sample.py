# 示例：记忆快照导入脚本
# 用法：python examples/init_sample.py
# 说明：将示例范文 + 大纲 + 章节导入数据库，便于演示

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))


def main():
    from ainovel_engine.config import reset_config, get_config
    from ainovel_engine.data import database as db_module, state_pool as sp_module
    reset_config()
    db_module.Database._instance = None
    sp_module._state_pool = None
    os.environ.setdefault("AINOVEL_CONFIG", "configs/config.yaml")

    from ainovel_engine.core import Engine
    engine = Engine()
    engine.startup()

    # 1. 创建示例项目（v1.4: 多题材 + 情感线）
    ctx = engine.create_project(
        name="青云剑纪（示例）",
        genre="仙侠",
        genres=["仙侠", "穿越", "重生"],
        romance_type="言情（BG）",  # 林青 + 苏婉清的 BG 感情线
        target_words=1_000_000,
        chapter_words=3000,
        plot_pace="medium",
        style_intensity=0.8,
        review_strictness=0.6,
        workflow_mode="semi",
    )
    print(f"✓ 示例项目已创建：id={ctx.project_id} (题材=仙侠+穿越+重生, 情感线=言情BG)")

    # 2. 导入范文（v1.5: 全局共享，自动识别题材/作者）
    corpus_dir = PROJECT_ROOT / "examples" / "reference_corpus"
    files_to_upload = []
    for ref_file in corpus_dir.glob("*.txt"):
        content = ref_file.read_text(encoding="utf-8")
        files_to_upload.append((ref_file.stem, content))
    if engine.style_plugin and files_to_upload:
        # v1.5: 批量上传，自动识别题材/作者
        results = engine.style_plugin.import_corpus_batch(
            files_to_upload, extract_all=False,  # 示例环境无 LLM，跳过特征提取
        )
        for r in results:
            print(f"  ✓ 范文已导入（全局共享）：{r['name']} (id={r['ref_id']})")
    # v1.5: 设置示例项目重点关注这些范文
    refs = engine.style_plugin.list_corpus() if engine.style_plugin else []
    if refs:
        engine.style_plugin.set_focused_references(
            ctx.project_id, [r["id"] for r in refs],
        )
        print(f"  ✓ 已设置示例项目重点关注 {len(refs)} 篇范文")

    # 3. 写入示例世界观（L3 长期记忆）
    if engine.memory_plugin:
        worldview = """## 世界观摘要

### 地理
- 青州郡：大陆东方偏远郡县，多山多林
- 苍梧山：青州郡最高峰，传说有上古剑仙隐居
- 青云宗：位于苍梧山主峰，青州郡最大修真门派

### 势力
- 青云宗：正道魁首，掌门苍梧真人
- 魔教：以幽冥谷为根基，圣女月华

### 规则
- 修炼境界：练气、筑基、金丹、元婴、化神、合体、大乘
- 剑修专修剑道，速度极快
"""
        engine.memory_plugin.save_worldview(ctx.project_id, worldview)
        print(f"✓ 世界观已写入 L3 记忆")

    # 4. 写入示例人物（人设永久锁定）
    if engine.memory_plugin:
        engine.memory_plugin.save_character(
            ctx.project_id, "林青", role="主角",
            personality="沉稳内敛，外冷内热",
            ability="剑修，觉醒剑灵「白帝」",
            relationship="主角",
            catchphrase="剑在人在",
            background="青州郡林家村铁匠之子，十五岁得白帝传承",
        )
        engine.memory_plugin.save_character(
            ctx.project_id, "苏婉清", role="女主",
            personality="温婉聪慧",
            ability="法修，治愈系",
            relationship="林青的引路人 + 暗恋情愫",
            catchphrase="莫急",
            background="青云宗内门弟子",
        )
        engine.memory_plugin.save_character(
            ctx.project_id, "白帝", role="配角",
            personality="苍老睿智",
            ability="上古剑尊残魂",
            relationship="林青的剑灵",
            catchphrase="再等三百年",
            background="三百年前陨落的上古剑尊",
        )
        print(f"✓ 已写入 3 个人物档案")

    # 5. 写入示例伏笔（v1.1: 含 expected_resolve_chapter + deadline_chapter）
    if engine.memory_plugin:
        engine.memory_plugin.add_foreshadowing(
            ctx.project_id, 1,
            "古剑「白帝」的真实来历",
            importance="critical",
            expected_resolve_chapter=15,   # 期望第 15 章左右呼应
            deadline_chapter=90,           # 最晚第 90 章必须呼应
        )
        engine.memory_plugin.add_foreshadowing(
            ctx.project_id, 1,
            "林青眉心印记的觉醒条件",
            importance="major",
            expected_resolve_chapter=10,
            deadline_chapter=50,
        )
        engine.memory_plugin.add_foreshadowing(
            ctx.project_id, 2,
            "苏婉清与魔教的隐秘关联",
            importance="critical",
            expected_resolve_chapter=120,
            deadline_chapter=200,
        )
        # v1.1: 故意添加一条已超期的伏笔，用于演示倒计时告警
        engine.memory_plugin.add_foreshadowing(
            ctx.project_id, 1,
            "断剑上的奇异纹路",
            importance="minor",
            expected_resolve_chapter=3,
            deadline_chapter=5,  # 已超过第 2 章
        )
        # 立即触发一次超期检测
        engine.update_foreshadow_countdown(ctx.project_id, 2)
        print(f"✓ 已写入 4 条伏笔（含 1 条演示超期）")

    # 6. 直接写入示例章节正文（不走 LLM，避免 stub）
    chapter_1 = (PROJECT_ROOT / "examples" / "sample_novel" /
                 "chapter_01.md").read_text(encoding="utf-8")
    import re
    chapter_1 = re.sub(r"## 章节元数据.*", "", chapter_1, flags=re.DOTALL).strip()
    engine.db.save_chapter(
        project_id=ctx.project_id,
        chapter_no=1,
        title="山村少年",
        content=chapter_1,
        review_score=8.4,
        review_detail={"overall_score": 8.4, "passed": True,
                      "summary": "示例评审通过"},
        hook_score=7.5,
        hook_review={"score": 7.5, "has_suspense": True,
                    "has_cliffhanger": True, "needs_rewrite": False},
        emotion_curve={"scores": {"紧张": 7.5, "舒缓": 3.0,
                                  "沉重": 5.0, "欢快": 2.0},
                      "summary": "本章情感以紧张为主"},
    )
    print(f"✓ 第 1 章已写入（{len(chapter_1)} 字，含钩子+情感曲线）")

    chapter_2 = (PROJECT_ROOT / "examples" / "sample_novel" /
                 "chapter_02.md").read_text(encoding="utf-8")
    chapter_2 = re.sub(r"## 章节元数据.*", "", chapter_2, flags=re.DOTALL).strip()
    engine.db.save_chapter(
        project_id=ctx.project_id,
        chapter_no=2,
        title="拜师青云",
        content=chapter_2,
        review_score=8.6,
        review_detail={"overall_score": 8.6, "passed": True,
                      "summary": "示例评审通过"},
        hook_score=8.0,
        hook_review={"score": 8.0, "has_suspense": True,
                    "has_cliffhanger": False, "needs_rewrite": False},
        emotion_curve={"scores": {"紧张": 5.0, "舒缓": 6.0,
                                  "沉重": 3.0, "欢快": 4.0},
                      "summary": "本章情感以舒缓为主"},
    )
    print(f"✓ 第 2 章已写入（{len(chapter_2)} 字，含钩子+情感曲线）")

    # v1.1: 添加示例剧情事件，构建因果链
    eid1 = engine.add_plot_event(
        ctx.project_id, 1, "character",
        "林青觉醒剑灵", importance="critical",
        description="林青在山洞中接受白帝的剑灵印记传承",
    )
    eid2 = engine.add_plot_event(
        ctx.project_id, 1, "item",
        "获得断剑「白帝」", importance="major",
        description="林青发现断剑，剑灵显灵",
        caused_by=[eid1],
    )
    eid3 = engine.add_plot_event(
        ctx.project_id, 2, "character",
        "拜入青云宗", importance="major",
        description="林青被父亲送上青云宗杂役房",
        caused_by=[eid1, eid2],
    )
    print(f"✓ 已添加 {3} 个剧情事件，构建因果链")

    # v1.1: 设置每日 LLM 预算（10 元 = 1000 分）
    engine.set_project_daily_budget(ctx.project_id, 1000)
    print(f"✓ 已设置每日 LLM 预算：1000 分（10 元）")

    print(f"\n🎉 示例项目初始化完成！项目 ID = {ctx.project_id}")
    print(f"   启动 WebUI: python -m ainovel_engine.cli serve")
    print(f"   在「项目管理」Tab 即可看到该项目")
    print(f"   在「v1.1 高级功能」Tab 可看到所有 v1.1 新特性")


if __name__ == "__main__":
    main()
