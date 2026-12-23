"""项目体检：扫一个放项目的根目录，报告每个项目缺什么、哪里与现行项目规范矛盾。

用法：
    python project_check.py <根目录> [--registry <项目登记.md>] [--out <报告.md>] [--strict]

选项：
    --registry <文件>   项目登记表（目录、类型、定位、备注四列）；给了就按它区分项目、工作树、非项目，并报出没登记的目录
    --out <文件>        把报告写成 UTF-8 文件（已存在就报错，不覆盖）；不给就打印到屏幕
    --strict            有问题时退出码为 1（默认总是 0，方便当报告用）

只读：不改任何项目里的文件，不运行任何命令，不联网；只读各项目根上的几个文件，需求文档类项目另看文档目录里的文件名（不读内容）。
唯一会写的是 --out 指定的那一份报告。
远程地址里带的用户名和口令不输出。只用标准库。规程见 references/project-standard.md 第 8、9 节。
退出码：0 = 跑完；1 = 加了 --strict 且有问题，或规范文件读不出来；2 = 参数不对。
"""
import argparse
import os
import re
import sys

sys.dont_write_bytecode = True  # 不在技能目录里留缓存文件
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project_common as pc  # noqa: E402

CONVENTION_FILES = ("CLAUDE.md", "AGENTS.md")
ENTRY_NAMES = {"readme.md", "license", "license.md", ".gitignore", ".gitattributes"}
SUBSECTIONS = ("项目构成", "协作约定", "对外动作", "证据层级", "目录", "分支与工作树", "交接入口", "以谁为准")
ORDER = {"矛盾": 0, "缺失": 1, "结构": 2, "提示": 3}
NON_PROJECT, WORKTREE = "非项目", "工作树"
CLUTTER = 5


class Parser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(f"参数不对：{message}\n")
        sys.stderr.write("用法：python project_check.py <根目录> [--registry <项目登记.md>] [--out <报告.md>] [--strict]\n")
        sys.exit(2)


def read_registry(path):
    """登记表 → {目录: (类型, 定位, 备注)}。只认表头含 目录 和 类型 的那张表。"""
    out, cols = {}, None
    for line in pc.read_text(path).split("\n"):
        if not line.startswith("|"):
            cols = None  # 表结束；下一张表要重新认表头
            continue
        cells = pc.split_row(line)
        if "目录" in cells and "类型" in cells:
            cols = {name: i for i, name in enumerate(cells)}
            continue
        if cols is None or pc.is_separator(line):
            continue

        def get(name):
            i = cols.get(name)
            return cells[i].strip("` ") if i is not None and i < len(cells) else ""

        name = get("目录")
        if name:
            out[name] = (get("类型"), get("定位"), get("备注"))
    return out


def root_files(path):
    try:
        with os.scandir(path) as it:
            return sorted(e.name for e in it if e.is_file(follow_symlinks=False))
    except OSError:
        return []


def find_overview(files):
    return [f for f in files if f.lower().endswith(".md") and ("项目总览" in f or "项目概况" in f)]


def git_info(path):
    """返回（仓库形态, 远程地址）。只读 .git 下的 config，不运行 git。"""
    dot = os.path.join(path, ".git")
    if os.path.isfile(dot):
        return "工作树", ""
    if not os.path.isdir(dot):
        return "无", ""
    url = ""
    try:
        in_remote = False
        for line in pc.read_text(os.path.join(dot, "config")).split("\n"):
            s = line.strip()
            if s.startswith("["):
                in_remote = s.startswith('[remote "origin"')
            elif in_remote and s.startswith("url"):
                url = s.split("=", 1)[1].strip()
                break
    except OSError:
        pass
    return ("有远程" if url else "仅本地"), mask_url(url)


def mask_url(url):
    """去掉地址里的用户名、口令和查询串，只留主机与路径。"""
    url = re.sub(r"^([a-z][a-z0-9+.-]*://)[^/@\s]+@", r"\1", url, flags=re.I)
    url = re.sub(r"^[^/@\s:]+@([^:/\s]+):", r"\1:", url)  # git@host:owner/repo
    return url.split("?", 1)[0]


DOC_DIRS = ("brd", "prd", "trd", "design", "Prototype")   # 放主文档与设计稿的目录（Prototype 是老项目的叫法）
NO_SCRIPT_DIRS = ("brd", "prd", "trd", "assets")            # 这些目录里不该有脚本
COPY_WORD = re.compile(r"(最终版|终版|备份|副本|[-_ ]旧|[-_ ]old|[-_ ]bak)$", re.I)
# 文件名结尾的日期或修订号。需求名本身可以带版本（如 larkbot V3），所以单独一个带版本的文件不算副本，
# 只有去掉这些结尾后同一目录里撞名的，才算同一份文档存了几份。
REV_TAIL = re.compile(r"[-_ ]*(20\d{2}[-.]?\d{2}[-.]?\d{2}|v\d+(\.\d+)*|第?\d+版|r\d+)$", re.I)
SCRIPT_EXT = (".py", ".sh", ".ps1", ".bat")
WALK_MAX = 5000  # 一个项目最多看这么多个文件名，防止扫进巨大的目录


def walk_names(path, tops):
    """只读文件名：返回 tops 这些顶层目录下的相对路径。不跟链接，不读内容，深度不超过 6 层。"""
    out = []
    for top in tops:
        base = os.path.join(path, top)
        if not os.path.isdir(base) or os.path.islink(base):
            continue
        for r, ds, fs in os.walk(base, followlinks=False):
            depth = os.path.relpath(r, base).count(os.sep) + 1
            ds[:] = sorted(d for d in ds if not d.startswith(".") and d != "node_modules"
                           and not os.path.islink(os.path.join(r, d))) if depth < 6 else []
            for f in sorted(fs):
                out.append(os.path.relpath(os.path.join(r, f), path).replace(os.sep, "/"))
                if len(out) >= WALK_MAX:
                    return out
    return out


def misplaced(path):
    """需求文档类项目：像旧版副本的文档、放在文档或图片目录里的脚本。只看文件名。"""
    probs = []
    copies, groups = [], {}
    for f in walk_names(path, DOC_DIRS):
        if not f.lower().endswith(".md"):
            continue
        folder, _, name = f.rpartition("/")
        stem = name[:-3]
        note = stem.endswith("-备注")
        if note:
            stem = stem[:-3]
        if COPY_WORD.search(stem):
            copies.append(f)
            continue
        base = stem
        while REV_TAIL.search(base):
            base = REV_TAIL.sub("", base)
        groups.setdefault((folder, base.strip().lower(), note), []).append(f)
    for members in groups.values():
        if len(members) > 1:
            copies.extend(members)
    copies.sort()
    if copies:
        probs.append(("提示", f"有 {len(copies)} 个文档像同一份文档存了几份（一条需求一份，变更记在文档里，历史内容进备注）：{'、'.join(copies[:3])}"
                      + (" 等" if len(copies) > 3 else "")))
    scripts = [f for f in walk_names(path, NO_SCRIPT_DIRS) if f.lower().endswith(SCRIPT_EXT)]
    if scripts:
        probs.append(("提示", f"有 {len(scripts)} 个脚本放在文档或图片目录里，应进 scripts/：{'、'.join(scripts[:3])}"
                      + (" 等" if len(scripts) > 3 else "")))
    return probs


def check_project(path, name, reg_kind, current, standard_rules):
    files = root_files(path)
    probs = []
    overviews = find_overview(files)
    convs = [f for f in CONVENTION_FILES if f in files]
    row = {"总览": "、".join(overviews) or "无", "约定": "、".join(convs) or "无", "版本": "无"}

    if not overviews:
        probs.append(("缺失", "没有项目总览"))
    elif len(overviews) > 1:
        probs.append(("结构", f"根目录有 {len(overviews)} 份总览：{'、'.join(overviews)}，留一份作入口"))
    if not convs:
        probs.append(("缺失", "没有约定文件（CLAUDE.md 或 AGENTS.md）"))

    texts = {}
    for f in overviews[:1] + convs:
        try:
            texts[f] = pc.read_text(os.path.join(path, f))
        except OSError:
            probs.append(("提示", f"{f} 读不出来"))

    ov = texts.get(overviews[0]) if overviews else None
    cv_name = next((f for f in convs if f in texts), None)
    cv = texts.get(cv_name) if cv_name else None

    # 过时或与通用约定相反的写法
    for f, text in texts.items():
        for line in text.split("\n"):
            if re.search(r"提交\s*[:：]\s*<\s*commit|commit\s*短号\s*[|｜\\]+\s*待提交", line, re.I):
                probs.append(("矛盾", f"{f} 仍要求日志写提交短号，与通1 相反"))
                break
        for line in text.split("\n"):
            if re.search(r"memory|会话记忆", line, re.I) and re.search(r"三处|同步", line):
                probs.append(("矛盾", f"{f} 把约定抄进会话记忆并要求手工同步，与通10 相反"))
                break

    # 规范版本
    stamps = {f: pc.find_stamp(t) for f, t in texts.items()}
    stamped = {f: s for f, s in stamps.items() if s}
    if texts and not stamped:
        probs.append(("结构", "总览与约定文件都没有规范版本，还没按项目规范对齐"))
    for f, (ver, kind) in stamped.items():
        if pc.version_tuple(ver) < pc.version_tuple(current):
            probs.append(("结构", f"{f} 的规范版本是 {ver}，现行 {current}"))
        if reg_kind in pc.KINDS and kind != reg_kind:
            probs.append(("矛盾", f"{f} 写的类型是 {kind}，登记表是 {reg_kind}"))
    if stamped:
        vers = sorted({s[0] for s in stamped.values()}, key=pc.version_tuple)
        row["版本"] = "、".join(vers)
        for f in texts:
            if f not in stamped:
                probs.append(("结构", f"{f} 没有规范版本，另一份有"))

    # 总览结构
    if ov is not None:
        has_zero = re.search(r"^##\s*〇", ov, re.M)
        if not has_zero:
            if re.search(r"^#{2,3}\s.*协作约定", ov, re.M):
                probs.append(("结构", "总览有协作约定，但不在〇章"))
            else:
                probs.append(("缺失", "总览里没有协作约定"))
        elif overviews[0] in stamped:
            heads = set(re.findall(r"^###\s+(.+?)\s*$", ov, re.M))
            missing = [s for s in SUBSECTIONS if s not in heads]
            if missing:
                probs.append(("结构", f"总览〇章缺小节：{'、'.join(missing)}"))

    # 约定编号：总览与约定文件一致；通用约定与现行规范一致
    if ov is not None and cv is not None and overviews[0] in stamped and cv_name in stamped:
        a, b = pc.find_rules(ov), pc.find_rules(cv)
        for no in sorted(set(a) | set(b), key=lambda x: (x[0], int(x[1:]))):
            if no not in a:
                probs.append(("矛盾", f"{no} 只在 {cv_name} 里有，总览〇章没有"))
            elif no not in b:
                probs.append(("矛盾", f"{no} 只在总览〇章里有，{cv_name} 没有"))
            elif a[no] != b[no]:
                probs.append(("矛盾", f"{no} 两边约定名不同：总览「{a[no]}」，{cv_name}「{b[no]}」"))
        if stamps[overviews[0]][0] == current:
            for no, rule_name, _ in standard_rules:
                if no not in a:
                    probs.append(("结构", f"总览〇章缺通用约定 {no} {rule_name}"))
                elif a[no] != rule_name:
                    probs.append(("结构", f"{no} 的约定名与现行规范不同：这里「{a[no]}」，规范「{rule_name}」"))

    todo = sum(t.count("🔵") for f, t in texts.items() if f in stamped)
    if todo:
        probs.append(("提示", f"还有 {todo} 处 🔵 待填"))

    entry = {f.lower() for f in overviews + list(CONVENTION_FILES)} | ENTRY_NAMES
    loose = [f for f in files if f.lower() not in entry and not f.lower().endswith(".skill")]  # 技能安装包本来就放根目录
    if len(loose) > CLUTTER:
        probs.append(("提示", f"根目录另有 {len(loose)} 个文件，看是否该进子目录"))

    kind = reg_kind if reg_kind in pc.KINDS else next((s[1] for s in stamped.values()), "")
    if kind == "doc":
        probs.extend(misplaced(path))

    repo, url = git_info(path)
    row["仓库"] = repo + (f"（{url}）" if url else "")
    probs.sort(key=lambda p: ORDER[p[0]])
    return row, probs


def looks_like_project(path):
    files = root_files(path)
    return bool(find_overview(files)) or any(f in files for f in CONVENTION_FILES) or os.path.exists(os.path.join(path, ".git"))


def cell(text):
    return str(text).replace("|", "\\|")


def main():
    pc.use_utf8_output()
    p = Parser(add_help=False)
    p.add_argument("root")
    p.add_argument("--registry")
    p.add_argument("--strict", action="store_true")
    p.add_argument("--out")
    args = p.parse_args()

    if not os.path.isdir(args.root):
        p.error(f"根目录不存在或不是目录：{args.root}")
    registry = {}
    if args.registry:
        if not os.path.isfile(args.registry):
            p.error(f"登记表不存在：{args.registry}")
        registry = read_registry(args.registry)
        if not registry:
            p.error("登记表里没读到表头含 目录 和 类型 的表")

    try:
        current = pc.standard_version()
        standard_rules = pc.common_rules()
    except (pc.KitError, OSError) as e:
        sys.stderr.write(f"规范文件读不出来：{e}\n")
        sys.exit(1)

    with os.scandir(args.root) as it:
        dirs = sorted(e.name for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith("."))

    rows, details, skipped, worktrees, unknown = [], [], [], [], []
    for name in dirs:
        path = os.path.join(args.root, name)
        kind = registry.get(name, ("", "", ""))[0]
        if kind == NON_PROJECT:
            skipped.append(name)
            continue
        if kind == WORKTREE:
            worktrees.append(name)
            continue
        if registry and name not in registry and not looks_like_project(path):
            unknown.append((name, "没有总览、约定文件和仓库，看着不像项目"))
            continue
        row, probs = check_project(path, name, kind, current, standard_rules)
        if registry and name not in registry:
            unknown.append((name, "有项目的样子，没登记"))
            probs.insert(0, ("缺失", "不在项目登记表里"))
        elif kind and kind not in pc.KINDS:
            probs.insert(0, ("结构", f"登记表里的类型「{kind}」不认识，应为 doc、skill、service、工作树、非项目之一"))
        probs.sort(key=lambda x: ORDER[x[0]])  # 稳定排序：同类问题保持原来的先后
        rows.append((name, kind or "未登记", row, probs))
        if probs:
            details.append((name, probs))

    gone = sorted(n for n in registry if n not in dirs)
    hard = sum(1 for _, _, _, pr in rows if any(c != "提示" for c, _ in pr))

    lines = []
    emit = lines.append
    emit(f"# 项目体检（项目规范 {current}）")
    emit("")
    emit(f"根目录下 {len(dirs)} 个目录：项目 {len(rows)} 个（有问题 {hard} 个）· 工作树 {len(worktrees)} 个 · 非项目 {len(skipped)} 个"
          + (f" · 登记表里有而目录不存在 {len(gone)} 个" if gone else ""))
    emit("")
    emit("## 一览")
    emit("")
    emit("| 项目 | 类型 | 总览 | 约定文件 | 规范版本 | 仓库 | 矛盾 | 缺失 | 结构 |")
    emit("|---|---|---|---|---|---|---|---|---|")
    for name, kind, row, probs in rows:
        n = {c: sum(1 for x, _ in probs if x == c) for c in ORDER}
        emit(f"| {cell(name)} | {cell(kind)} | {cell(row['总览'])} | {cell(row['约定'])} | {row['版本']} | {cell(row['仓库'])} | {n['矛盾']} | {n['缺失']} | {n['结构']} |")
    emit("")
    emit("## 问题")
    emit("")
    if not details:
        emit("没有问题。")
        emit("")
    for name, probs in details:
        emit(f"### {name}")
        emit("")
        for c, msg in probs:
            emit(f"- [{c}] {msg}")
        emit("")
    if unknown:
        emit("## 没登记的目录")
        emit("")
        for name, why in unknown:
            emit(f"- {name}：{why}")
        emit("")
    if gone:
        emit("## 登记表里有、目录不存在")
        emit("")
        for name in gone:
            emit(f"- {name}")
        emit("")
    if worktrees:
        emit(f"工作树（约定随主仓库，不单独查）：{'、'.join(worktrees)}")
    if skipped:
        emit(f"非项目（跳过）：{'、'.join(skipped)}")

    report = "\n".join(lines) + "\n"
    if args.out:
        try:
            with open(args.out, "x", encoding="utf-8", newline="\n") as f:  # x：已存在就报错，不覆盖
                f.write(report)
        except FileExistsError:
            sys.stderr.write(f"报告文件已存在，不覆盖：{args.out}\n")
            sys.exit(1)
        except OSError as e:
            sys.stderr.write(f"报告写不进去：{e}\n")
            sys.exit(1)
        print(f"报告已写到 {args.out}：项目 {len(rows)} 个，有问题 {hard} 个，没登记 {len(unknown)} 个")
    else:
        sys.stdout.write(report)

    sys.exit(1 if args.strict and (hard or gone or unknown) else 0)


if __name__ == "__main__":
    main()
