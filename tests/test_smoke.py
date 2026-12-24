"""
基础冒烟测试 - 验证各模块可加载、核心 API 可调用
"""
import os
import sys
import tempfile
from pathlib import Path

# 项目根加入 path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))


def test_config_load():
    """测试配置加载"""
    from ainovel_engine.config import AppConfig
    cfg = AppConfig.default()
    assert cfg.app_name == "ainovel-agent"
    assert "openai" in cfg.providers
    assert "ollama" in cfg.providers
    print("✓ 配置加载 OK")


def test_database_init():
    """测试数据库初始化"""
    from ainovel_engine.config import DatabaseConfig
    from ainovel_engine.data import Database
    with tempfile.TemporaryDirectory() as tmp:
        db = Database(DatabaseConfig(path=f"{tmp}/test.db"))
        # 创建项目
        pid = db.create_project("测试项目", "仙侠")
        assert pid > 0
        # 查询
        projects = db.list_projects()
        assert len(projects) == 1
        assert projects[0]["name"] == "测试项目"
        print("✓ 数据库初始化 OK")


def test_engine_startup():
    """测试引擎启动（无 LLM 时走 stub）"""
    with tempfile.TemporaryDirectory() as tmp:
        # 临时数据库 + 临时配置
        os.environ["AINOVEL_CONFIG"] = ""
        # 重置全局单例
        from ainovel_engine.config import reset_config
        from ainovel_engine.data import database as db_module
        from ainovel_engine.data import state_pool as sp_module
        reset_config()
        db_module.Database._instance = None
        sp_module._state_pool = None

        # 临时配置
        from ainovel_engine.config import AppConfig, DatabaseConfig
        cfg = AppConfig.default()
        cfg.database.path = f"{tmp}/test.db"
        # 写入临时配置文件
        cfg_path = f"{tmp}/config.yaml"
        cfg.save(cfg_path)
        os.environ["AINOVEL_CONFIG"] = cfg_path

        # 启动引擎
        from ainovel_engine.core import Engine
        engine = Engine(config_path=cfg_path)
        engine.startup()

        # 创建项目
        ctx = engine.create_project("冒烟测试", "仙侠")
        assert ctx.project_id > 0
        print(f"✓ 引擎启动 OK，项目 id={ctx.project_id}")

        # 跑世界观生成（走 stub）
        worldview = engine.run_worldview(ctx)
        assert len(worldview) > 100
        print(f"✓ 世界观生成 OK，长度 {len(worldview)}")

        # 跑大纲
        outline = engine.run_outline(ctx)
        assert len(outline) > 100
        print(f"✓ 大纲生成 OK，长度 {len(outline)}")

        # 跑单章
        result = engine.run_chapter(ctx, chapter_no=1,
                                     plot_points=["林青发现古剑", "白帝登场", "妖狼袭击"])
        assert result["word_count"] > 500
        assert result["review"] is not None
        print(f"✓ 单章创作 OK，字数 {result['word_count']}, "
              f"评分 {result['review']['overall_score']:.1f}")

        # 列章节
        chapters = engine.db.list_chapters(ctx.project_id)
        assert len(chapters) >= 1
        print(f"✓ 章节列表 OK，共 {len(chapters)} 章")


def test_style_plugin():
    """测试文风插件"""
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["AINOVEL_CONFIG"] = ""
        from ainovel_engine.config import reset_config
        from ainovel_engine.data import database as db_module
        from ainovel_engine.data import state_pool as sp_module
        reset_config()
        db_module.Database._instance = None
        sp_module._state_pool = None

        from ainovel_engine.config import AppConfig
        cfg = AppConfig.default()
        cfg.database.path = f"{tmp}/test.db"
        cfg_path = f"{tmp}/config.yaml"
        cfg.save(cfg_path)
        os.environ["AINOVEL_CONFIG"] = cfg_path

        from ainovel_engine.data import Database
        from ainovel_engine.llm import LLMRouter
        from ainovel_engine.style import StylePlugin
        db = Database()
        llm = LLMRouter()
        plugin = StylePlugin(db, llm)

        # 导入范文
        ref_id = plugin.import_corpus(
            name="测试范文",
            content="测试内容。这是一段测试文本，用于验证文风特征提取。",
            genre="仙侠",
        )
        assert ref_id > 0
        print(f"✓ 范文导入 OK，id={ref_id}")

        # 提取特征
        features = plugin.retrieve_style_features("仙侠")
        assert isinstance(features, str)
        print(f"✓ 文风检索 OK，长度 {len(features)}")


def test_memory_plugin():
    """测试记忆插件"""
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["AINOVEL_CONFIG"] = ""
        from ainovel_engine.config import reset_config
        from ainovel_engine.data import database as db_module
        from ainovel_engine.data import state_pool as sp_module
        reset_config()
        db_module.Database._instance = None
        sp_module._state_pool = None

        from ainovel_engine.config import AppConfig
        cfg = AppConfig.default()
        cfg.database.path = f"{tmp}/test.db"
        cfg_path = f"{tmp}/config.yaml"
        cfg.save(cfg_path)
        os.environ["AINOVEL_CONFIG"] = cfg_path

        from ainovel_engine.data import Database
        from ainovel_engine.llm import LLMRouter
        from ainovel_engine.memory import MemoryPlugin
        db = Database()
        llm = LLMRouter()
        plugin = MemoryPlugin(db, llm)

        pid = db.create_project("测试项目", "仙侠")

        # 保存世界观
        plugin.save_worldview(pid, "测试世界观内容...")
        world = plugin.get_worldview(pid)
        assert "测试世界观" in world
        print("✓ 世界观记忆 OK")

        # 保存人物
        plugin.save_character(pid, "林青", role="主角",
                            personality="沉稳内敛")
        chars = plugin.get_characters(pid)
        assert len(chars) >= 1
        assert chars[0]["name"] == "林青"
        print(f"✓ 人物档案 OK，共 {len(chars)} 个人物")

        # 伏笔
        plugin.add_foreshadowing(pid, 1, "古剑的来历", "major")
        fs = plugin.list_foreshadowings(pid)
        assert len(fs) >= 1
        print(f"✓ 伏笔收录 OK，共 {len(fs)} 条")

        # 章节记忆
        plugin.save_chapter_memory(pid, 1, "这是第一章的正文内容。林青发现古剑，遇白帝。")
        mems = plugin.list_all_memories(pid)
        assert len(mems) >= 1
        print(f"✓ 章节记忆 OK，共 {len(mems)} 条")


def test_agent_pipeline():
    """测试多 Agent 流水线"""
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["AINOVEL_CONFIG"] = ""
        from ainovel_engine.config import reset_config
        from ainovel_engine.data import database as db_module
        from ainovel_engine.data import state_pool as sp_module
        reset_config()
        db_module.Database._instance = None
        sp_module._state_pool = None

        from ainovel_engine.config import AppConfig
        cfg = AppConfig.default()
        cfg.database.path = f"{tmp}/test.db"
        cfg_path = f"{tmp}/config.yaml"
        cfg.save(cfg_path)
        os.environ["AINOVEL_CONFIG"] = cfg_path

        from ainovel_engine.data import Database
        from ainovel_engine.llm import LLMRouter
        from ainovel_engine.agents import AgentPipeline
        db = Database()
        llm = LLMRouter()
        pipeline = AgentPipeline(llm, db)

        agents = pipeline.list_agents()
        assert len(agents) == 7
        print(f"✓ 多 Agent 流水线 OK，共 {len(agents)} 个 Agent")

        # 跑一个 auto 模式（无 HITL）
        pid = db.create_project("流水线测试", "仙侠")
        result = pipeline.run_pipeline(
            project_id=pid,
            input_data={
                "chapter_no": 1,
                "genre": "仙侠",
                "target_words": 1500,
            },
            mode="auto",
        )
        assert "final_content" in result
        assert len(result["final_content"]) > 0
        print(f"✓ 流水线执行 OK，最终正文 {len(result['final_content'])} 字")


if __name__ == "__main__":
    print("=" * 60)
    print("ainovel-agent 冒烟测试")
    print("=" * 60)
    test_config_load()
    test_database_init()
    test_engine_startup()
    test_style_plugin()
    test_memory_plugin()
    test_agent_pipeline()
    print("=" * 60)
    print("🎉 全部冒烟测试通过")
    print("=" * 60)
