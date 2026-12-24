"""
插件胶水层 - 将 third_party 下的真实开源项目适配为统一插件接口
- novel_harness: 调用 third_party/novel-harness 仓库代码（NC 协议，仅参考结构）
- mo_shen: 调用 third_party/Mo-Shen 仓库（MIT）
- morpheus: 调用 third_party/Morpheus 仓库（无 license，仅参考）
- loom: 调用 third_party/loom-novel 仓库（MIT）
- opennovel: 调用 third_party/OpenNovel 仓库（MIT）

每个胶水模块通过 subprocess 或直接 import 调用真实仓库的入口，
并把输入输出格式统一为本系统的标准格式（说明书 5.1）
"""
