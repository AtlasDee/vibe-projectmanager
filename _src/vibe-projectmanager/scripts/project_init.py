"""新项目开工：按项目规范生成总览、约定文件、更新日志、忽略规则和目录骨架。

用法：
    python project_init.py <目录> --name <项目名> --kind <doc|skill|service> [选项]

选项：
    --conventions <文件名>   约定文件名，默认 CLAUDE.md（用别的工具可改成 AGENTS.md 等）
    --overview <文件名>      总览文件名，默认 项目总览.md
    --date <YYYY-MM-DD>     写进文件的建立日期，默认今天
    --apply                 真的写入；不加只列出会生成什么

默认只读：不加 --apply 不写任何文件。只新建，不覆盖已有文件；所有写入都限制在 <目录> 之内。
只用标准库。规程见 references/project-standard.md 第 7 节。
退出码：0 = 成功；1 = 规范文件读不出来或写入失败；2 = 参数不对。
"""
import argparse
import datetime
import os
import re
import sys

sys.dont_write_bytecode = True  # 不在技能目录里留缓存文件
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project_common as pc  # noqa: E402

BAD_CHARS = set('<>:"/\\|?*{}`')
SAFE_DIR = re.compile(r"^[\w.-]+$")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(f"参数不对：{message}\n")
        sys.stderr.write("用法：python project_init.py <目录> --name <项目名> --kind <doc|skill|service> [--conventions 文件名] [--overview 文件名] [--date YYYY-MM-DD] [--apply]\n")
        sys.exit(2)


def check_name(value, what, need_md=False):
    """项目名、文件名只允许安全字符：不含路径分隔符、控制字符、模板占位符。"""
    v = value.strip()
    if not v or len(v) > 60:
        raise ValueError(f"{what}为空或超过 60 个字符")
    if v in (".", "..") or v.startswith(".") and need_md:
        raise ValueError(f"{what}不合法：{value}")
    if any(c in BAD_CHARS or ord(c) < 32 for c in v):
        raise ValueError(f"{what}含有不允许的字符（路径分隔符、引号、花括号等）：{value}")
    if need_md and not v.lower().endswith(".md"):
        raise ValueError(f"{what}要以 .md 结尾：{value}")
    return v


def inside(root, path):
    """path 解析后必须落在 root 之内（防路径穿越和指向外面的链接）。"""
    root_real = os.path.realpath(root)
    real = os.path.realpath(path)
    try:
        return os.path.commonpath([root_real, real]) == root_real
    except ValueError:  # 不同盘符
        return False


def gitignore_for(kind):
    lines = [
        "# 系统与编辑器",
        ".DS_Store",
        "Thumbs.db",
        "__pycache__/",
        "",
        "# 本机会话配置",
        ".claude/settings.local.json",
    ]
    if kind == "doc":
        lines += ["", "# 压缩前的原图", "assets/_原图/"]
    elif kind == "service":
        lines += [
            "", "# 秘密与实际环境配置（只提交示例配置）",
            ".env", ".env.*", "!.env.example", "*.pem", "*.key", "secrets/",
            "", "# 原始日志与备份", "*.log", "backups/",
        ]
    elif kind == "skill":
        lines += ["", "# 参考资料与上游原件", "ref/",
                  "", "# 公开仓库：逐个目录定入不入库（内部日志、含敏感串清单的工具通常不公开）"]
    return "\n".join(lines) + "\n"


def build_files(args, kind, version):
    rules_common = pc.render_rules(pc.common_rules())
    rules_kind = pc.render_rules(kind["rules"])
    fills = {
        "{{通用约定}}": rules_common,
        "{{类型约定}}": rules_kind,
        "{{风险分级表}}": pc.risk_table(),
        "{{对外动作}}": kind["actions"],
        "{{证据层级}}": kind["evidence"],
        "{{目录表}}": kind["dirs_table"],
        "{{总览章节}}": kind["chapters"],
        "{{类型名}}": kind["name"],
        "{{类型代号}}": args.kind,
        "{{规范版本}}": version,
        "{{日期}}": args.date,
        # 用户给的值最后填，且已校验不含占位符用的花括号
        "{{总览文件}}": args.overview,
        "{{约定文件}}": args.conventions,
        "{{项目名}}": args.name,
    }

    def render(template_name):
        text = pc.read_text(os.path.join(pc.TEMPLATES, template_name))
        for key, value in fills.items():
            text = text.replace(key, value)
        # 类型文件里的总览章节默认写的是 项目总览.md，改了文件名的跟着换
        if args.overview != "项目总览.md":
            text = text.replace("`项目总览.md`", f"`{args.overview}`")
        left = re.findall(r"\{\{[^}]+\}\}", text)
        if left:
            raise pc.KitError(f"{template_name} 里有没填上的占位符：{'、'.join(sorted(set(left)))}")
        return text

    changelog = (
        "# 更新日志\n\n"
        "> 最新在上。每条末行写 `推送: <已推送 | 未推送 | 无远程>`，不写提交短号。\n\n"
        f"## {args.date} — 建项目骨架\n\n"
        f"- 按项目规范 {version}（类型 {args.kind}）生成总览、约定文件、更新日志和目录。\n\n"
        "推送: 无远程\n"
    )
    return [
        (args.overview, render("overview.md")),
        (args.conventions, render("conventions.md")),
        ("log/changelog.md", changelog),
        (".gitignore", gitignore_for(args.kind)),
    ]


def main():
    pc.use_utf8_output()
    p = Parser(add_help=False)
    p.add_argument("target")
    p.add_argument("--name", required=True)
    p.add_argument("--kind", required=True)
    p.add_argument("--conventions", default="CLAUDE.md")
    p.add_argument("--overview", default="项目总览.md")
    p.add_argument("--date", default=datetime.date.today().isoformat())
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()

    if args.kind not in pc.KINDS:
        p.error(f"类型只能是 {'、'.join(pc.KINDS)} 之一：{args.kind}")
    try:
        datetime.date.fromisoformat(args.date)
    except ValueError:
        p.error(f"日期要写成 YYYY-MM-DD 且是真实的日期：{args.date}")
    try:
        args.name = check_name(args.name, "项目名")
        args.conventions = check_name(args.conventions, "约定文件名", need_md=True)
        args.overview = check_name(args.overview, "总览文件名", need_md=True)
        if args.conventions.lower() == args.overview.lower():
            raise ValueError("约定文件与总览不能是同一个文件")
    except ValueError as e:
        p.error(str(e))

    target = os.path.abspath(args.target)
    if os.path.dirname(target) == target:
        p.error("目标目录不能是磁盘根目录")
    if os.path.exists(target) and not os.path.isdir(target):
        p.error(f"目标已存在但不是目录：{args.target}")

    try:
        version = pc.standard_version()
        kind = pc.load_kind(args.kind)
        files = build_files(args, kind, version)
    except (pc.KitError, OSError) as e:
        sys.stderr.write(f"规范文件读不出来：{e}\n")
        sys.exit(1)

    for d in kind["mkdirs"]:
        if not SAFE_DIR.match(d) or d in (".", ".."):
            sys.stderr.write(f"类型文件里的目录名不合法：{d}\n")
            sys.exit(1)

    print(f"项目骨架：{args.name}（规范 {version}，类型 {args.kind} {kind['name']}）→ {args.target}")
    plan = []
    for rel, text in files:
        full = os.path.join(target, *rel.split("/"))
        if not inside(target, full):
            sys.stderr.write(f"拒绝写到目标目录之外：{rel}\n")
            sys.exit(1)
        exists = os.path.lexists(full)
        plan.append((rel, full, text, exists))
        print(f"  {'跳过（已存在）' if exists else '新建'} {rel}")
    dirs = []
    for d in kind["mkdirs"] + ["log"]:
        full = os.path.join(target, d)
        if not inside(target, full):
            sys.stderr.write(f"拒绝在目标目录之外建目录：{d}\n")
            sys.exit(1)
        if d not in [x[0] for x in dirs]:
            dirs.append((d, full))
    for d, full in dirs:
        print(f"  {'已有' if os.path.isdir(full) else '建'}目录 {d}/")

    if not args.apply:
        print("未写入。确认后加 --apply。")
        return

    written = 0
    try:
        os.makedirs(target, exist_ok=True)
        for _, full in dirs:
            os.makedirs(full, exist_ok=True)
        for rel, full, text, exists in plan:
            if exists:
                continue
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "x", encoding="utf-8", newline="\n") as f:  # x：已存在就报错，绝不覆盖
                f.write(text)
            written += 1
    except OSError as e:
        sys.stderr.write(f"写入失败：{e}\n")
        sys.exit(1)
    print(f"已写入 {written} 个文件。接下来：填标 🔵 的地方；在项目登记表加一行；建仓库与首次推送按对外动作走。")


if __name__ == "__main__":
    main()
