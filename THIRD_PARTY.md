# 第三方开源组件清单

本整合项目（ainovel-agent）集成了以下 6 个开源项目的代码或设计。各项目 License 独立，使用前请仔细阅读。

## 一、可直接克隆并商用的项目（3 个）

### 1. ainovel-cli（核心引擎参考）

- **仓库**：https://github.com/voocel/ainovel-cli
- **License**：Apache-2.0
- **Star**：1511（截至 2026-07-25）
- **主语言**：Go
- **集成方式**：
  - 真实仓库克隆到 `third_party/ainovel-cli/`
  - 由于本系统采用 Python 主语言（说明书要求），自研 Python 等价核心引擎 `ainovel_engine/core/`
  - ainovel-cli 的 Go 二进制可作为可选后端通过 subprocess 调用
- **保留版权声明**：`third_party/ainovel-cli/LICENSE`

### 2. loom-novel（写作指纹复刻）

- **仓库**：https://github.com/WadeZhao23/loom-novel
- **License**：MIT
- **Star**：202
- **主语言**：Python
- **集成方式**：
  - 真实仓库克隆到 `third_party/loom-novel/`
  - 通过 `ainovel_engine/plugins/loom/adapter.py` 调用其 Python 模块
  - 核心特色：写作指纹只学习用户手改，绝不学 AI 输出
- **保留版权声明**：`third_party/loom-novel/LICENSE`

### 3. OpenNovel（网文平台一键发布）

- **仓库**：https://github.com/Cppys/OpenNovel
- **License**：MIT
- **Star**：23
- **主语言**：Python
- **集成方式**：
  - 真实仓库克隆到 `third_party/OpenNovel/`
  - 通过 `ainovel_engine/plugins/opennovel/adapter.py` 调用
  - 番茄发布能力直接复用，起点/七猫/晋江通过自研扩展层支持
- **保留版权声明**：`third_party/OpenNovel/LICENSE`

## 二、可直接克隆但需注意维护状态的项目（1 个）

### 4. Mo-Shen 墨神（多智能体流水线）

- **仓库**：https://github.com/wwxxzz666/Mo-Shen
- **License**：MIT
- **Star**：6
- **主语言**：Python
- **集成方式**：
  - 真实仓库克隆到 `third_party/Mo-Shen/`
  - 通过 `ainovel_engine/plugins/mo_shen/adapter.py` 调用其 `storyagents` 模块
  - **自研扩展**：原项目缺人机协同审核（HITL），本系统在 `ainovel_engine/agents/pipeline.py` 中实现了 7 Agent + 三档工作流 + HITL 节点
- **保留版权声明**：`third_party/Mo-Shen/LICENSE`

## 三、仅参考设计、自研等价实现的项目（2 个）

### 5. novel-harness（文风 RAG + 去 AI 化）

- **仓库**：https://github.com/manhai934/novel-harness
- **License**：**CC BY-NC-SA 4.0** ⚠️
- **风险**：
  - NC（NonCommercial）：禁止商业使用
  - SA（ShareAlike）：衍生作品必须采用相同协议
- **集成方式**：
  - **不克隆源码**到 `third_party/`
  - 仅参考其 `.harness/knowledge` 知识包结构和去 AI 味规则文档
  - 在 `ainovel_engine/style/plugin.py` 中自研等价实现（文风特征提取 + RAG 检索 + 去 AI 化后处理）
- **保留**：`ainovel_engine/style/plugin.py` 中的实现为本团队独立创作

### 6. Morpheus（三层记忆框架）

- **仓库**：https://github.com/papysans/Morpheus
- **License**：**无 LICENSE 文件**（默认 all rights reserved）⚠️
- **风险**：无明确授权，不可直接使用源码
- **集成方式**：
  - **不克隆源码**到 `third_party/`
  - 仅参考其 L1/L2/L3 三层记忆 + 运行态记忆 + 摘要压缩的架构设计
  - 在 `ainovel_engine/memory/plugin.py` 中自研等价实现（L1 短期 / L2 中期 / L3 长期 + 人设永久锁定 + 伏笔自动追踪）
- **保留**：`ainovel_engine/memory/plugin.py` 中的实现为本团队独立创作

## 四、License 风险矩阵

| 项目 | License | 商用 | 闭源衍生 | SaaS 服务 | 备注 |
|------|---------|------|---------|----------|------|
| ainovel-cli | Apache-2.0 | ✅ | ✅（需保留 NOTICE） | ✅ | 宽松 |
| loom-novel | MIT | ✅ | ✅（需保留版权声明） | ✅ | 宽松 |
| OpenNovel | MIT | ✅ | ✅（需保留版权声明） | ✅ | 宽松，但维护停滞 |
| Mo-Shen | MIT | ✅ | ✅（需保留版权声明） | ✅ | Star 较低 |
| novel-harness | CC BY-NC-SA 4.0 | ❌ | ❌ | ❌ | 仅参考结构 |
| Morpheus | 无 | ❌ | ❌ | ❌ | 仅参考设计 |

## 五、维护活跃度

| 项目 | 最后 commit | 活跃度 | 建议 |
|------|-------------|--------|------|
| ainovel-cli | 2026-07-25 | 🟢 极度活跃 | 可作为核心依赖 |
| loom-novel | 2026-07-21 | 🟢 极度活跃 | 可作为核心依赖 |
| novel-harness | 2026-07-03 | 🟢 活跃 | 仅架构参考（License 限制） |
| Mo-Shen | 2026-07-10 | 🟢 活跃 | Star 仅 6，需观察 |
| Morpheus | 2026-03-22 | 🟡 停滞 4 个月 | 不可作核心依赖 |
| OpenNovel | 2026-03-01 | 🟡 停滞 5 个月 | 需 fork 后自维护 |

## 六、使用建议

1. **生产环境**：直接使用本系统的自研实现（`ainovel_engine/`），无需依赖 `third_party/` 下的真实仓库源码。
2. **研究/学习**：可参考 `third_party/` 下的真实仓库源码，但需遵守各自 License。
3. **商业部署**：禁止使用 novel-harness 的源码（CC BY-NC-SA 4.0），需用 `ainovel_engine/style/plugin.py` 的等价实现。
4. **二次开发**：Morpheus 仓库无 License，不可直接 fork 后商用，需用 `ainovel_engine/memory/plugin.py` 的等价实现。

## 七、致谢

感谢以上 6 个开源项目的作者，为本整合方案提供了核心设计灵感与基础能力。
