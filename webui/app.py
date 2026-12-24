"""
ainovel-agent Gradio WebUI v1.3

v1.3 改进：
1. 修复创建项目跳转 Bug（_on_create outputs 顺序错位）
2. 系统配置可编辑：在 WebUI 录入 Provider/模型/预算，保存后存入 config.yaml
3. 界面优化：Soft 主题、卡片布局、彩色按钮、进度提示、合理间距

Tab 结构（7 个）：
- 项目管理（创建 + 选择 + 列表）
- 创作工作台（精简输入，AI 自主推进）
- 记忆库（按项目过滤）
- 多 Agent 流水线
- 发布导出
- v1.1 高级功能
- 系统配置（v1.3: 可编辑保存）
"""
from __future__ import annotations

import logging
import os
import sys
import time
import json
import copy
from pathlib import Path
from typing import Any, Dict, List, Optional

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import gradio as gr

from ainovel_engine.config import (
    get_config, AppConfig, SUPPORTED_GENRES, SUPPORTED_ROMANCE_TYPES,
    LLMProviderConfig, ModelRouterConfig, reset_config, PRESET_WRITING_RULES,
)
from ainovel_engine.core import Engine
from ainovel_engine.data import get_database, get_state_pool, Step
from ainovel_engine.utils import setup_logging

logger = logging.getLogger(__name__)


# ============ 全局引擎单例 ============

_engine: Optional[Engine] = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        setup_logging()
        _engine = Engine()
        _engine.startup()
    return _engine


# ============ 项目选择器辅助 ============

def get_project_choices() -> List[str]:
    """获取项目下拉选项（label 格式：#ID - name (genre)）"""
    engine = get_engine()
    projects = engine.list_projects()
    if not projects:
        return []
    return [f"#{p['id']} - {p['name']} ({p['genre']})" for p in projects]


def parse_project_id(label: str) -> Optional[int]:
    """从下拉选项 label 解析项目 ID"""
    if not label or not label.startswith("#"):
        return None
    try:
        return int(label.split(" - ")[0].lstrip("#"))
    except Exception:
        return None


def refresh_all_tables(pid: int):
    """根据项目 ID 刷新所有表格"""
    if not pid:
        return ([], [], [], [], [], [], [], [], "", "")
    info, corpus, chapters, chars, fs, overdue = on_project_selected(pid)
    return (
        info,                                    # current_project_info (markdown)
        corpus,                                  # corpus_table
        list_chapters_for_project(pid),          # publish chapters_table
        chars,                                   # memory chars_table
        fs,                                      # memory fs_table
        overdue,                                 # memory overdue_table
        list_memories_for_project(pid, "全部"),  # memory mem_table
        list_fingerprints_ui(pid),               # adv fp_table
        "请先查询用量",                          # adv usage_box
        get_event_replay(pid, 50),               # adv replay_box
    )


def on_project_selected(project_id):
    """项目选择变更时的回调"""
    if not project_id:
        return "请先选择项目", [], [], [], [], None
    engine = get_engine()
    p = engine.db.get_project(int(project_id))
    if not p:
        return f"项目 {project_id} 不存在", [], [], [], [], None
    # v1.9: 显示全部题材（从 genres JSON 解析）
    import json as _json
    genres = p.get("genres", "[]")
    if isinstance(genres, str):
        try:
            genres = _json.loads(genres)
        except Exception:
            genres = [p.get("genre", "")]
    if not genres:
        genres = [p.get("genre", "")]
    genres_str = "、".join(genres)
    # v1.9: 显示写作限制
    writing_rules = p.get("writing_rules", "[]")
    if isinstance(writing_rules, str):
        try:
            writing_rules = _json.loads(writing_rules)
        except Exception:
            writing_rules = []
    rules_str = "\n".join(f"- {r}" for r in writing_rules) if writing_rules else "无"
    info = (
        f"### 📌 当前项目：**{p['name']}**\n\n"
        f"| 字段 | 值 |\n|------|----|\n"
        f"| 题材 | {genres_str} |\n"
        f"| 情感线 | {p.get('romance_type') or '无情感线'} |\n"
        f"| 状态 | {p['status']} |\n"
        f"| 目标字数 | {p['target_words']:,} |\n"
        f"| 单章字数 | {p['chapter_words']} |\n"
        f"| 创建时间 | {p['created_at']} |\n\n"
        f"**写作限制：**\n{rules_str}"
    )
    corpus = list_corpus_for_project(project_id)
    chapters = list_chapters_for_project(project_id)
    characters = list_characters_for_project(project_id)
    foreshadowings = list_foreshadowings_for_project(project_id, "全部")
    overdue = get_overdue_for_project(project_id)
    return info, corpus, chapters, characters, foreshadowings, overdue


# ============ 项目管理 Tab ============

def list_projects_table():
    engine = get_engine()
    projects = engine.list_projects()
    if not projects:
        return [["（暂无项目）", "", "", "", "", ""]]
    return [[p["id"], p["name"], p["genre"],
             p.get("romance_type") or "无情感线",
             p["status"], p["created_at"]]
            for p in projects]


def create_new_project(name, genres, romance_type, target_words, chapter_words,
                      pace, style_intensity, review_strictness, mode,
                      writing_rules=None,
                      focused_references=None):
    """创建新项目（v1.4: 多题材 + v1.9: 写作限制）"""
    if not name or not name.strip():
        return "❌ 项目名不能为空", None, None
    if not genres:
        genres = ["仙侠"]
    elif isinstance(genres, str):
        genres = [genres]
    genre = genres[0]
    engine = get_engine()
    try:
        ctx = engine.create_project(
            name=name.strip(), genre=genre, genres=genres,
            romance_type=romance_type,
            target_words=int(target_words),
            chapter_words=int(chapter_words),
            plot_pace=pace,
            style_intensity=float(style_intensity),
            review_strictness=float(review_strictness),
            workflow_mode=mode,
            focused_references=focused_references or [],
            writing_rules=writing_rules or [],
        )
        rules_count = len(writing_rules) if writing_rules else 0
        msg = (f"✓ 项目已创建：**{name}** (id={ctx.project_id})\n\n"
               f"题材：{', '.join(genres)} | 情感线：{romance_type}\n"
               f"写作限制：{rules_count} 条\n\n"
               f"已自动切换到该项目，可在「创作工作台」开始创作")
        return msg, int(ctx.project_id), list_projects_table()
    except Exception as e:
        logger.exception("创建项目失败")
        return f"❌ 创建失败：{e}", None, None


def build_project_tab():
    with gr.Tab("📚 项目管理", id=0):
        gr.Markdown("## 📚 项目管理\n选择当前项目后，所有 Tab 自动按项目过滤")
        with gr.Row():
            with gr.Column(scale=2):
                gr.Markdown("### 🎯 选择当前项目")
                current_project = gr.Dropdown(
                    choices=get_project_choices(),
                    label="当前项目",
                    info="选中后，其他 Tab 自动按该项目过滤数据",
                    interactive=True,
                    show_label=False,
                )
                with gr.Row():
                    refresh_projects_btn = gr.Button("🔄 刷新列表", size="sm")
                    delete_project_btn = gr.Button("🗑️ 删除当前项目", variant="stop", size="sm")
                current_project_info = gr.Markdown("（请先选择项目）")

            with gr.Column(scale=3):
                gr.Markdown("### ➕ 新建项目")
                name = gr.Textbox(label="项目名称 *", placeholder="例：青云剑纪",
                                  lines=1)
                # v1.4: 题材改为 CheckboxGroup 多选
                genres = gr.CheckboxGroup(
                    choices=SUPPORTED_GENRES,
                    value=["仙侠"],
                    label="题材（可多选，v1.4: 40+ 种）",
                    info="一部小说可包含多题材，如：仙侠+穿越+重生",
                )
                romance_type = gr.Dropdown(
                    choices=SUPPORTED_ROMANCE_TYPES, value="无情感线",
                    label="情感线",
                )
                with gr.Accordion("⚙️ 高级参数（默认即可，AI 会自动优化）",
                                  open=False):
                    target_words = gr.Slider(100_000, 2_000_000, value=1_000_000,
                                             step=100_000, label="目标字数")
                    chapter_words = gr.Slider(1000, 8000, value=3000,
                                              step=500, label="单章字数")
                    pace = gr.Dropdown(
                        choices=["slow", "medium", "fast"],
                        value="medium", label="剧情节奏",
                    )
                    with gr.Row():
                        style_intensity = gr.Slider(0, 1, value=0.7, step=0.1,
                                                    label="文风强度")
                        review_strictness = gr.Slider(0, 1, value=0.6, step=0.1,
                                                       label="审核严格度")
                    mode = gr.Dropdown(
                        choices=[("全自动（auto）", "auto"),
                                ("半人工（semi）★推荐", "semi"),
                                ("全手动（manual）", "manual")],
                        value="semi", label="工作流模式",
                    )
                    # v1.9: 写作限制
                    writing_rules = gr.CheckboxGroup(
                        choices=PRESET_WRITING_RULES,
                        value=["不要使用破折号（——）", "不要使用省略号（……）"],
                        label="写作限制（去 AI 味，可多选）",
                        info="创作时强制遵守这些限制，如不用破折号、不用排比等",
                    )
                create_btn = gr.Button("🚀 创建项目", variant="primary", size="lg")
                status_box = gr.Markdown("")

        gr.Markdown("### 📋 项目列表")
        projects_table = gr.Dataframe(
            headers=["ID", "名称", "题材", "情感线", "状态", "创建时间"],
            datatype=["number", "str", "str", "str", "str", "str"],
            value=list_projects_table,
            interactive=False,
            wrap=True,
        )

        return {
            "current_project": current_project,
            "refresh_projects_btn": refresh_projects_btn,
            "delete_project_btn": delete_project_btn,
            "current_project_info": current_project_info,
            "name": name, "genres": genres, "romance_type": romance_type,
            "target_words": target_words, "chapter_words": chapter_words,
            "pace": pace, "style_intensity": style_intensity,
            "review_strictness": review_strictness, "mode": mode,
            "writing_rules": writing_rules,
            "create_btn": create_btn, "status_box": status_box,
            "projects_table": projects_table,
        }


# ============ 范文管理（嵌入工作台） ============

def list_corpus_for_project(project_id):
    """v1.5: 列出全部范文（全局共享），显示自动识别的题材/作者"""
    if not project_id:
        return [["（请先选择项目）", "", "", "", ""]]
    engine = get_engine()
    if not engine.style_plugin:
        return [["（文风插件未启用）", "", "", "", ""]]
    refs = engine.style_plugin.list_corpus()
    if not refs:
        return [["（暂无范文，可在下方上传）", "", "", "", ""]]
    import json as _json
    result = []
    for r in refs:
        # 解析 genres（可能是 JSON 字符串或 list）
        genres = r.get("genres", [])
        if isinstance(genres, str):
            try:
                genres = _json.loads(genres)
            except Exception:
                genres = [genres] if genres else []
        if not genres and r.get("genre"):
            genres = [r["genre"]]
        genres_str = ", ".join(genres) if genres else "(未识别)"
        author = r.get("author", "") or "(未识别)"
        result.append([r["id"], r["name"], genres_str, author, r["uploaded_at"]])
    return result


def upload_references_batch(files, project_id):
    """v1.5: 批量上传范文（自动识别题材/作者，无需手动填）"""
    if not files:
        return "❌ 请选择至少一个文件", None
    engine = get_engine()
    if not engine.style_plugin:
        return "❌ 文风插件未启用", None
    results = []
    success_count = 0
    for f in files:
        try:
            content = Path(f.name).read_text(encoding="utf-8")
            name = Path(f.name).stem
            ref_id = engine.style_plugin.import_corpus(
                name=name, content=content,
                extract_all=True,  # v1.5: 自动识别题材/作者 + 提取全部特征
            )
            # 获取识别结果
            ref = engine.db.get_reference(ref_id)
            identified_genres = ref.get("genres", []) if ref else []
            identified_author = ref.get("author", "") if ref else ""
            results.append({
                "name": name,
                "ref_id": ref_id,
                "genres": identified_genres,
                "author": identified_author,
            })
            success_count += 1
        except Exception as e:
            results.append({
                "name": Path(f.name).stem if hasattr(f, "name") else "未知",
                "error": str(e),
            })
    # 生成结果摘要
    lines = [f"✓ 批量上传完成：成功 {success_count}/{len(files)} 篇\n"]
    for r in results:
        if "error" in r:
            lines.append(f"❌ {r['name']}：{r['error']}")
        else:
            genres_str = ", ".join(r["genres"]) if r["genres"] else "(未识别)"
            author_str = r["author"] or "(未识别)"
            lines.append(f"✓ {r['name']} (id={r['ref_id']})")
            lines.append(f"   题材：{genres_str} | 作者风格：{author_str}")
    return "\n".join(lines), list_corpus_for_project(project_id)


def delete_reference(ref_id, project_id):
    if not ref_id:
        return "❌ 请输入范文 ID", None
    engine = get_engine()
    if not engine.style_plugin:
        return "❌ 文风插件未启用", None
    ok = engine.style_plugin.delete_corpus(int(ref_id))
    if ok:
        return f"✓ 范文 id={ref_id} 已删除", list_corpus_for_project(project_id)
    return f"❌ 范文 id={ref_id} 不存在", None


def view_reference_features(ref_id):
    """v1.5: 显示范文的全部特征（识别的题材/作者 + 6 类特征）"""
    if not ref_id:
        return "请输入范文 ID"
    engine = get_engine()
    if not engine.style_plugin:
        return "文风插件未启用"
    ref = engine.db.get_reference(int(ref_id))
    if not ref:
        return "范文不存在"
    lines = [f"## 范文：{ref['name']}\n"]
    # v1.5: 自动识别的题材/作者
    genres = ref.get("genres", [])
    if isinstance(genres, str):
        try:
            import json
            genres = json.loads(genres)
        except Exception:
            genres = [genres] if genres else []
    author = ref.get("author", "")
    lines.append(f"### 自动识别\n")
    lines.append(f"- **题材**：{', '.join(genres) if genres else '(未识别)'}")
    lines.append(f"- **作者风格**：{author or '(未识别)'}\n")
    # 6 类特征
    feature_names = {
        "style_features": "文笔文风",
        "character_features": "人设特征",
        "naming_features": "起名风格",
        "outline_features": "大纲结构",
        "foreshadowing_features": "伏笔模式",
        "mindmap_features": "思维导图",
    }
    for field, label in feature_names.items():
        feat = ref.get(field, {})
        if not feat:
            continue
        lines.append(f"### {label}")
        if field == "style_features":
            lines.append(feat.get("raw_summary", "(暂无 LLM 摘要)"))
            lines.append(f"\n- 平均句长：{feat.get('avg_sentence_length', 0):.1f} 字")
            lines.append(f"- 平均段长：{feat.get('avg_paragraph_length', 0):.1f} 字")
            lines.append(f"- 对话占比：{feat.get('dialogue_ratio', 0) * 100:.1f}%")
            lines.append(f"- 高频词：{', '.join(feat.get('common_words', [])[:15])}")
        else:
            for k, v in feat.items():
                if isinstance(v, list):
                    v = ", ".join(str(x) for x in v)
                lines.append(f"- **{k}**：{v}")
        lines.append("")
    return "\n".join(lines) if len(lines) > 5 else "暂无特征数据"


def build_corpus_section():
    """v1.6: 范文管理（极简上传 + 重新识别）"""
    gr.Markdown(
        "---\n## 📖 范文知识库（全局共享）\n"
        "v1.6: **批量上传**，自动识别题材/作者/6类特征；未识别的可在下方重新识别"
    )
    with gr.Row():
        with gr.Column(scale=1):
            gr.Markdown("### 📤 批量上传范文")
            file = gr.File(label="选择一个或多个 TXT/MD 文件",
                          file_types=[".txt", ".md"],
                          file_count="multiple",
                          )
            upload_btn = gr.Button("📤 上传并自动识别特征", variant="primary")
            upload_status = gr.Markdown("")
            # v1.6: 重新识别未识别的范文
            gr.Markdown("---\n### 🔍 重新识别")
            gr.Markdown("如范文显示\"(未识别)\"，点击下方按钮重新识别")
            reidentify_btn = gr.Button("🔍 批量重新识别未识别范文", variant="secondary")
            reidentify_status = gr.Markdown("")
        with gr.Column(scale=2):
            gr.Markdown("### 📚 已入库范文（自动识别题材/作者）")
            corpus_table = gr.Dataframe(
                headers=["ID", "名称", "自动识别题材", "作者风格", "上传时间"],
                datatype=["number", "str", "str", "str", "str"],
                value=lambda: list_corpus_for_project(1),
                interactive=False,
                wrap=True,
            )
            with gr.Row():
                refresh_btn = gr.Button("🔄 刷新", size="sm")
                view_ref_id = gr.Number(label="查看特征 ID", value=1,
                                       precision=0, scale=1)
                view_btn = gr.Button("🔍 查看", size="sm", scale=1)
                del_ref_id = gr.Number(label="删除 ID", value=1,
                                      precision=0, scale=1)
                del_btn = gr.Button("🗑️ 删除", variant="stop", size="sm", scale=1)
            features_box = gr.Markdown("")
    return {
        "file": file,
        "upload_btn": upload_btn, "upload_status": upload_status,
        "reidentify_btn": reidentify_btn, "reidentify_status": reidentify_status,
        "corpus_table": corpus_table, "refresh_btn": refresh_btn,
        "view_ref_id": view_ref_id, "view_btn": view_btn,
        "del_ref_id": del_ref_id, "del_btn": del_btn,
        "features_box": features_box,
    }


# ============ 创作工作台（精简版） ============

def generate_worldview(project_id):
    if not project_id:
        return "❌ 请先选择项目", ""
    engine = get_engine()
    ctx = engine.load_project(int(project_id))
    if not ctx:
        return f"❌ 项目不存在：{project_id}", ""
    try:
        worldview = engine.run_worldview(ctx)
        return f"✓ 世界观已生成（{len(worldview)} 字）", worldview
    except Exception as e:
        return f"❌ 失败：{e}", ""


# v1.6: 世界观交互式生成回调

def gen_worldview_candidates(project_id, count):
    """生成多个世界观候选（v1.7: 同时返回 Markdown 展示 + CheckboxGroup choices）"""
    if not project_id:
        return "❌ 请先选择项目", "（请先选择项目）", []
    engine = get_engine()
    try:
        candidates = engine.generate_worldview_candidates(
            int(project_id), int(count),
        )
        if not candidates:
            return "❌ 未生成候选", "（未生成候选）", []
        # v1.7: Markdown 展示所有候选
        md_lines = ["### 📋 世界观候选列表\n"]
        choices = []
        for i, c in enumerate(candidates):
            md_lines.append(f"**{i+1}.** {c['summary']}")
            md_lines.append("")
            choices.append(f"{i+1}. {c['summary']}")
        md_text = "\n".join(md_lines)
        status = f"✓ 已生成 {len(candidates)} 个世界观候选，请在下方勾选满意的"
        return status, md_text, choices
    except Exception as e:
        return f"❌ 失败：{e}", f"❌ 失败：{e}", []


def expand_selected_worldview(project_id, selected_choices):
    """对选中的世界观候选进行详细补充"""
    if not project_id:
        return "❌ 请先选择项目", ""
    if not selected_choices:
        return "❌ 请先选择至少一个候选", ""
    engine = get_engine()
    summaries = []
    for choice in selected_choices:
        if ". " in choice:
            summaries.append(choice.split(". ", 1)[1])
        else:
            summaries.append(choice)
    try:
        worldview = engine.expand_worldview(int(project_id), summaries)
        return f"✓ 世界观已详细补充（{len(worldview)} 字），请检查后点击「✅ 确认世界观」", worldview
    except Exception as e:
        return f"❌ 失败：{e}", ""


def confirm_worldview(project_id, worldview):
    """v1.7: 确认世界观存入记忆库"""
    if not project_id:
        return "❌ 请先选择项目"
    if not worldview or not worldview.strip():
        return "❌ 世界观内容不能为空"
    engine = get_engine()
    return engine.confirm_worldview(int(project_id), worldview)


def confirm_outline(project_id, outline):
    """v1.7: 确认大纲存入记忆库"""
    if not project_id:
        return "❌ 请先选择项目"
    if not outline or not outline.strip():
        return "❌ 大纲内容不能为空"
    engine = get_engine()
    return engine.confirm_outline(int(project_id), outline)


def suggest_wv_modifications(project_id, worldview, feedback):
    """对世界观提供建议修改"""
    if not project_id or not worldview:
        return "❌ 请先生成世界观", ""
    engine = get_engine()
    try:
        result = engine.suggest_worldview_modifications(
            int(project_id), worldview, feedback,
        )
        # 提取修改后的世界观
        new_wv = result
        if "## 修改后的世界观" in result:
            new_wv = result.split("## 修改后的世界观", 1)[1].strip()
        return f"✓ 建议修改完成", new_wv, result
    except Exception as e:
        return f"❌ 失败：{e}", worldview, ""


def merge_selected_worldviews(project_id, wv_text):
    """融合多个世界观（用户在文本框中用 --- 分隔多个方案）"""
    if not project_id or not wv_text:
        return "❌ 请先输入世界观内容", ""
    engine = get_engine()
    # 按 --- 分割多个方案
    parts = [p.strip() for p in wv_text.split("---") if p.strip()]
    if len(parts) < 2:
        return "❌ 请输入至少 2 个方案（用 --- 分隔）", ""
    try:
        merged = engine.merge_worldviews(int(project_id), parts)
        return f"✓ 已融合 {len(parts)} 个方案", merged
    except Exception as e:
        return f"❌ 失败：{e}", ""


def suggest_outline_mod(project_id, outline, feedback):
    """对大纲提供建议修改"""
    if not project_id or not outline:
        return "❌ 请先生成大纲", "", ""
    engine = get_engine()
    try:
        result = engine.suggest_outline_modifications(
            int(project_id), outline, feedback,
        )
        new_outline = outline
        if "## 修改后的大纲" in result:
            new_outline = result.split("## 修改后的大纲", 1)[1].strip()
        return f"✓ 建议修改完成", new_outline, result
    except Exception as e:
        return f"❌ 失败：{e}", outline, ""


def suggest_chapter_outline_mod(project_id, chapter_no, ch_outline, feedback):
    """对细纲提供建议修改"""
    if not project_id or not ch_outline:
        return "❌ 请先生成细纲", "", ""
    engine = get_engine()
    try:
        result = engine.suggest_chapter_outline_modifications(
            int(project_id), int(chapter_no), ch_outline, feedback,
        )
        new_outline = ch_outline
        if "## 修改后的细纲" in result:
            new_outline = result.split("## 修改后的细纲", 1)[1].strip()
        return f"✓ 建议修改完成", new_outline, result
    except Exception as e:
        return f"❌ 失败：{e}", ch_outline, ""


def reidentify_all_corpus(project_id):
    """v1.6: 批量重新识别未识别的范文"""
    engine = get_engine()
    if not engine.style_plugin:
        return "❌ 文风插件未启用", None
    result = engine.reidentify_all_unidentified_corpus()
    lines = [f"## 批量重新识别结果\n"]
    lines.append(f"- 待识别：{result['total']} 篇")
    lines.append(f"- 成功：{result['success']} 篇")
    lines.append(f"- 失败：{result['failed']} 篇\n")
    if result["details"]:
        lines.append("### 详情")
        for d in result["details"]:
            if d["status"] == "success":
                genres = ", ".join(d.get("genres", []))
                lines.append(f"✓ {d['name']} (id={d['ref_id']}): {genres}")
            else:
                lines.append(f"❌ {d['name']} (id={d['ref_id']}): 识别失败")
    return "\n".join(lines), list_corpus_for_project(project_id)


def generate_outline(project_id):
    if not project_id:
        return "❌ 请先选择项目", ""
    engine = get_engine()
    ctx = engine.load_project(int(project_id))
    if not ctx:
        return f"❌ 项目不存在：{project_id}", ""
    try:
        outline = engine.run_outline(ctx)
        pending = engine.get_pending_hitl(int(project_id))
        if pending:
            return (f"✓ 大纲已生成（{len(outline)} 字）\n\n"
                    f"⏸️ **触发人工审核**：{pending.get('review_name', '')}\n"
                    f"请在下方 HITL 审核区确认或驳回。"), outline
        return f"✓ 大纲已生成（{len(outline)} 字）", outline
    except Exception as e:
        return f"❌ 失败：{e}", ""


def run_chapter_creation(project_id, chapter_no, plot_points_str,
                        do_review, do_revise):
    if not project_id or not chapter_no:
        return "❌ 请选择项目并填写章节号", "", "", ""
    engine = get_engine()
    ctx = engine.load_project(int(project_id))
    if not ctx:
        return f"❌ 项目不存在：{project_id}", "", "", ""
    plot_points = [p.strip() for p in (plot_points_str or "").split("|") if p.strip()]
    if not plot_points:
        plot_points = ["（AI 自主推进情节）"]
    try:
        result = engine.run_chapter(
            ctx, int(chapter_no), plot_points,
            do_review=do_review, do_revise=do_revise,
        )
        review = result.get("review")
        review_text = format_review_report(review) if review else "（未启用评审）"
        return (
            f"✓ 第 {chapter_no} 章创作完成（{result['word_count']} 字）",
            result["chapter_outline"],
            result["chapter_content"],
            review_text,
        )
    except Exception as e:
        logger.exception("章节创作失败")
        return f"❌ 失败：{e}", "", "", ""


def format_review_report(review: dict) -> str:
    lines = [
        "## 📊 七维评审报告",
        "",
        f"**综合评分**：**{review.get('overall_score', 0):.1f} / 10**  "
        f"{'✅ 通过' if review.get('passed') else '❌ 未通过'}",
    ]
    hook = review.get("hook_review")
    if hook:
        lines.append(
            f"**章末钩子**：{hook.get('score', 0):.1f} / 10  "
            f"{'🔄 已自动重写' if hook.get('needs_rewrite') else '✅ OK'}"
        )
    ec = review.get("emotion_curve")
    if ec and ec.get("scores"):
        scores = ec["scores"]
        lines.append(
            f"**情感曲线**：紧张 {scores.get('紧张', 0):.1f} · "
            f"舒缓 {scores.get('舒缓', 0):.1f} · "
            f"沉重 {scores.get('沉重', 0):.1f} · "
            f"欢快 {scores.get('欢快', 0):.1f}"
        )
    lines.extend([
        "",
        f"> {review.get('summary', '')}",
        "",
        "| 维度 | 评分 | 问题 | 建议 |",
        "|------|------|------|------|",
    ])
    for d in review.get("dimensions", []):
        issues = "; ".join(d.get("issues", [])) or "—"
        sugg = "; ".join(d.get("suggestions", [])) or "—"
        lines.append(f"| {d['name_zh']} | {d['score']:.1f} | {issues} | {sugg} |")
    return "\n".join(lines)


def get_pending_hitl_info(project_id):
    if not project_id:
        return "请先选择项目", ""
    engine = get_engine()
    pending = engine.get_pending_hitl(int(project_id))
    if not pending:
        return "✅ 无待审核内容", ""
    info = (
        f"### ⏸️ 待审核：**{pending.get('review_name', '')}**\n\n"
        f"**审核类型**：`{pending.get('review_type', '')}`\n\n"
        f"**摘要**：{pending.get('summary', '')}\n\n"
        f"**待审核内容片段**：\n\n```\n{pending.get('subject', '')[:2000]}...\n```"
    )
    return info, pending.get("subject", "")


def approve_pending_hitl(project_id, modifications):
    engine = get_engine()
    mods = {"text": modifications} if modifications else None
    result = engine.approve_hitl(int(project_id), mods)
    return f"✅ 已通过审核：{result.get('review_type', '')}"


def reject_pending_hitl(project_id, reason):
    engine = get_engine()
    result = engine.reject_hitl(int(project_id), reason)
    return f"✗ 已驳回：{result.get('reason', '')}"


def build_workbench_tab():
    with gr.Tab("✍️ 创作工作台", id=1):
        gr.Markdown("## ✍️ 创作工作台\n自动使用当前项目参数，情节节点留空则 AI 自主推进")

        # 范文管理 section（嵌入工作台）
        corpus = build_corpus_section()

        gr.Markdown("---\n## 🌍 第 1 步：生成世界观")
        gr.Markdown("💡 可 AI 生成，也可直接在下方文本框手动填入。确认后点击「✅ 确认世界观」存入记忆库。")
        with gr.Row():
            wv_btn = gr.Button("🌍 一键生成世界观", variant="primary", scale=1)
            confirm_wv_btn = gr.Button("✅ 确认世界观（存入记忆库）", variant="secondary", scale=1)
            wv_status = gr.Markdown("")
        worldview_box = gr.Textbox(
            label="世界观（可编辑：AI 生成后可手动修改，或直接手动填入）",
            lines=8, max_lines=15, interactive=True,
            placeholder="可点击「一键生成世界观」让 AI 生成，也可直接在此手动输入...",
        )

        # v1.7: 世界观交互式生成（多候选展示 + 选择 → 补充 → 融合/修改）
        with gr.Accordion("🎯 世界观交互式生成（推荐：多候选选择 → 补充 → 融合/修改）",
                          open=False):
            gr.Markdown(
                "**交互流程**：\n"
                "1. 点击「生成候选」→ AI 生成 3 个 1-2 句话的世界观方向（下方展示）\n"
                "2. 勾选满意的一个或多个 → 点击「补充详细」→ AI 展开为完整世界观\n"
                "3. 不满意可重新生成候选\n"
                "4. 对结果不满意可在「建议修改」区输入修改意见\n"
                "5. 有多个方案可融合：在文本框中用 `---` 分隔多个方案 → 点击「融合」"
            )
            with gr.Row():
                wv_candidate_count = gr.Slider(2, 5, value=3, step=1,
                                               label="候选数量", scale=1)
                gen_candidates_btn = gr.Button("1️⃣ 生成候选", variant="primary", scale=1)
                wv_candidates_status = gr.Markdown("")
            # v1.7: 候选展示区（Markdown 格式，清晰展示所有候选）
            wv_candidates_display = gr.Markdown("（点击「生成候选」后，候选会展示在这里）")
            wv_candidates = gr.CheckboxGroup(
                choices=[], label="勾选满意的候选（可多选）",
            )
            with gr.Row():
                expand_wv_btn = gr.Button("2️⃣ 补充详细世界观", variant="primary", scale=1)
                regen_candidates_btn = gr.Button("🔄 重新生成候选", scale=1)
            gr.Markdown("---\n### 💡 建议修改 / 融合")
            with gr.Row():
                wv_feedback = gr.Textbox(
                    label="修改意见（可选，留空=AI 自行评估优化）",
                    lines=2, scale=2,
                    placeholder="如：增加魔道势力、修改修炼体系...",
                )
                suggest_wv_btn = gr.Button("💡 建议修改", variant="secondary", scale=1)
            merge_wv_btn = gr.Button("🔀 融合多个方案（在上方文本框用 --- 分隔）",
                                     variant="secondary")
            wv_suggest_result = gr.Markdown("")

        gr.Markdown("---\n## 📋 第 2 步：生成大纲")
        gr.Markdown("💡 可 AI 生成，也可直接手动填入。确认后点击「✅ 确认大纲」存入记忆库，后续细纲/正文将严格遵循。")
        with gr.Row():
            outline_btn = gr.Button("📋 生成大纲", variant="primary", scale=1)
            confirm_outline_btn = gr.Button("✅ 确认大纲（存入记忆库）", variant="secondary", scale=1)
            outline_status = gr.Markdown("")
        outline_box = gr.Textbox(
            label="大纲（可编辑：AI 生成后可手动修改，或直接手动填入）",
            lines=12, max_lines=25, interactive=True,
            placeholder="可点击「生成大纲」让 AI 生成，也可直接在此手动输入...",
        )

        # v1.6: 大纲建议修改
        with gr.Accordion("💡 大纲建议修改", open=False):
            outline_feedback = gr.Textbox(
                label="修改意见（可选，留空=AI 自行评估优化）",
                lines=2,
                placeholder="如：第一卷节奏太慢、伏笔太少...",
            )
            with gr.Row():
                suggest_outline_btn = gr.Button("💡 建议修改大纲", variant="secondary")
                outline_suggest_result = gr.Markdown("")

        gr.Markdown("---\n## 🚀 第 3 步：单章创作")
        with gr.Row():
            chapter_no = gr.Number(label="章节号", value=1, precision=0, scale=1)
            plot_points = gr.Textbox(
                label="情节节点（可选，| 分隔）",
                placeholder="留空 = AI 自主推进情节\n例：林青发现古剑|白帝登场",
                scale=3,
            )
            run_btn = gr.Button("🚀 创作本章", variant="primary", scale=1)
        run_status = gr.Markdown("")
        with gr.Accordion("⚙️ 高级选项", open=False):
            do_review = gr.Checkbox(value=True,
                                    label="启用七维评审 + 钩子 + 情感曲线")
            do_revise = gr.Checkbox(value=True, label="启用自动修正")
        chapter_outline_box = gr.Textbox(
            label="章节细纲（可编辑：AI 生成后可手动修改，或直接手动填入）",
            lines=6, max_lines=12, interactive=True,
        )
        chapter_content_box = gr.Textbox(
            label="章节正文（可编辑：AI 生成后可手动修改，或直接手动填入）",
            lines=12, max_lines=30, interactive=True,
        )
        review_box = gr.Markdown("")

        # v1.6: 细纲建议修改
        with gr.Accordion("💡 细纲建议修改", open=False):
            ch_outline_feedback = gr.Textbox(
                label="修改意见（可选，留空=AI 自行评估优化）",
                lines=2,
                placeholder="如：增加伏笔、调整情节顺序...",
            )
            with gr.Row():
                suggest_ch_outline_btn = gr.Button("💡 建议修改细纲", variant="secondary")
                ch_outline_suggest_result = gr.Markdown("")

        # v1.4: 多 Agent 流水线融入工作台（折叠面板）
        with gr.Accordion("🤖 多 Agent 流水线（7 个专项 Agent 接力创作）",
                          open=False):
            gr.Markdown(
                "**什么是多 Agent 流水线？** 7 个专项 AI Agent 各司其职、"
                "接力完成单章创作：\n"
                "- **大纲师** → **细纲师** → **正文写手** → **纠错员** → "
                "**润色师** → **记忆校验员** → **排版员**\n\n"
                "工作流模式：\n"
                "- `auto` 全自动：7 Agent 自动接力，无人工介入\n"
                "- `semi` 半人工 ★推荐：大纲后 + 正文后插入 2 个人工审核节点\n"
                "- `manual` 全手动：每步都暂停等待人工确认\n"
            )
            with gr.Accordion("📋 已注册 Agent 列表", open=False):
                agents_table = gr.Dataframe(
                    headers=["角色", "tier", "System Prompt"],
                    datatype=["str", "str", "str"],
                    value=list_agents_info, interactive=False, wrap=True,
                )
            gr.Markdown("---\n### 运行流水线")
            with gr.Row():
                agent_chapter_no = gr.Number(label="章节号", value=1,
                                             precision=0, scale=1)
                agent_mode = gr.Dropdown(
                    choices=[("全自动（auto）", "auto"),
                            ("半人工（semi）★推荐", "semi"),
                            ("全手动（manual）", "manual")],
                    value="semi", label="工作流模式", scale=2,
                )
                agent_run_btn = gr.Button("🚀 执行流水线",
                                          variant="primary", scale=1)
            agent_plot_points = gr.Textbox(
                label="情节节点（可选，| 分隔）",
                placeholder="留空 = AI 自主推进", lines=1,
            )
            agent_status_box = gr.Markdown("")
            agent_content_box = gr.Textbox(label="流水线最终正文",
                                            lines=15, max_lines=40)

        gr.Markdown("---\n## ⏸️ 人机协同审核区（HITL）")
        with gr.Row():
            hitl_check_btn = gr.Button("🔍 检查待审核内容")
            hitl_info = gr.Markdown("点击「检查待审核内容」查看")
        hitl_content = gr.Textbox(label="待审核内容", lines=8, max_lines=15,
                                  interactive=False)
        with gr.Row():
            modifications = gr.Textbox(label="修改意见（通过时可选）", lines=2,
                                        scale=2)
            approve_btn = gr.Button("✓ 通过", variant="primary", scale=1)
            reject_reason = gr.Textbox(label="驳回理由", lines=2, scale=2)
            reject_btn = gr.Button("✗ 驳回", variant="stop", scale=1)

        return {
            "corpus": corpus,
            "wv_btn": wv_btn, "wv_status": wv_status, "worldview_box": worldview_box,
            "confirm_wv_btn": confirm_wv_btn,
            "wv_candidate_count": wv_candidate_count,
            "gen_candidates_btn": gen_candidates_btn,
            "wv_candidates_status": wv_candidates_status,
            "wv_candidates_display": wv_candidates_display,
            "wv_candidates": wv_candidates,
            "expand_wv_btn": expand_wv_btn,
            "regen_candidates_btn": regen_candidates_btn,
            "wv_feedback": wv_feedback, "suggest_wv_btn": suggest_wv_btn,
            "merge_wv_btn": merge_wv_btn, "wv_suggest_result": wv_suggest_result,
            "outline_btn": outline_btn, "outline_status": outline_status,
            "outline_box": outline_box,
            "confirm_outline_btn": confirm_outline_btn,
            "outline_feedback": outline_feedback,
            "suggest_outline_btn": suggest_outline_btn,
            "outline_suggest_result": outline_suggest_result,
            "chapter_no": chapter_no, "plot_points": plot_points,
            "run_btn": run_btn, "run_status": run_status,
            "do_review": do_review, "do_revise": do_revise,
            "chapter_outline_box": chapter_outline_box,
            "chapter_content_box": chapter_content_box,
            "review_box": review_box,
            "ch_outline_feedback": ch_outline_feedback,
            "suggest_ch_outline_btn": suggest_ch_outline_btn,
            "ch_outline_suggest_result": ch_outline_suggest_result,
            "agents_table": agents_table,
            "agent_chapter_no": agent_chapter_no, "agent_mode": agent_mode,
            "agent_plot_points": agent_plot_points,
            "agent_run_btn": agent_run_btn,
            "agent_status_box": agent_status_box,
            "agent_content_box": agent_content_box,
            "hitl_check_btn": hitl_check_btn, "hitl_info": hitl_info,
            "hitl_content": hitl_content,
            "modifications": modifications, "approve_btn": approve_btn,
            "reject_reason": reject_reason, "reject_btn": reject_btn,
        }


# ============ 记忆库 ============

def list_characters_for_project(project_id):
    if not project_id:
        return [["（请先选择项目）", "", "", ""]]
    engine = get_engine()
    if not engine.memory_plugin:
        return [["（记忆插件未启用）", "", "", ""]]
    chars = engine.memory_plugin.get_characters(int(project_id))
    if not chars:
        return [["（暂无人物）", "", "", ""]]
    return [[c["name"], c.get("role", ""), c.get("personality", "")[:50],
             c.get("catchphrase", "")]
            for c in chars]


def list_foreshadowings_for_project(project_id, status_filter):
    if not project_id:
        return [["（请先选择项目）", "", "", "", ""]]
    engine = get_engine()
    if not engine.memory_plugin:
        return [["（记忆插件未启用）", "", "", "", ""]]
    status = status_filter if status_filter != "全部" else None
    fs = engine.memory_plugin.list_foreshadowings(int(project_id), status)
    if not fs:
        return [["（暂无伏笔）", "", "", "", ""]]
    return [[f["id"], f["chapter_no_planted"],
             f.get("deadline_chapter") or "—",
             f["description"][:50], f["status"]]
            for f in fs]


def get_overdue_for_project(project_id):
    if not project_id:
        return [["（请先选择项目）", "", "", ""]]
    engine = get_engine()
    overdue = engine.list_overdue_foreshadowings(int(project_id))
    if not overdue:
        return [["✅ 无超期伏笔", "", "", ""]]
    return [[f["id"], f["chapter_no_planted"], f["deadline_chapter"],
             f["description"][:50]]
            for f in overdue]


def list_memories_for_project(project_id, layer_filter):
    if not project_id:
        return [["（请先选择项目）", "", "", ""]]
    engine = get_engine()
    if not engine.memory_plugin:
        return [["（记忆插件未启用）", "", "", ""]]
    layer = layer_filter if layer_filter != "全部" else None
    mems = engine.memory_plugin.list_all_memories(int(project_id), layer)
    if not mems:
        return [["（暂无记忆）", "", "", ""]]
    return [[m["id"], m["layer"], m["category"], m["content"][:80]]
            for m in mems]


def add_character(project_id, name, role, personality, ability,
                 relationship, catchphrase, background):
    if not project_id or not name or not name.strip():
        return "❌ 请先选择项目并填写人物名", None
    engine = get_engine()
    if not engine.memory_plugin:
        return "❌ 记忆插件未启用", None
    cid = engine.memory_plugin.save_character(
        project_id=int(project_id), name=name,
        role=role, personality=personality, ability=ability,
        relationship=relationship, catchphrase=catchphrase,
        background=background,
    )
    return f"✓ 人物已保存：{name} (id={cid})", list_characters_for_project(project_id)


def delete_project(project_id):
    """删除项目"""
    if not project_id:
        return "❌ 请先选择项目", None, None
    engine = get_engine()
    try:
        with engine.db._conn() as conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (int(project_id),))
        # 重置全局单例
        global _engine
        _engine = None
        new_choices = get_project_choices_safe()
        return (f"✓ 项目 id={project_id} 已删除",
                gr.update(choices=new_choices, value=None if not new_choices else new_choices[0]),
                list_projects_table())
    except Exception as e:
        return f"❌ 删除失败：{e}", None, None


def get_project_choices_safe():
    """安全获取项目选项（重置 engine 后调用）"""
    try:
        return get_project_choices()
    except Exception:
        return []


def build_memory_tab():
    with gr.Tab("🧠 记忆库", id=2):
        gr.Markdown("## 🧠 三层记忆库（自动按当前项目过滤）")

        with gr.Tab("👤 人物档案"):
            gr.Markdown("### 已保存人物")
            chars_table = gr.Dataframe(
                headers=["姓名", "角色", "性格", "口头禅"],
                datatype=["str", "str", "str", "str"],
                value=lambda: list_characters_for_project(1),
                interactive=False, wrap=True,
            )
            refresh_chars_btn = gr.Button("🔄 刷新", size="sm")
            gr.Markdown("### ➕ 新增人物")
            with gr.Row():
                c_name = gr.Textbox(label="姓名 *", scale=1)
                c_role = gr.Dropdown(
                    choices=["主角", "配角", "反派", "路人"],
                    value="配角", label="角色", scale=1,
                )
            c_personality = gr.Textbox(label="性格", lines=2)
            c_ability = gr.Textbox(label="能力", lines=2)
            c_relationship = gr.Textbox(label="关系", lines=2)
            c_catchphrase = gr.Textbox(label="口头禅", lines=1)
            c_background = gr.Textbox(label="背景", lines=3)
            add_char_btn = gr.Button("💾 保存人物", variant="primary")
            add_char_status = gr.Markdown("")

        with gr.Tab("🔮 伏笔库（含倒计时）"):
            with gr.Row():
                fs_status = gr.Dropdown(
                    choices=["全部", "open", "resolved", "abandoned"],
                    value="全部", label="状态筛选", scale=2,
                )
                refresh_fs_btn = gr.Button("🔄 刷新", scale=1)
            fs_table = gr.Dataframe(
                headers=["ID", "埋设章节", "Deadline", "描述", "状态"],
                datatype=["number", "number", "str", "str", "str"],
                value=lambda: list_foreshadowings_for_project(1, "全部"),
                interactive=False, wrap=True,
            )
            gr.Markdown("### ⚠️ 超期伏笔告警")
            overdue_table = gr.Dataframe(
                headers=["ID", "埋设章节", "Deadline", "描述"],
                datatype=["number", "number", "number", "str"],
                value=lambda: get_overdue_for_project(1),
                interactive=False, wrap=True,
            )

        with gr.Tab("💾 三层记忆"):
            with gr.Row():
                mem_layer = gr.Dropdown(
                    choices=["全部", "L1", "L2", "L3"],
                    value="全部", label="记忆层级", scale=2,
                )
                refresh_mem_btn = gr.Button("🔄 刷新", scale=1)
            mem_table = gr.Dataframe(
                headers=["ID", "层级", "类别", "内容片段"],
                datatype=["number", "str", "str", "str"],
                value=lambda: list_memories_for_project(1, "全部"),
                interactive=False, wrap=True,
            )

        return {
            "chars_table": chars_table, "refresh_chars_btn": refresh_chars_btn,
            "c_name": c_name, "c_role": c_role, "c_personality": c_personality,
            "c_ability": c_ability, "c_relationship": c_relationship,
            "c_catchphrase": c_catchphrase, "c_background": c_background,
            "add_char_btn": add_char_btn, "add_char_status": add_char_status,
            "fs_status": fs_status, "refresh_fs_btn": refresh_fs_btn,
            "fs_table": fs_table, "overdue_table": overdue_table,
            "mem_layer": mem_layer, "refresh_mem_btn": refresh_mem_btn,
            "mem_table": mem_table,
        }


# ============ 多 Agent 流水线 ============

def list_agents_info():
    engine = get_engine()
    if not engine.agent_plugin:
        return [["（多 Agent 插件未启用）", "", ""]]
    agents = engine.agent_plugin.list_agents()
    return [[a["role"], a["tier"], a["system_prompt"][:80]]
            for a in agents]


def run_agent_pipeline(project_id, chapter_no, plot_points, mode):
    if not project_id:
        return "❌ 请先选择项目", ""
    engine = get_engine()
    if not engine.agent_plugin:
        return "❌ 多 Agent 插件未启用", ""
    try:
        result = engine.agent_plugin.run_pipeline(
            project_id=int(project_id),
            input_data={
                "chapter_no": int(chapter_no),
                "genre": "仙侠",
                "target_words": 3000,
                "plot_points": (plot_points.split("|") if plot_points else []),
            },
            mode=mode,
        )
        summary = "### 流水线执行结果\n\n"
        for role, info in result.get("results", {}).items():
            summary += f"- **{role}**：{info['output'][:100]}...\n"
        summary += f"\n**最终正文长度**：{len(result.get('final_content', ''))} 字"
        return summary, result.get("final_content", "")
    except Exception as e:
        return f"❌ 失败：{e}", ""


def build_agents_tab():
    """v1.4: 已融入创作工作台，此函数保留为占位（避免破坏其他引用）"""
    return {}



# ============ 发布导出 ============

def list_chapters_for_project(project_id):
    if not project_id:
        return [["（请先选择项目）", "", ""]]
    engine = get_engine()
    chapters = engine.db.list_chapters(int(project_id))
    if not chapters:
        return [["（暂无章节）", "", ""]]
    return [[c["chapter_no"], c["title"], c["word_count"]]
            for c in chapters]


def export_markdown(project_id):
    if not project_id:
        return "❌ 请先选择项目", None
    engine = get_engine()
    chapters = engine.db.list_chapters(int(project_id))
    if not chapters:
        return "❌ 无可导出章节", None
    from ainovel_engine.plugins.opennovel import OpenNovelAdapter
    adapter = OpenNovelAdapter()
    output_path = f"data/exports/project_{project_id}_{int(time.time())}.md"
    adapter.export_markdown(int(project_id), chapters, output_path)
    return f"✓ 已导出 {len(chapters)} 章", output_path


def list_publish_platforms():
    from ainovel_engine.plugins.opennovel import SUPPORTED_PLATFORMS
    return SUPPORTED_PLATFORMS


def publish_to_platform(project_id, platform, chapter_no, username, password):
    if not project_id:
        return "❌ 请先选择项目"
    engine = get_engine()
    chapter = engine.db.get_chapter(int(project_id), int(chapter_no))
    if not chapter:
        return f"❌ 章节不存在：第 {chapter_no} 章"
    from ainovel_engine.plugins.opennovel import OpenNovelAdapter
    adapter = OpenNovelAdapter()
    result = adapter.publish_chapter(
        platform=platform, chapter_title=chapter["title"],
        chapter_content=chapter["content"],
        credentials={"username": username, "password": password},
    )
    if result.get("ok"):
        return f"✓ 已发布到 {platform}：第 {chapter_no} 章"
    if result.get("fallback_export"):
        return f"⚠️ {result['error']}\n建议使用 Markdown 导出后手动发布"
    return f"❌ 发布失败：{result.get('error', '未知错误')}"


def build_publish_tab():
    with gr.Tab("📤 发布导出", id=4):
        gr.Markdown("## 📤 发布与导出（自动用当前项目）")
        chapters_table = gr.Dataframe(
            headers=["章节号", "标题", "字数"],
            datatype=["number", "str", "number"],
            value=lambda: list_chapters_for_project(1),
            interactive=False, wrap=True,
        )
        refresh_btn = gr.Button("🔄 刷新章节列表", size="sm")

        gr.Markdown("---\n### 📥 导出 Markdown")
        with gr.Row():
            export_btn = gr.Button("📥 一键导出全部章节", variant="primary", scale=2)
            export_status = gr.Markdown("")
        export_file = gr.File(label="下载文件", visible=True)

        gr.Markdown("---\n### 📤 发布到网文平台")
        with gr.Row():
            platform = gr.Dropdown(
                choices=[p["id"] for p in list_publish_platforms()],
                value="fanqie", label="目标平台", scale=1,
            )
            chapter_no = gr.Number(label="章节号", value=1, precision=0, scale=1)
            username = gr.Textbox(label="平台账号", scale=2)
            password = gr.Textbox(label="密码", type="password", scale=2)
        publish_btn = gr.Button("📤 发布", variant="primary")
        publish_status = gr.Markdown("")

        return {
            "chapters_table": chapters_table, "refresh_btn": refresh_btn,
            "export_btn": export_btn, "export_status": export_status,
            "export_file": export_file, "platform": platform,
            "chapter_no": chapter_no, "username": username,
            "password": password, "publish_btn": publish_btn,
            "publish_status": publish_status,
        }


# ============ v1.1 高级功能 ============

def get_emotion_curve_data(project_id):
    if not project_id:
        return None, "请先选择项目"
    engine = get_engine()
    curves = engine.get_emotion_curves(int(project_id))
    if not curves:
        return None, "暂无情感曲线数据（需先创作章节）"
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.font_manager as fm
    try:
        fm.fontManager.addfont('/usr/share/fonts/truetype/chinese/NotoSansSC-Regular.ttf')
    except Exception:
        pass
    plt.rcParams['font.sans-serif'] = ['Noto Sans SC', 'DejaVu Sans']
    plt.rcParams['axes.unicode_minus'] = False

    fig, ax = plt.subplots(figsize=(10, 5), constrained_layout=True)
    chapters = [c["chapter_no"] for c in curves]
    emotions = ["紧张", "舒缓", "沉重", "欢快"]
    colors = {"紧张": "#ef4444", "舒缓": "#10b981",
              "沉重": "#6366f1", "欢快": "#f59e0b"}
    for emotion in emotions:
        scores = [c["scores"].get(emotion, 0) for c in curves]
        ax.plot(chapters, scores, marker='o', label=emotion,
                color=colors[emotion], linewidth=2)
    hook_scores = [c.get("hook_score", 0) for c in curves]
    ax.plot(chapters, hook_scores, marker='s', label='章末钩子',
            color='#8b5cf6', linewidth=2, linestyle='--')
    review_scores = [c.get("review_score", 0) for c in curves]
    ax.plot(chapters, review_scores, marker='^', label='综合评分',
            color='#06b6d4', linewidth=2, linestyle=':')

    ax.set_xlabel("章节号")
    ax.set_ylabel("评分 (0-10)")
    ax.set_title(f"项目 {project_id} 情感曲线与评审趋势")
    ax.legend(loc='upper left', bbox_to_anchor=(1.02, 1), borderaxespad=0)
    ax.grid(True, alpha=0.3)
    ax.set_ylim(0, 10)

    import io
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=100, bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    return buf, f"已加载 {len(curves)} 章的情感曲线数据"


def get_llm_usage_data(project_id, days):
    if not project_id:
        return "请先选择项目"
    engine = get_engine()
    summary = engine.get_llm_usage_summary(int(project_id), int(days))
    exceeded, used, budget = engine.check_budget_exceeded(int(project_id))
    lines = [f"## 💰 近 {days} 天 LLM 用量统计\n"]
    lines.append(f"**今日已用**：{used} 分 / {summary['today_calls']} 次调用")
    lines.append(f"**每日预算**：{budget} 分 "
                f"({'⚠️ 超限' if exceeded else '✅ 未超限'})\n")
    if summary["by_provider"]:
        lines.append("### 按 Provider 分组")
        lines.append("| Provider | Model | Tier | Module | Tokens | 费用(分) | 调用数 |")
        lines.append("|----------|-------|------|--------|--------|---------|--------|")
        for row in summary["by_provider"]:
            lines.append(
                f"| {row['provider']} | {row['model']} | {row['tier']} | "
                f"{row['module']} | {row['total_tokens']} | "
                f"{row['cost_cents']} | {row['call_count']} |"
            )
    else:
        lines.append("_（暂无用量记录）_")
    return "\n".join(lines)


def get_event_replay(project_id, limit):
    if not project_id:
        return "请先选择项目"
    engine = get_engine()
    events = engine.list_events(int(project_id), int(limit))
    if not events:
        return "（暂无事件）"
    lines = [f"## 🎬 创作事件流（最近 {len(events)} 条）\n"]
    lines.append("| 时间 | 事件类型 | 详情 |")
    lines.append("|------|---------|------|")
    for e in events:
        detail_str = ""
        if isinstance(e.get("detail"), dict):
            d = e["detail"]
            keys = ["chapter_no", "score", "step", "review_type",
                   "word_count", "volume"]
            parts = [f"{k}={d[k]}" for k in keys if k in d]
            detail_str = ", ".join(parts)
        lines.append(f"| {e['created_at']} | `{e['event_type']}` | {detail_str} |")
    return "\n".join(lines)


def get_plot_mermaid(project_id):
    if not project_id:
        return "请先选择项目", ""
    engine = get_engine()
    mermaid = engine.build_plot_mermaid(int(project_id))
    events = engine.list_plot_events(int(project_id))
    summary = f"共 {len(events)} 个剧情事件"
    return summary, mermaid


def add_plot_event_ui(project_id, chapter_no, event_type, title,
                    description, importance, caused_by_str):
    if not project_id or not title:
        return "请先选择项目并填写事件标题", ""
    engine = get_engine()
    caused_by = []
    if caused_by_str:
        try:
            caused_by = [int(x.strip()) for x in caused_by_str.split(",") if x.strip()]
        except ValueError:
            return "前置事件 ID 格式错误", ""
    eid = engine.add_plot_event(
        project_id=int(project_id), chapter_no=int(chapter_no),
        event_type=event_type, title=title, description=description,
        importance=importance, caused_by=caused_by,
    )
    summary, mermaid = get_plot_mermaid(project_id)
    return f"✓ 事件已添加（id={eid}）\n{summary}", mermaid


def list_fingerprints_ui(project_id):
    if not project_id:
        return [["（请先选择项目）", "", "", ""]]
    engine = get_engine()
    fps = engine.list_fingerprints(int(project_id))
    if not fps:
        return [["（暂无写作指纹，编辑正文后会自动学习）", "", "", ""]]
    return [[fp["id"], fp["chapter_no"],
             (fp.get("diff_summary") or "")[:80],
             "✓" if fp.get("learned") else "✗"]
            for fp in fps]


def build_advanced_tab():
    with gr.Tab("🚀 高级功能", id=5):
        gr.Markdown("## 🚀 v1.1/v1.2 高级功能\n所有功能自动按当前项目过滤")

        with gr.Accordion("📊 章节情感曲线", open=False):
            gr.Markdown("每章自动分析 4 维情感强度 + 章末钩子评分 + 综合评分")
            with gr.Row():
                emotion_plot_btn = gr.Button("📈 生成情感曲线图", variant="primary")
                emotion_status = gr.Markdown("")
            emotion_plot = gr.Image(label="情感曲线")

        with gr.Accordion("💰 LLM 用量与预算", open=False):
            with gr.Row():
                days = gr.Slider(1, 90, value=7, step=1, label="统计天数", scale=2)
                usage_btn = gr.Button("📊 查询用量", variant="primary", scale=1)
            usage_box = gr.Markdown("")

        with gr.Accordion("🎬 创作会话回放", open=False):
            with gr.Row():
                event_limit = gr.Slider(10, 500, value=50, step=10,
                                        label="显示条数", scale=2)
                replay_btn = gr.Button("🎬 加载事件流", variant="primary", scale=1)
            replay_box = gr.Markdown("")

        with gr.Accordion("🔗 剧情事件因果图", open=False):
            with gr.Row():
                pe_chapter = gr.Number(label="章节号", value=1, precision=0, scale=1)
                pe_type = gr.Dropdown(
                    choices=["character", "plot", "item", "world"],
                    value="plot", label="事件类型", scale=1,
                )
                pe_importance = gr.Dropdown(
                    choices=["minor", "major", "critical"],
                    value="major", label="重要性", scale=1,
                )
            pe_title = gr.Textbox(label="事件标题", lines=1)
            pe_desc = gr.Textbox(label="事件描述", lines=2)
            pe_caused_by = gr.Textbox(
                label="前置事件 ID（逗号分隔，可选）",
                placeholder="如：1, 3, 5", lines=1,
            )
            add_event_btn = gr.Button("➕ 添加事件", variant="primary")
            event_status = gr.Markdown("")
            mermaid_box = gr.Code(label="Mermaid 因果图", language="markdown",
                                  lines=15, interactive=False)

        with gr.Accordion("✍️ 写作指纹增量学习", open=False):
            fp_table = gr.Dataframe(
                headers=["ID", "章节", "diff 摘要", "已学入"],
                datatype=["number", "number", "str", "str"],
                value=lambda: list_fingerprints_ui(1),
                interactive=False, wrap=True,
            )
            refresh_fp_btn = gr.Button("🔄 刷新指纹历史", size="sm")

        return {
            "emotion_plot_btn": emotion_plot_btn, "emotion_status": emotion_status,
            "emotion_plot": emotion_plot,
            "days": days, "usage_btn": usage_btn, "usage_box": usage_box,
            "event_limit": event_limit, "replay_btn": replay_btn,
            "replay_box": replay_box,
            "pe_chapter": pe_chapter, "pe_type": pe_type,
            "pe_importance": pe_importance, "pe_title": pe_title,
            "pe_desc": pe_desc, "pe_caused_by": pe_caused_by,
            "add_event_btn": add_event_btn, "event_status": event_status,
            "mermaid_box": mermaid_box,
            "fp_table": fp_table, "refresh_fp_btn": refresh_fp_btn,
        }


# ============ v1.3: 系统配置可编辑 ============

def load_providers_for_edit():
    """加载当前 providers 配置到可编辑表格"""
    cfg = get_config()
    rows = []
    for name, p in cfg.providers.items():
        rows.append([
            name, p.provider, p.api_key[:8] + "..." if p.api_key else "",
            p.base_url, p.model, p.tier, p.max_tokens, p.temperature, p.enabled,
        ])
    return rows


def load_router_config():
    """加载模型路由配置"""
    cfg = get_config()
    mr = cfg.model_router
    return (
        mr.lightweight_provider,
        mr.heavy_provider,
        mr.allow_disable_modules,
        mr.enabled_modules.get("style", True),
        mr.enabled_modules.get("memory", True),
        mr.enabled_modules.get("review", True),
        mr.enabled_modules.get("agent_pipeline", True),
    )


def save_providers_config(table_data, lw_provider, hv_provider,
                          allow_disable, mod_style, mod_memory,
                          mod_review, mod_pipeline, default_genre,
                          default_romance, daily_budget):
    """保存配置到 config.yaml"""
    try:
        cfg = get_config()

        # 1. 更新 providers（从表格）
        # 表格列：0=名称, 1=Provider, 2=API Key, 3=Base URL, 4=Model,
        #         5=Tier, 6=Max Tokens, 7=Temperature, 8=启用
        old_providers = cfg.providers
        new_providers = {}
        if table_data:
            for row in table_data:
                if not row or not row[0]:
                    continue
                name = str(row[0]).strip()
                old_p = old_providers.get(name)
                # API Key 处理：保留 "xxx..." 形式不变
                api_key = str(row[2]) if len(row) > 2 and row[2] else ""
                if api_key.endswith("...") and old_p:
                    api_key = old_p.api_key
                new_providers[name] = LLMProviderConfig(
                    provider=str(row[1]) if len(row) > 1 and row[1] else name,
                    api_key=api_key,
                    base_url=str(row[3]) if len(row) > 3 and row[3] else "https://api.openai.com/v1",
                    model=str(row[4]) if len(row) > 4 and row[4] else "gpt-4o-mini",
                    tier=str(row[5]) if len(row) > 5 and row[5] else "heavy",
                    max_tokens=int(row[6]) if len(row) > 6 and row[6] else 4096,
                    temperature=float(row[7]) if len(row) > 7 and row[7] is not None else 0.7,
                    enabled=bool(row[8]) if len(row) > 8 and row[8] is not None else True,
                )
        cfg.providers = new_providers

        # 2. 更新模型路由
        cfg.model_router.lightweight_provider = lw_provider or "ollama"
        cfg.model_router.heavy_provider = hv_provider or "openai"
        cfg.model_router.allow_disable_modules = bool(allow_disable)
        cfg.model_router.enabled_modules = {
            "style": bool(mod_style),
            "memory": bool(mod_memory),
            "review": bool(mod_review),
            "agent_pipeline": bool(mod_pipeline),
        }

        # 3. 更新默认项目
        cfg.default_project.genre = default_genre or "仙侠"
        cfg.default_project.romance_type = default_romance or "无情感线"

        # 4. 保存到 YAML
        cfg_path = os.environ.get("AINOVEL_CONFIG", "configs/config.yaml")
        cfg.save(cfg_path)

        # 5. 重置全局单例（下次访问会重新加载）
        reset_config()
        global _engine
        _engine = None  # 引擎也要重建，重新初始化 providers

        return (f"✓ 配置已保存到 `{cfg_path}`\n\n"
                f"**已更新**：\n"
                f"- Providers: {len(new_providers)} 个 "
                f"({', '.join(new_providers.keys())})\n"
                f"- 轻量 Provider: {cfg.model_router.lightweight_provider}\n"
                f"- 核心 Provider: {cfg.model_router.heavy_provider}\n"
                f"- 默认题材: {cfg.default_project.genre}\n"
                f"- 默认情感线: {cfg.default_project.romance_type}\n\n"
                f"⚠️ 修改后需重启服务才能完全生效（特别是新增/删除 Provider）"), None
    except Exception as e:
        import traceback
        return f"❌ 保存失败：{e}\n{traceback.format_exc()}", None


def show_current_config():
    cfg = get_config()
    return json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2)


def build_config_tab():
    with gr.Tab("⚙️ 系统配置", id=6):
        gr.Markdown(
            "## ⚙️ 系统配置（v1.3: 可在界面中录入并保存）\n"
            "修改后点击「💾 保存配置」按钮，配置会写入 `configs/config.yaml`，重启后生效。"
        )

        gr.Markdown("---\n### 🤖 LLM Providers 配置")
        gr.Markdown(
            "💡 提示：\n"
            "- **API Key 字段**：保留原有的 `xxx...` 显示则不变更；输入新值则覆盖\n"
            "- **Tier**：heavy（核心任务）/ lightweight（轻量任务）\n"
            "- **启用**：勾选表示启用该 Provider\n"
            "- 系统会按任务复杂度自动选最合适的 Provider（v1.2 智能路由）"
        )
        providers_table = gr.Dataframe(
            headers=["名称", "Provider", "API Key（保留 xxx... 不变）",
                    "Base URL", "Model", "Tier", "Max Tokens",
                    "Temperature", "启用"],
            datatype=["str", "str", "str", "str", "str", "str",
                     "number", "number", "bool"],
            value=load_providers_for_edit,
            interactive=True,
            row_count=(1, "dynamic"),
            col_count=(9, "fixed"),
            wrap=True,
        )

        gr.Markdown("---\n### 🎯 模型路由策略")
        with gr.Row():
            cfg = get_config()
            lw_provider = gr.Dropdown(
                choices=list(cfg.providers.keys()) or ["ollama"],
                value=cfg.model_router.lightweight_provider,
                label="轻量任务 Provider", scale=1,
            )
            hv_provider = gr.Dropdown(
                choices=list(cfg.providers.keys()) or ["openai"],
                value=cfg.model_router.heavy_provider,
                label="核心任务 Provider", scale=1,
            )
            allow_disable = gr.Checkbox(
                value=cfg.model_router.allow_disable_modules,
                label="允许临时禁用模块", scale=1,
            )

        gr.Markdown("#### 模块开关（可临时关闭以降低成本）")
        with gr.Row():
            mod_style = gr.Checkbox(value=cfg.model_router.enabled_modules.get("style", True),
                                    label="文风 RAG")
            mod_memory = gr.Checkbox(value=cfg.model_router.enabled_modules.get("memory", True),
                                     label="三层记忆")
            mod_review = gr.Checkbox(value=cfg.model_router.enabled_modules.get("review", True),
                                     label="七维评审")
            mod_pipeline = gr.Checkbox(value=cfg.model_router.enabled_modules.get("agent_pipeline", True),
                                       label="多 Agent 流水线")

        gr.Markdown("---\n### 📝 默认项目参数")
        with gr.Row():
            default_genre = gr.Dropdown(
                choices=SUPPORTED_GENRES, value=cfg.default_project.genre,
                label="默认题材", scale=1,
            )
            default_romance = gr.Dropdown(
                choices=SUPPORTED_ROMANCE_TYPES,
                value=cfg.default_project.romance_type,
                label="默认情感线", scale=1,
            )

        gr.Markdown("---\n### 💾 保存配置")
        save_btn = gr.Button("💾 保存配置到 config.yaml", variant="primary", size="lg")
        save_status = gr.Markdown("")

        gr.Markdown("---\n### 📋 完整配置预览（只读）")
        config_box = gr.Code(
            value=show_current_config, language="json", lines=20,
        )
        refresh_config_btn = gr.Button("🔄 刷新预览", size="sm")

        return {
            "providers_table": providers_table,
            "lw_provider": lw_provider, "hv_provider": hv_provider,
            "allow_disable": allow_disable,
            "mod_style": mod_style, "mod_memory": mod_memory,
            "mod_review": mod_review, "mod_pipeline": mod_pipeline,
            "default_genre": default_genre, "default_romance": default_romance,
            "save_btn": save_btn, "save_status": save_status,
            "config_box": config_box, "refresh_config_btn": refresh_config_btn,
        }


# ============ 主入口：组件互联 ============

CUSTOM_CSS = """
/* 全局样式优化 */
.gradio-container { max-width: 1400px !important; }
h1, h2, h3 { color: #1e3a5f !important; }

/* 按钮统一风格 */
button.primary { border-radius: 8px !important; font-weight: 600 !important; }
button.secondary { border-radius: 8px !important; }
button.stop { border-radius: 8px !important; }

/* Tab 标签样式 */
.tab-nav button { font-size: 14px !important; padding: 8px 16px !important; }

/* 卡片式 markdown */
.markdown { background: #f8fafc; padding: 12px; border-radius: 8px;
            border-left: 3px solid #1e40af; }

/* 数据表格 */
.gr-dataframe table { font-size: 13px !important; }
.gr-dataframe th { background: #1e3a5f !important; color: white !important; }

/* 输入框 */
input[type="text"], input[type="number"], textarea {
    border-radius: 6px !important;
}

/* 状态提示 */
.markdown:has(> p:startsWith("✓")) { border-left-color: #10b981 !important; }
.markdown:has(> p:startsWith("❌")) { border-left-color: #ef4444 !important; }
"""


def build_ui():
    """构建完整 UI 并互联所有组件"""
    with gr.Blocks(
        title="定制化 AI 小说创作 Agent v1.3",
        css=CUSTOM_CSS,
        theme=gr.themes.Soft(
            primary_hue="blue",
            secondary_hue="cyan",
            neutral_hue="slate",
            font=[gr.themes.GoogleFont("Inter"), "Arial", "sans-serif"],
        ).set(
            button_primary_background_fill="#1e40af",
            button_primary_background_fill_hover="#1e3a8a",
            button_primary_text_color="white",
            block_label_text_color="#1e3a5f",
            block_title_text_color="#1e3a5f",
        ),
    ) as demo:
        gr.Markdown(
            "# 📚 定制化 AI 小说创作 Agent v1.3\n"
            "**项目隔离** · **精简输入** · **AI 自主推进** · **15+ 题材** · **7 种情感线** · **界面配置可保存**\n\n"
            "💡 **使用方式**：在「项目管理」Tab 选择项目 → 其他 Tab 自动按项目过滤"
        )

        # 全局 state：当前选中的项目 ID
        project_id_state = gr.State(value=1)

        # 构建 Tab（v1.4: agents 融入 workbench，不单独建 Tab）
        proj = build_project_tab()
        workbench = build_workbench_tab()
        memory = build_memory_tab()
        publish = build_publish_tab()
        adv = build_advanced_tab()
        cfg_ui = build_config_tab()

        # ====== 全局互联：项目选择 → 全局刷新 ======
        def _on_project_change(label):
            pid = parse_project_id(label)
            if not pid:
                return (("（请选择项目）",) + ([],) * 7 + ("", "") + (0,))
            info, c, ch, chars, fs, overdue = on_project_selected(pid)
            return (
                info,
                c,                                # corpus_table (in workbench)
                list_chapters_for_project(pid),    # publish chapters_table
                chars,                             # memory chars_table
                fs,                                # memory fs_table
                overdue,                           # memory overdue_table
                list_memories_for_project(pid, "全部"),
                list_fingerprints_ui(pid),
                get_event_replay(pid, 50),         # adv replay_box
                "",                                # adv usage_box
                pid,                               # project_id_state
            )

        proj["current_project"].change(
            _on_project_change,
            inputs=[proj["current_project"]],
            outputs=[
                proj["current_project_info"],
                workbench["corpus"]["corpus_table"],
                publish["chapters_table"],
                memory["chars_table"],
                memory["fs_table"],
                memory["overdue_table"],
                memory["mem_table"],
                adv["fp_table"],
                adv["replay_box"],
                adv["usage_box"],
                project_id_state,
            ],
        )

        # ====== 创建项目（v1.3 修复 Bug + v1.4 多题材）======
        def _on_create(name, genres, romance_type, target_words,
                      chapter_words, pace, style_intensity,
                      review_strictness, mode, writing_rules):
            if not genres:
                genres = ["仙侠"]
            elif isinstance(genres, str):
                genres = [genres]
            genre_str = ", ".join(genres)
            first_genre = genres[0]
            msg, new_pid, table = create_new_project(
                name, genres, romance_type, target_words, chapter_words,
                pace, style_intensity, review_strictness, mode,
                writing_rules=writing_rules,
            )
            if new_pid is None:
                return (msg, gr.update(), table, gr.update(), 0,
                        [], [], [], [], [], [], [], "", "")
            # 创建成功：更新下拉框选中新项目 + 刷新所有表格
            new_label = f"#{new_pid} - {name.strip()} ({first_genre})"
            new_choices = get_project_choices()
            info = (f"### 📌 当前项目：**{name.strip()}**\n\n"
                    f"| 字段 | 值 |\n|------|----|\n"
                    f"| 题材 | {genre_str} |\n"
                    f"| 情感线 | {romance_type} |\n"
                    f"| 状态 | draft |\n"
                    f"| 目标字数 | {int(target_words):,} |\n"
                    f"| 单章字数 | {int(chapter_words)} |\n"
                    f"| 项目 ID | {new_pid} |\n\n"
                    f"**写作限制：** 无（可在项目设置中配置）")
            _, c, ch, chars, fs, overdue = on_project_selected(new_pid)
            return (
                msg,
                gr.update(choices=new_choices, value=new_label),
                table,
                info,
                int(new_pid),
                c,
                ch,
                chars,
                fs,
                overdue,
                list_memories_for_project(new_pid, "全部"),
                list_fingerprints_ui(new_pid),
                get_event_replay(new_pid, 50),
                "",
            )

        proj["create_btn"].click(
            _on_create,
            inputs=[proj["name"], proj["genres"], proj["romance_type"],
                   proj["target_words"], proj["chapter_words"],
                   proj["pace"], proj["style_intensity"],
                   proj["review_strictness"], proj["mode"],
                   proj["writing_rules"]],
            outputs=[
                proj["status_box"],
                proj["current_project"],
                proj["projects_table"],
                proj["current_project_info"],
                project_id_state,
                workbench["corpus"]["corpus_table"],
                publish["chapters_table"],
                memory["chars_table"],
                memory["fs_table"],
                memory["overdue_table"],
                memory["mem_table"],
                adv["fp_table"],
                adv["replay_box"],
                adv["usage_box"],
            ],
        )

        # ====== 删除项目 ======
        def _on_delete_project(pid):
            msg, dropdown_update, table = delete_project(pid)
            return msg, dropdown_update, table, "（项目已删除）", 0
        proj["delete_project_btn"].click(
            _on_delete_project,
            inputs=[project_id_state],
            outputs=[
                proj["status_box"],
                proj["current_project"],
                proj["projects_table"],
                proj["current_project_info"],
                project_id_state,
            ],
        )

        # ====== 范文管理（v1.5: 批量上传 + v1.6: 重新识别）======
        workbench["corpus"]["upload_btn"].click(
            upload_references_batch,
            inputs=[workbench["corpus"]["file"], project_id_state],
            outputs=[workbench["corpus"]["upload_status"],
                    workbench["corpus"]["corpus_table"]],
        )
        workbench["corpus"]["refresh_btn"].click(
            list_corpus_for_project,
            inputs=[project_id_state],
            outputs=[workbench["corpus"]["corpus_table"]],
        )
        workbench["corpus"]["del_btn"].click(
            delete_reference,
            inputs=[workbench["corpus"]["del_ref_id"], project_id_state],
            outputs=[workbench["corpus"]["upload_status"],
                    workbench["corpus"]["corpus_table"]],
        )
        workbench["corpus"]["view_btn"].click(
            view_reference_features,
            inputs=[workbench["corpus"]["view_ref_id"]],
            outputs=[workbench["corpus"]["features_box"]],
        )
        # v1.6: 批量重新识别
        workbench["corpus"]["reidentify_btn"].click(
            reidentify_all_corpus,
            inputs=[project_id_state],
            outputs=[workbench["corpus"]["reidentify_status"],
                    workbench["corpus"]["corpus_table"]],
        )

        # ====== 创作工作台 ======
        workbench["wv_btn"].click(
            generate_worldview,
            inputs=[project_id_state],
            outputs=[workbench["wv_status"], workbench["worldview_box"]],
        )
        # v1.7: 确认世界观
        workbench["confirm_wv_btn"].click(
            confirm_worldview,
            inputs=[project_id_state, workbench["worldview_box"]],
            outputs=[workbench["wv_status"]],
        )
        workbench["outline_btn"].click(
            generate_outline,
            inputs=[project_id_state],
            outputs=[workbench["outline_status"], workbench["outline_box"]],
        )
        # v1.7: 确认大纲
        workbench["confirm_outline_btn"].click(
            confirm_outline,
            inputs=[project_id_state, workbench["outline_box"]],
            outputs=[workbench["outline_status"]],
        )
        workbench["run_btn"].click(
            run_chapter_creation,
            inputs=[project_id_state, workbench["chapter_no"],
                   workbench["plot_points"],
                   workbench["do_review"], workbench["do_revise"]],
            outputs=[workbench["run_status"], workbench["chapter_outline_box"],
                    workbench["chapter_content_box"], workbench["review_box"]],
        )

        # v1.7: 世界观交互式生成（候选展示在 Markdown 中）
        workbench["gen_candidates_btn"].click(
            gen_worldview_candidates,
            inputs=[project_id_state, workbench["wv_candidate_count"]],
            outputs=[workbench["wv_candidates_status"],
                    workbench["wv_candidates_display"],
                    workbench["wv_candidates"]],
        )
        workbench["regen_candidates_btn"].click(
            gen_worldview_candidates,
            inputs=[project_id_state, workbench["wv_candidate_count"]],
            outputs=[workbench["wv_candidates_status"],
                    workbench["wv_candidates_display"],
                    workbench["wv_candidates"]],
        )
        workbench["expand_wv_btn"].click(
            expand_selected_worldview,
            inputs=[project_id_state, workbench["wv_candidates"]],
            outputs=[workbench["wv_status"], workbench["worldview_box"]],
        )
        workbench["suggest_wv_btn"].click(
            suggest_wv_modifications,
            inputs=[project_id_state, workbench["worldview_box"],
                   workbench["wv_feedback"]],
            outputs=[workbench["wv_status"], workbench["worldview_box"],
                    workbench["wv_suggest_result"]],
        )
        workbench["merge_wv_btn"].click(
            merge_selected_worldviews,
            inputs=[project_id_state, workbench["worldview_box"]],
            outputs=[workbench["wv_status"], workbench["worldview_box"]],
        )

        # v1.6: 大纲/细纲建议修改
        workbench["suggest_outline_btn"].click(
            suggest_outline_mod,
            inputs=[project_id_state, workbench["outline_box"],
                   workbench["outline_feedback"]],
            outputs=[workbench["outline_status"], workbench["outline_box"],
                    workbench["outline_suggest_result"]],
        )
        workbench["suggest_ch_outline_btn"].click(
            suggest_chapter_outline_mod,
            inputs=[project_id_state, workbench["chapter_no"],
                   workbench["chapter_outline_box"],
                   workbench["ch_outline_feedback"]],
            outputs=[workbench["run_status"], workbench["chapter_outline_box"],
                    workbench["ch_outline_suggest_result"]],
        )

        workbench["hitl_check_btn"].click(
            get_pending_hitl_info,
            inputs=[project_id_state],
            outputs=[workbench["hitl_info"], workbench["hitl_content"]],
        )
        workbench["approve_btn"].click(
            approve_pending_hitl,
            inputs=[project_id_state, workbench["modifications"]],
            outputs=[workbench["hitl_info"]],
        )
        workbench["reject_btn"].click(
            reject_pending_hitl,
            inputs=[project_id_state, workbench["reject_reason"]],
            outputs=[workbench["hitl_info"]],
        )

        # ====== 记忆库 ======
        memory["add_char_btn"].click(
            add_character,
            inputs=[project_id_state, memory["c_name"], memory["c_role"],
                   memory["c_personality"], memory["c_ability"],
                   memory["c_relationship"], memory["c_catchphrase"],
                   memory["c_background"]],
            outputs=[memory["add_char_status"], memory["chars_table"]],
        )
        memory["refresh_chars_btn"].click(
            list_characters_for_project,
            inputs=[project_id_state],
            outputs=[memory["chars_table"]],
        )
        memory["refresh_fs_btn"].click(
            list_foreshadowings_for_project,
            inputs=[project_id_state, memory["fs_status"]],
            outputs=[memory["fs_table"]],
        )
        memory["refresh_mem_btn"].click(
            list_memories_for_project,
            inputs=[project_id_state, memory["mem_layer"]],
            outputs=[memory["mem_table"]],
        )

        # ====== 多 Agent 流水线（v1.4: 融入工作台）======
        workbench["agent_run_btn"].click(
            run_agent_pipeline,
            inputs=[project_id_state, workbench["agent_chapter_no"],
                   workbench["agent_plot_points"], workbench["agent_mode"]],
            outputs=[workbench["agent_status_box"], workbench["agent_content_box"]],
        )

        # ====== 发布导出 ======
        publish["refresh_btn"].click(
            list_chapters_for_project,
            inputs=[project_id_state],
            outputs=[publish["chapters_table"]],
        )
        publish["export_btn"].click(
            export_markdown,
            inputs=[project_id_state],
            outputs=[publish["export_status"], publish["export_file"]],
        )
        publish["publish_btn"].click(
            publish_to_platform,
            inputs=[project_id_state, publish["platform"], publish["chapter_no"],
                   publish["username"], publish["password"]],
            outputs=[publish["publish_status"]],
        )

        # ====== v1.1 高级功能 ======
        adv["emotion_plot_btn"].click(
            get_emotion_curve_data,
            inputs=[project_id_state],
            outputs=[adv["emotion_plot"], adv["emotion_status"]],
        )
        adv["usage_btn"].click(
            get_llm_usage_data,
            inputs=[project_id_state, adv["days"]],
            outputs=[adv["usage_box"]],
        )
        adv["replay_btn"].click(
            get_event_replay,
            inputs=[project_id_state, adv["event_limit"]],
            outputs=[adv["replay_box"]],
        )
        adv["add_event_btn"].click(
            add_plot_event_ui,
            inputs=[project_id_state, adv["pe_chapter"], adv["pe_type"],
                   adv["pe_title"], adv["pe_desc"], adv["pe_importance"],
                   adv["pe_caused_by"]],
            outputs=[adv["event_status"], adv["mermaid_box"]],
        )
        adv["refresh_fp_btn"].click(
            list_fingerprints_ui,
            inputs=[project_id_state],
            outputs=[adv["fp_table"]],
        )

        # ====== 系统配置 ======
        def _save_config(table_data, lw, hv, ad, ms, mm, mr, mp, dg, dr):
            return save_providers_config(
                table_data, lw, hv, ad, ms, mm, mr, mp, dg, dr,
            )
        cfg_ui["save_btn"].click(
            _save_config,
            inputs=[
                cfg_ui["providers_table"],
                cfg_ui["lw_provider"], cfg_ui["hv_provider"],
                cfg_ui["allow_disable"],
                cfg_ui["mod_style"], cfg_ui["mod_memory"],
                cfg_ui["mod_review"], cfg_ui["mod_pipeline"],
                cfg_ui["default_genre"], cfg_ui["default_romance"],
            ],
            outputs=[cfg_ui["save_status"], cfg_ui["config_box"]],
        )
        cfg_ui["refresh_config_btn"].click(
            show_current_config,
            outputs=[cfg_ui["config_box"]],
        )

        # ====== 项目管理刷新 ======
        proj["refresh_projects_btn"].click(
            list_projects_table,
            outputs=[proj["projects_table"]],
        )

    return demo


def launch(host: str = "0.0.0.0", port: int = 7860, share: bool = False):
    demo = build_ui()
    demo.queue()
    demo.launch(server_name=host, server_port=port, share=share,
               show_error=True)


if __name__ == "__main__":
    launch()
