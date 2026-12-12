"""project_init.py 与 project_check.py 共用的读取函数。只用标准库，只读。

规范的正文只有一份：
  references/project-standard.md   规范版本、通用约定表
  references/collaboration.md      风险分级表
  templates/kind-<代号>.md          类型约定、目录、证据层级、对外动作、总览章节
本模块只负责把它们读出来，不另存一份。
"""
import os
import re
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STANDARD = os.path.join(SKILL_DIR, "references", "project-standard.md")
COLLAB = os.path.join(SKILL_DIR, "references", "collaboration.md")
TEMPLATES = os.path.join(SKILL_DIR, "templates")

KINDS = ("doc", "skill", "service")
CHAPTER_MARK = "<!-- 以下为总览章节 -->"
STAMP_RE = re.compile(r"<!--\s*项目规范\s+(\d+(?:\.\d+)*)\s*·\s*类型\s+([A-Za-z]+)\s*-->")
RULE_RE = re.compile(r"^\s*-\s*\*\*(通|类|本)(\d+)\s+([^*]+?)\*\*", re.M)
MAX_BYTES = 2 * 1024 * 1024  # 单个文件最多读这么多，防止误读大文件


class KitError(Exception):
    """规范文件缺失或格式读不出来。"""


def use_utf8_output():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def read_text(path):
    with open(path, "rb") as f:
        data = f.read(MAX_BYTES)
    return data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


def split_row(line):
    """拆一行 Markdown 表格，认 \\| 转义。"""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    cells = re.split(r"(?<!\\)\|", body)
    return [c.strip().replace("\\|", "|") for c in cells]


def is_separator(line):
    return bool(re.match(r"^\|[-| :]+\|\s*$", line.strip()))


def section(text, heading):
    """取某个标题（整行相同）下面、到下一个同级或更高级标题之前的正文。"""
    lines = text.split("\n")
    level = len(heading) - len(heading.lstrip("#"))
    out, inside = [], False
    for line in lines:
        if not inside:
            if line.strip() == heading:
                inside = True
            continue
        m = re.match(r"^(#{1,6}) ", line)
        if m and len(m.group(1)) <= level:
            break
        out.append(line)
    if not inside:
        raise KitError(f"找不到标题：{heading}")
    return "\n".join(out).strip("\n")


def first_table(text):
    """取正文里第一张表，返回原样的表格行。"""
    rows, started = [], False
    for line in text.split("\n"):
        if line.startswith("|"):
            rows.append(line.rstrip())
            started = True
        elif started:
            break
    if len(rows) < 3 or not is_separator(rows[1]):
        raise KitError("表格读不出来（少于一行数据或缺分隔行）")
    return rows


def table_rows(rows):
    """表格行 → 去掉表头和分隔行后的单元格列表。"""
    return [split_row(r) for r in rows[2:]]


def standard_version():
    m = re.search(r"^规范版本：(\d+(?:\.\d+)*)\s*$", read_text(STANDARD), re.M)
    if not m:
        raise KitError("references/project-standard.md 里读不到「规范版本：」一行")
    return m.group(1)


def version_tuple(v):
    return tuple(int(x) for x in v.split("."))


def common_rules():
    """通用约定：[(编号, 约定名, 做法)]，来自 project-standard.md 第 5 节的表。"""
    body = section(read_text(STANDARD), "## 5 通用约定")
    out = []
    for cells in table_rows(first_table(body)):
        if len(cells) >= 3 and re.match(r"^通\d+$", cells[0]):
            out.append((cells[0], cells[1], cells[2]))
    if len(out) < 5:
        raise KitError("通用约定表读出来不足 5 条，检查 project-standard.md 第 5 节")
    return out


def risk_table():
    """风险分级表，原样返回表格文本。"""
    body = section(read_text(COLLAB), "## 1 风险分级")
    return "\n".join(first_table(body))


def load_kind(kind):
    """读一个类型文件，返回 dict：名称、约定、各表原文、要建的目录、总览章节。"""
    if kind not in KINDS:
        raise KitError(f"类型只能是 {' / '.join(KINDS)}")
    text = read_text(os.path.join(TEMPLATES, f"kind-{kind}.md"))
    if CHAPTER_MARK not in text:
        raise KitError(f"kind-{kind}.md 缺总览章节的分隔标记")
    head, chapters = text.split(CHAPTER_MARK, 1)
    m = re.search(r"^# 类型：(.+?)（" + kind + r"）\s*$", head, re.M)
    if not m:
        raise KitError(f"kind-{kind}.md 的标题读不出类型名")
    rules = []
    for cells in table_rows(first_table(section(head, "## 类型约定"))):
        if len(cells) >= 3 and re.match(r"^类\d+$", cells[0]):
            rules.append((cells[0], cells[1], cells[2]))
    dirs = []
    for line in section(head, "## 建目录").split("\n"):
        m2 = re.match(r"^-\s+(.+?)\s*$", line)
        if m2:
            dirs.append(m2.group(1))
    return {
        "name": m.group(1).strip(),
        "rules": rules,
        "dirs_table": "\n".join(first_table(section(head, "## 目录"))),
        "evidence": "\n".join(first_table(section(head, "## 证据层级"))),
        "actions": "\n".join(first_table(section(head, "## 对外动作"))),
        "mkdirs": dirs,
        "chapters": chapters.strip("\n"),
    }


def render_rules(rules):
    return "\n".join(f"- **{no} {name}**：{how}" for no, name, how in rules)


def find_stamp(text):
    m = STAMP_RE.search(text)
    return (m.group(1), m.group(2)) if m else None


def find_rules(text):
    """文件里的约定条目：{编号: 约定名}。"""
    return {g + n: name.strip() for g, n, name in RULE_RE.findall(text)}
