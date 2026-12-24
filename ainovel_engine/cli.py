"""
ainovel-agent 命令行入口
支持：
- ainovel-agent serve  : 启动 Gradio Web 服务
- ainovel-agent create : 创建新项目
- ainovel-agent list    : 列出所有项目
- ainovel-agent run     : 跑单章创作
- ainovel-agent resume  : 断点续创
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import get_config
from .core import Engine
from .utils import setup_logging


def cmd_serve(args):
    """启动 Gradio Web 服务"""
    from webui.app import launch
    launch(host=args.host, port=args.port, share=args.share)


def cmd_create(args):
    """创建新项目"""
    setup_logging()
    engine = Engine()
    engine.startup()
    ctx = engine.create_project(
        name=args.name,
        genre=args.genre,
        target_words=args.target_words,
        chapter_words=args.chapter_words,
        plot_pace=args.pace,
        style_intensity=args.style_intensity,
        review_strictness=args.review_strictness,
        workflow_mode=args.mode,
    )
    print(f"✓ 项目已创建：name={args.name}, id={ctx.project_id}")
    return ctx.project_id


def cmd_list(args):
    """列出所有项目"""
    setup_logging()
    engine = Engine()
    projects = engine.list_projects()
    if not projects:
        print("（暂无项目）")
        return
    print(f"共 {len(projects)} 个项目：")
    for p in projects:
        print(f"  [{p['id']}] {p['name']} | {p['genre']} | "
              f"状态={p['status']} | 创建于 {p['created_at']}")


def cmd_run(args):
    """单章创作"""
    setup_logging()
    engine = Engine()
    engine.startup()
    ctx = engine.load_project(args.project_id)
    if not ctx:
        print(f"项目不存在：{args.project_id}")
        sys.exit(1)
    # 读取情节节点
    plot_points = args.plot_points.split("|") if args.plot_points else [
        "本章关键情节 1", "本章关键情节 2", "本章关键情节 3",
    ]
    result = engine.run_chapter(ctx, args.chapter_no, plot_points,
                                do_review=not args.no_review,
                                do_revise=not args.no_revise)
    print(f"\n=== 第 {result['chapter_no']} 章创作完成 ===")
    print(f"字数：{result['word_count']}")
    if result["review"]:
        print(f"评审综合分：{result['review']['overall_score']:.1f}/10")
        print(f"通过：{result['review']['passed']}")
    print("\n--- 正文片段 ---")
    print(result["chapter_content"][:2000] + "...")


def cmd_resume(args):
    """断点续创"""
    setup_logging()
    engine = Engine()
    engine.startup()
    result = engine.resume_project(args.project_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(
        prog="ainovel-agent",
        description="定制化 AI 小说创作 Agent - 模块化乐高式整合",
    )
    parser.add_argument("--config", default=None, help="配置文件路径")
    sub = parser.add_subparsers(dest="command", required=True)

    # serve
    p_serve = sub.add_parser("serve", help="启动 Gradio Web 服务")
    p_serve.add_argument("--host", default="0.0.0.0")
    p_serve.add_argument("--port", type=int, default=7860)
    p_serve.add_argument("--share", action="store_true", help="启用 Gradio 公网分享")
    p_serve.set_defaults(func=cmd_serve)

    # create
    p_create = sub.add_parser("create", help="创建新项目")
    p_create.add_argument("--name", required=True)
    p_create.add_argument("--genre", default="仙侠")
    p_create.add_argument("--target-words", type=int, default=1_000_000)
    p_create.add_argument("--chapter-words", type=int, default=3000)
    p_create.add_argument("--pace", default="medium", choices=["slow", "medium", "fast"])
    p_create.add_argument("--style-intensity", type=float, default=0.7)
    p_create.add_argument("--review-strictness", type=float, default=0.6)
    p_create.add_argument("--mode", default="semi",
                         choices=["auto", "semi", "manual"])
    p_create.set_defaults(func=cmd_create)

    # list
    p_list = sub.add_parser("list", help="列出所有项目")
    p_list.set_defaults(func=cmd_list)

    # run
    p_run = sub.add_parser("run", help="单章创作")
    p_run.add_argument("--project-id", type=int, required=True)
    p_run.add_argument("--chapter-no", type=int, required=True)
    p_run.add_argument("--plot-points", default="",
                      help="情节节点，用 | 分隔")
    p_run.add_argument("--no-review", action="store_true", help="跳过评审")
    p_run.add_argument("--no-revise", action="store_true", help="跳过修正")
    p_run.set_defaults(func=cmd_run)

    # resume
    p_resume = sub.add_parser("resume", help="断点续创")
    p_resume.add_argument("--project-id", type=int, required=True)
    p_resume.set_defaults(func=cmd_resume)

    args = parser.parse_args()
    if args.config:
        import os
        os.environ["AINOVEL_CONFIG"] = args.config

    args.func(args)


if __name__ == "__main__":
    main()
