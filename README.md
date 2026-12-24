# 定制化 AI 小说创作 Agent（ainovel-agent）

> 模块化乐高式整合架构 · 主引擎 + 插件 + 统一数据层 + 可视化交互层
> **v1.2** - 6 项产品改进（项目隔离 / 15+ 题材 / 7 种情感线 / LLM 智能路由 / 范文删除 / 新建即跳转）

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/License-Apache--2.0%20%2B%20MIT-green.svg)](./LICENSE)
[![Version](https://img.shields.io/badge/Version-1.7.0-orange.svg)](./CHANGELOG.md)

## 📖 项目简介

`ainovel-agent` 是一个**可定制、长文本稳定、低 AI 质感、人机协同**的私有化 AI 小说创作 Agent 系统。

摒弃单一开源项目功能局限，采用「乐高式模块化整合架构」——以成熟开源写作项目为核心组件，通过适配、封装、联动优化，解决 AI 小说创作**剧情崩坏、文风僵硬、长篇失忆、流程不可控、无人工干预节点**五大核心痛点。

### 🎯 产品核心优势

| 优势 | 描述 |
|------|------|
| 流程确定性极强 | 固定「大纲-细纲-正文-评审-修正」闭环，杜绝逻辑跑偏 |
| 长篇稳定性拉满 | 三层记忆管理 + 人设永久锁定 + 伏笔自动追踪 |
| 文风高度拟人 | 专属文风 RAG + 去 AI 化后处理，贴合真人写作质感 |
| 极致灵活可定制 | 模块化乐高架构，可按需增删插件 |

## 🏗️ 四层架构

```
┌────────────────────────────────────────────────────┐
│  交互展示层（Gradio WebUI）                          │
├────────────────────────────────────────────────────┤
│  功能插件层（novel-harness · Mo-Shen · Morpheus）    │
├────────────────────────────────────────────────────┤
│  核心主引擎层（ainovel-cli Python 等价实现）           │
├────────────────────────────────────────────────────┤
│  数据统一适配层（SQLite + 全局状态池 + 胶水代码）       │
└────────────────────────────────────────────────────┘
```

## 📦 核心组件（开源仓库整合）

| 组件 | 来源 | License | 集成方式 |
|------|------|---------|---------|
| **ainovel-cli** | [voocel/ainovel-cli](https://github.com/voocel/ainovel-cli)（1511 Star） | Apache-2.0 | 真实仓库 + Python 等价自研 |
| **novel-harness** | [manhai934/novel-harness](https://github.com/manhai934/novel-harness) | CC BY-NC-SA 4.0 ⚠️ | 仅参考结构，自研等价实现 |
| **Mo-Shen 墨神** | [wwxxzz666/Mo-Shen](https://github.com/wwxxzz666/Mo-Shen) | MIT | 真实仓库 + HITL 自研扩展 |
| **Morpheus** | [papysans/Morpheus](https://github.com/papysans/Morpheus) | 无 license ⚠️ | 仅参考 L1/L2/L3 设计，自研等价 |
| **loom-novel** | [WadeZhao23/loom-novel](https://github.com/WadeZhao23/loom-novel)（202 Star） | MIT | 真实仓库 |
| **OpenNovel** | [Cppys/OpenNovel](https://github.com/Cppys/OpenNovel) | MIT | 真实仓库 + 多平台扩展 |

详见 [THIRD_PARTY.md](./THIRD_PARTY.md)。

## 🚀 快速开始

### 一、本地部署

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置 LLM（在 .env 或 configs/config.yaml 中）
cp .env.example .env
# 编辑 .env，填入 OPENAI_API_KEY

# 3. 初始化示例项目
python examples/init_sample.py

# 4. 启动 Web 服务
python -m ainovel_engine.cli serve
# 打开浏览器访问 http://localhost:7860
```

### 二、Docker 一键部署

```bash
docker compose up -d
# 访问 http://localhost:7860
```

### 三、STUB 模式（无 LLM 也能跑通流程）

未配置任何 LLM provider 时，系统自动进入 STUB 模式——返回示例文本，便于流程验证与界面预览。

## 📚 文档

- [部署手册（PDF）](./docs/部署手册.pdf)
- [用户操作手册（PDF）](./docs/用户操作手册.pdf)
- [部署手册 Markdown 版](./docs/部署手册.md)
- [用户操作手册 Markdown 版](./docs/用户操作手册.md)
- [THIRD_PARTY 开源组件清单](./THIRD_PARTY.md)
- [产品说明书及落地实施方案](./docs/产品说明书.md)

## 🎬 主要功能

### 1. 全流程标准化创作
自动完成：世界观设定 → 大纲搭建 → 章节细纲拆解 → 正文批量生成 → 内容自查修正

### 2. 百万字长篇滚动规划
卷弧双层滚动机制，分段规划长篇剧情，保证整体连贯

### 3. 七维质量智能评审
人设一致性 / 伏笔呼应 / 剧情逻辑 / 文笔流畅度 / 节奏把控 / 世界观统一 / 无重复冗余

### 4. 断点续创容错机制
Step 级断点保存，崩溃、暂停后可精准恢复

### 5. 三层分级记忆
- L1 短期：当前章节细节（每章后归档）
- L2 中期：人物剧情记忆、近期伏笔（卷内有效）
- L3 长期：世界观、核心人物档案（全作品有效）

### 6. 文风复刻 & 去 AI 化
范文 RAG 知识库 + 实时文风匹配 + AI 痕迹专项优化

### 7. 多智能体流水线 + HITL
7 个专项 Agent 接力（大纲/细纲/正文/纠错/润色/记忆校验/排版）+ 三档工作流（auto/semi/manual）+ 关键节点人工介入

### 8. 可视化管理
Gradio WebUI：项目管理 / 范文导入 / 参数配置 / 人工审核 / 创作进度 / 记忆编辑 / **v1.1 高级功能**（情感曲线图 / 伏笔倒计时 / LLM 用量 / 创作会话回放 / 剧情因果图 / 写作指纹历史）

## 🚀 v1.1 新增的 10 项产品改进

| # | 改进 | 落地 |
|---|------|------|
| 1 | **人设与细纲同步生成 + HITL 确认后写 L3** | `chapter_outlines.proposed_characters` + `engine.confirm_chapter_characters()` |
| 2 | **大纲层锁定关键人设** | `outlines.locked_characters` + `characters.locked_fields`，防后期人设颠覆 |
| 3 | **章末钩子检测与自动重写** | `chapters.hook_score` + `HookReview`，评分 <6 自动重写最后 500 字 |
| 4 | **多角色对话 voice 一致性检测** | `characters.voice_samples` + `MemoryPlugin.check_dialogue_voice()` |
| 5 | **伏笔优先级队列 + 呼应倒计时** | `foreshadowings.deadline_chapter` + `is_overdue`，自动告警 |
| 6 | **章节情感曲线可视化** | 4 维度（紧张/舒缓/沉重/欢快）+ WebUI 折线图 |
| 7 | **写作指纹增量学习（loom-novel 深度接入）** | 用户编辑正文 → diff → 指纹库 → 自动注入下次创作 |
| 8 | **评审员 Agent 池（4 视角加权）** | 保守派/文学派/商业派/老读者派，商业派权重 1.2 |
| 9 | **创作会话回放** | 基于 `events` 表，WebUI 时间轴展示 |
| 10 | **模型成本预算与告警** | `llm_usage` 表 + 项目每日预算，超限自动降级到本地模型 |
| 附加 | **跨章节剧情事件因果图** | `plot_events` 表 + Mermaid 自动渲染 |

## 🚀 v1.2 新增的 6 项产品改进

| # | 改进 | 落地 |
|---|------|------|
| 1 | **顶层项目选择器 + 全局隔离** | `gr.State` 全局 project_id，所有 Tab 自动按项目过滤 |
| 2 | **题材扩展到 18 种** | `SUPPORTED_GENRES`（仙侠/玄幻/武侠/都市/言情/悬疑/治愈/科幻/历史/军事/游戏/奇幻/恐怖/轻小说/末世/青春/职场/二次元） |
| 3 | **情感线设置（7 种）** | `ProjectConfig.romance_type` + `SUPPORTED_ROMANCE_TYPES`（无情感线/言情BG/GL/BL/后宫/多角恋/单向暗恋） |
| 4 | **LLM 智能多 Provider 调用** | `pick_smart()` 按任务复杂度评分选 Provider，减少 30-50% token |
| 5 | **范文可删除** | `StylePlugin.delete_corpus()` + WebUI 删除按钮 |
| 6 | **新建项目后自动跳转 + 精简输入** | 创建后自动选中新项目，情节节点可选（留空 = AI 自主推进） |

## 🔧 项目结构

```
ainovel-agent/
├── ainovel_engine/         # Python 核心包
│   ├── core/               # 核心引擎（Engine / Scheduler / Quality / Checkpoint）
│   ├── data/               # 数据层（Database / StatePool）
│   ├── llm/                # LLM 路由（OpenAI 兼容 + 分级调度）
│   ├── style/              # 文风 RAG + 去 AI 化（novel-harness 等价）
│   ├── memory/             # 三层记忆（Morpheus 等价）
│   ├── agents/             # 多 Agent 流水线（Mo-Shen 等价 + HITL）
│   ├── plugins/            # 第三方仓库胶水适配层
│   ├── utils/              # 工具
│   ├── cli.py              # CLI 入口
│   └── config.py           # 配置
├── webui/                  # Gradio WebUI
├── third_party/            # 真实开源仓库源码
│   ├── ainovel-cli/        # Go 真实仓库（Apache-2.0）
│   ├── loom-novel/         # Python 真实仓库（MIT）
│   ├── OpenNovel/          # Python 真实仓库（MIT）
│   └── Mo-Shen/            # Python 真实仓库（MIT）
├── configs/config.yaml     # 默认配置
├── examples/               # 示例项目 + 范文 + 初始化脚本
├── docs/                   # 文档（PDF + Markdown）
├── tests/                  # 测试
├── docker/                 # Docker 部署文件
├── Dockerfile              # 主 Dockerfile
├── docker-compose.yml      # 一键编排
├── requirements.txt        # 依赖
├── pyproject.toml          # 项目元数据
└── README.md
```

## 🛣️ 落地实施计划（21 天）

| 阶段 | 时间 | 目标 | 状态 |
|------|------|------|------|
| 一 | 第 1-5 天 | 环境搭建 & 核心引擎落地 | ✅ |
| 二 | 第 6-10 天 | 文风模块接入 & 去 AI 化 | ✅ |
| 三 | 第 11-17 天 | 记忆模块 & 人机协同整合 | ✅ |
| 四 | 第 18-21 天 | 可视化界面封装 & 整体验收 | ✅ |

详见 [docs/产品说明书.md](./docs/产品说明书.md) 第四章。

## 📝 License

本整合项目源码（除 `third_party/` 下第三方仓库）采用 **Apache-2.0** 协议。

`third_party/` 下各开源项目的 License 各自独立，详见 [THIRD_PARTY.md](./THIRD_PARTY.md)。

## 🤝 致谢

感谢以下开源项目为本整合方案提供的核心能力：

- [voocel/ainovel-cli](https://github.com/voocel/ainovel-cli) - AI 小说 CLI 引擎
- [WadeZhao23/loom-novel](https://github.com/WadeZhao23/loom-novel) - 写作指纹复刻
- [Cppys/OpenNovel](https://github.com/Cppys/OpenNovel) - 网文平台发布
- [wwxxzz666/Mo-Shen](https://github.com/wwxxzz666/Mo-Shen) - 多智能体写作流水线
- [manhai934/novel-harness](https://github.com/manhai934/novel-harness) - 文风知识包结构参考
- [papysans/Morpheus](https://github.com/papysans/Morpheus) - 三层记忆架构参考
