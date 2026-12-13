"""Lab 2 架构与接口设计：由需求分析模块的产物写出 design/manifest.json 与 design/README.md。

分工（对应 design-choices.yaml 的 D2.1–D2.6）：
  - design-architect 智能体：模块划分、接口签名、依赖与设计说明（数据布局、错误与退出码、输出约定）；
  - design-planner 智能体：读第一个智能体的结果，写需求追溯与实现计划；
  - 本模块只拼提示词、校验、合并与写盘，设计内容全部来自智能体。
"""

from __future__ import annotations

import ast
import json
import re
import time
from pathlib import Path

from chrys.workflows import WorkflowValue

from specformat import extract_json, normalize_fr_id

# 单个智能体最多重做几次（含第一次）：两个智能体串成一轮，一轮内只重做需要重做的那一步
MAX_ATTEMPTS = 2
# 时间闸门：自需求分析开始计时，超过这个秒数就不再重做（25 分钟总时长的余量）
GATE_SECONDS = 1200
# 设计说明至少要有这么多字符，才认为写清了数据布局、错误与退出码、输出约定
README_MIN_CHARS = 120

MODULE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")


ARCH_INSTRUCTIONS = """你在做架构与接口设计的第一步：读规约，给出模块划分、接口签名、依赖与设计说明。

模块划分：
- 6–11 个模块，一个模块一个 Python 文件；path 是相对于目标仓库根目录的路径，如 lib/store.py。
- 按固定分层组织：存储与错误 → 各业务模块 → 命令行入口。业务模块按需求里的功能切片划分。
- 命令行入口拆成**两个**模块：parser 模块（一个 def build_parser() -> argparse.ArgumentParser，
  只声明子命令、位置参数与选项，不调用业务模块）与 cli 模块（def main(argv: list[str] | None = None) -> int，
  负责按命令调用业务模块、打印返回的行、把异常映射成退出码）。这样一个文件只有几十行，
  Lab 3 可以分两次写完，也不会因为写太长而前后不一致。
- name 用小写英文短名（store、readers、cli、parser 这类），不能与 path 里的文件名冲突。

接口签名：
- 只写模块**顶层**的函数与类，不写类的方法，也不写模块内部函数。
- signature 是一行 Python 函数头或类头，例如 def borrow(db: dict, reader: str, book: str) -> None、class Loan。
  必须能被 Python 解析：有 def/class 关键字、参数完整、不带冒号后的函数体。
- 每个业务模块 3–8 个接口；parser 模块有 build_parser，cli 模块有 main。
- 签名要足够具体，Lab 3 会照着它实现：函数名与参数个数必须对得上。
- 返回值要能承载这个接口对应的输出：规约里 output 非空的功能需求，它的接口必须返回 list[str]（只有一行也用
  list[str]）或该行文本，不要写成 -> None；只有确实不产出输出的接口（纯校验、纯保存、纯计算中间值）才用 -> None。

依赖：
- from 依赖 to（导入或调用）。只能引用上面声明的模块；不能成环；每个模块至少出现在一条依赖边上。
- 命令行入口依赖各业务模块；业务模块依赖存储与错误；存储不依赖业务模块。

设计说明（readme，Markdown 文本）：
manifest 装不下数据格式、错误传递与输出排版，这些约定要写进 readme，供 Lab 3 直接照做：
1. 数据文件布局：每个数据文件的位置、顶层结构、关键字段与类型。
2. 错误与退出码映射：退出码各表示什么，各类错误在哪个模块抛出、怎样传到命令行。
3. 输出约定：stdout/stderr 分工、列表分隔、单复数、金额与日期格式、排序规则。
写的时候引用规约条目编号（S-xxx）与规则编号（R-xxx）说明依据；不要复述需求正文，不要写每个函数的行为说明。
readme 用 Markdown，控制在 500–900 字，篇幅放在约定上而不是需求说明上；整份 JSON 越短越不容易在网关超时。

只回复一个 JSON 对象，不要代码块、不要前言、不要解释。形状：
{
  "modules": [{"name": "store", "path": "lib/store.py", "responsibility": "读写数据文件"}],
  "interfaces": [{"module": "store", "signature": "def load(path: Path) -> dict"}],
  "dependencies": [{"from": "cli", "to": "store"}],
  "readme": "# 设计说明\\n……"
}"""


PLAN_INSTRUCTIONS = """你在做架构与接口设计的第二步：为已经定好的模块与接口写需求追溯与实现计划。

需求追溯：
- fr_trace：每条功能需求一项，interfaces 写负责实现它的接口引用，格式「模块名.函数名」或「模块名.类名」；
  引用必须是已声明的接口，每项至少一个有效引用。
- command_trace：每个命令一项，command 只写命令名、不含程序名，与命令清单里的写法一致；interfaces 同上。
- 一条需求涉及多个接口时，写最主要的 1–3 个即可。

实现计划：
- plan：一个任务只负责一个模块，按模块依赖的拓扑序排列：先存储与错误，再各业务模块，最后命令行入口
  （parser 与 cli 两个模块各一个任务，它们的 frs 可以是空数组，但任务本身必须有）。
- id 用 T1、T2……且唯一；module 必须是已声明的模块；frs 是这个任务负责的功能需求编号。
- depends_on 只能指向已有任务的 id，不能成环、不能指向自己；全部任务合起来要覆盖全部模块与全部功能需求。

只回复一个 JSON 对象，不要代码块、不要前言、不要解释。形状：
{
  "fr_trace": [{"fr": "FR-001", "interfaces": ["readers.add_reader"]}],
  "command_trace": [{"command": "reader add", "interfaces": ["readers.add_reader"]}],
  "plan": [{"id": "T1", "module": "store", "frs": ["FR-007"], "depends_on": []}]
}"""


# --------------------------------------------------------------------------- 共用小工具


def _elapsed(state: dict) -> float:
    return time.time() - float(state.get("start") or time.time())


def _parse_signature(signature: str) -> list | None:
    """`def f(a, b) -> X` / `class C(Base)` → ["def"|"class", 名字, 参数个数或 None]。"""
    text = str(signature or "").strip().rstrip(":").strip()
    try:
        tree = ast.parse(text + ": ...")
    except SyntaxError:
        return None
    if len(tree.body) != 1:
        return None
    node = tree.body[0]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        args = node.args
        return ["def", node.name, len(args.posonlyargs) + len(args.args) + len(args.kwonlyargs)]
    if isinstance(node, ast.ClassDef):
        return ["class", node.name, None]
    return None


def _good_path(path: str) -> bool:
    """与评测一致：相对路径、不含 ..、以 .py 结尾、不含冒号。"""
    parts = Path(path.replace("\\", "/")).parts
    return bool(path) and not path.startswith("/") and ".." not in parts and path.endswith(".py") and ":" not in path


def _normalize_command(name, program: str) -> str:
    parts = str(name or "").split()
    if program and parts and parts[0] == program:
        parts = parts[1:]
    return " ".join(parts)


def _back_edges(nodes: list[str], edges: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """找出依赖图里构成环的边（DFS 回边），供就地打断依赖环。"""
    graph: dict[str, list[str]] = {node: [] for node in nodes}
    for src, dst in edges:
        if src in graph and dst in graph:
            graph[src].append(dst)
    state: dict[str, int] = {}
    found: list[tuple[str, str]] = []

    def visit(node: str) -> None:
        state[node] = 1
        for nxt in graph[node]:
            if state.get(nxt) == 1:
                found.append((node, nxt))
            elif state.get(nxt) is None:
                visit(nxt)
        state[node] = 2

    for node in nodes:
        if state.get(node) is None:
            visit(node)
    return found


def _topo_order(nodes: list[str], deps: dict[str, list[str]]) -> list[str]:
    """按依赖排一个顺序；有环时按原顺序补上，保证不丢节点。"""
    ordered: list[str] = []
    seen: set[str] = set()

    def visit(node: str) -> None:
        if node in seen:
            return
        seen.add(node)
        for dep in deps.get(node, []):
            if dep in nodes:
                visit(dep)
        ordered.append(node)

    for node in nodes:
        visit(node)
    return ordered


# --------------------------------------------------------------------------- 提示词素材


def _slice_of(state: dict) -> dict[str, str]:
    names = dict((state.get("plan") or {}).get("names") or {})
    place: dict[str, str] = {}
    for section in state.get("sections") or []:
        name = names.get(section["key"]) or section["key"]
        for fr in section.get("frs") or []:
            place[fr] = name
    return place


def _slice_lines(state: dict) -> str:
    names = dict((state.get("plan") or {}).get("names") or {})
    deps = dict((state.get("plan") or {}).get("deps") or {})
    sections = list(state.get("sections") or [])
    nodes = [names.get(section["key"]) or section["key"] for section in sections]
    by_name = {names.get(section["key"]) or section["key"]: section for section in sections}
    dep_names = {
        names.get(section["key"]) or section["key"]:
            [names[dep] for dep in deps.get(section["key"], []) if dep in names]
        for section in sections
    }
    lines = []
    for name in _topo_order(nodes, dep_names):
        section = by_name.get(name) or {}
        frs = list(section.get("frs") or [])
        span = frs[0] if len(frs) == 1 else (f"{frs[0]} ~ {frs[-1]}" if frs else "（无）")
        dep_text = "、".join(dep_names.get(name) or []) or "无"
        lines.append(f"- {name}（{section.get('title') or ''}，{span}）：依赖 {dep_text}")
    return "\n".join(lines)


def _fr_digest(state: dict, compact: bool = False) -> str:
    entries = dict(state.get("entries") or {})
    place = _slice_of(state)
    lines = []
    for fr in state.get("frs") or []:
        entry = entries.get(fr) or {}
        notes = " ".join(str(entry.get("notes") or "").split())
        if compact and len(notes) > 120:
            notes = notes[:120] + "…"
        block = [f"- {fr}（切片 {place.get(fr, '?')}，{entry.get('spec_id') or ''}）：{notes}"]
        commands = [str(item) for item in entry.get("commands") or []]
        if commands:
            block.append("  命令：" + "；".join(commands))
        if not compact:
            checks = [
                f"{check.get('message')}（退出码 {check.get('exit')}）"
                for check in entry.get("checks") or []
                if isinstance(check, dict)
            ]
            if checks:
                block.append("  错误：" + "；".join(checks))
            output = [str(item) for item in entry.get("output") or []]
            if output:
                block.append("  输出：" + "；".join(output))
        lines.append("\n".join(block))
    return "\n".join(lines)


def _rule_lines(state: dict) -> str:
    rules = (state.get("plan") or {}).get("rules") or []
    if not rules:
        return "（需求里没有可抽取的全局规则）"
    return "\n".join(f"- {rule.get('id')}：{rule.get('text')}" for rule in rules)


def _error_lines(state: dict) -> str:
    errors = list(state.get("errors") or [])
    if not errors:
        return "（接口目录里没有错误）"
    return "\n".join(
        f"- {error.get('command')}：{error.get('message')}（退出码 {error.get('exit')}）"
        for error in errors[:40]
    )


def _command_lines(state: dict) -> str:
    commands = list(state.get("commands") or [])
    if not commands:
        return "（接口目录里没有命令）"
    lines = []
    for command in commands:
        args = "、".join(str(arg) for arg in command.get("args") or []) or "无"
        options = "、".join(str(option) for option in command.get("options") or []) or "无"
        lines.append(f"- {command.get('name')}（参数：{args}；选项：{options}）")
    return "\n".join(lines)


def _interface_lines(state: dict) -> str:
    modules = list(state.get("modules") or [])
    responsibilities = {
        str(item.get("name")): str(item.get("responsibility") or "")
        for item in (state.get("arch") or {}).get("modules") or []
    }
    seen: dict[str, list[str]] = {name: [] for name in modules}
    for item in (state.get("arch") or {}).get("interfaces") or []:
        seen.setdefault(str(item.get("module")), []).append(str(item.get("signature")))
    lines = []
    for name in modules:
        lines.append(f"- 模块 {name}（{responsibilities.get(name, '')}）")
        for signature in seen.get(name) or []:
            lines.append(f"    {signature}")
    return "\n".join(lines) if lines else "（没有接口）"


def _ensure_commands(state: dict) -> None:
    """把本次运行自己产出的命令清单读进状态，供两个智能体的提示词与追溯校验使用。"""
    if "commands" in state:
        return
    path = Path(state["run_dir"]) / "spec" / "interface.json"
    commands: list[dict] = []
    errors: list[dict] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        commands = [
            {"name": str(item["name"]), "args": list(item.get("args") or []),
             "options": list(item.get("options") or [])}
            for item in data.get("commands") or []
            if isinstance(item, dict) and item.get("name")
        ]
        errors = [
            {"command": str(item.get("command") or "*"), "message": str(item.get("message") or ""),
             "exit": item.get("exit")}
            for item in data.get("errors") or []
            if isinstance(item, dict) and item.get("message")
        ]
    except (OSError, ValueError, KeyError, TypeError):
        commands, errors = [], []
    state["commands"] = commands
    state["errors"] = errors


def _command_names(state: dict) -> list[str]:
    return [str(item.get("name")) for item in state.get("commands") or [] if isinstance(item, dict)]


# --------------------------------------------------------------------------- 第一步：模块、接口与依赖


def arch_brief(value: WorkflowValue) -> WorkflowValue:
    """第一步的提示：规约摘要 + 命令清单 + 全局规则 + 上一轮的问题。"""
    state = dict(value.data or {})
    _ensure_commands(state)
    if state.get("arch_ok") or state.get("design_done"):
        state["arch_skip"] = True
        return WorkflowValue(text="", data=state)

    state["arch_skip"] = False
    state["arch_tries"] = int(state.get("arch_tries") or 0) + 1
    parts = [
        ARCH_INSTRUCTIONS,
        f"需求编号：{state.get('requirement_id') or '（未知）'}\n"
        f"程序名：{state.get('command_name') or '（需求没有写程序名）'}",
        "功能切片（按依赖排序）：\n" + _slice_lines(state),
        f"功能需求（共 {len(state.get('frs') or [])} 条）：\n" + _fr_digest(state, compact=True),
        "命令清单：\n" + _command_lines(state),
        "错误清单（接口目录）：\n" + _error_lines(state),
        "全局规则：\n" + _rule_lines(state),
    ]
    if state.get("design_feedback"):
        parts.append("上一轮的回复有问题，请修正后重新输出完整的 JSON：\n" + str(state["design_feedback"]))
    return WorkflowValue(text="\n\n".join(parts), data=state)


def _read_modules(raw, problems: list[str]) -> list[dict]:
    modules: list[dict] = []
    if not isinstance(raw, list):
        problems.append("modules 必须是数组")
        return modules
    names: set[str] = set()
    paths: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            problems.append(f"modules 里有不是对象的条目：{item!r}")
            continue
        name = str(item.get("name") or "").strip()
        path = str(item.get("path") or "").strip().replace("\\", "/")
        responsibility = " ".join(str(item.get("responsibility") or "").split())
        if not MODULE_NAME_RE.match(name):
            problems.append(f"模块名必须是小写英文短名（小写字母开头，只用小写字母、数字、下划线）：{name!r}")
            continue
        if name in names:
            problems.append(f"模块名重复：{name}")
            continue
        if not _good_path(path):
            problems.append(f"{name} 的 path 必须是相对于目标仓库根目录、不含 ..、以 .py 结尾的路径：{path!r}")
            continue
        if path in paths:
            problems.append(f"{name} 的 path 与其他模块重复：{path}")
            continue
        if not responsibility:
            problems.append(f"{name} 缺少 responsibility")
            continue
        names.add(name)
        paths.add(path)
        modules.append({"name": name, "path": path, "responsibility": responsibility})
    return modules


def _read_interfaces(raw, module_names: set[str], problems: list[str]) -> tuple[list[dict], dict]:
    interfaces: list[dict] = []
    parsed: dict[str, list] = {}
    if not isinstance(raw, list):
        problems.append("interfaces 必须是数组")
        return interfaces, parsed
    for item in raw:
        if not isinstance(item, dict):
            problems.append(f"interfaces 里有不是对象的条目：{item!r}")
            continue
        module = str(item.get("module") or "").strip()
        signature = str(item.get("signature") or "").strip()
        info = _parse_signature(signature)
        if info is None:
            problems.append(
                f"签名无法解析（要写成一行函数头或类头，如 def borrow(db: dict) -> None、class Loan）：{signature!r}"
            )
            continue
        if module not in module_names:
            problems.append(f"接口 {info[1]} 所属的模块 {module!r} 没有在 modules 中声明")
            continue
        ref = f"{module}.{info[1]}"
        if ref in parsed:
            problems.append(f"接口重复声明：{ref}")
            continue
        parsed[ref] = [module, info[0], info[2]]
        interfaces.append({"module": module, "signature": signature})
    return interfaces, parsed


def _read_dependencies(raw, module_names: set[str], problems: list[str],
                       warnings: list[str] | None = None) -> list[dict]:
    dependencies: list[dict] = []
    if not isinstance(raw, list):
        problems.append("dependencies 必须是数组")
        return dependencies
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            problems.append(f"dependencies 里有不是对象的条目：{item!r}")
            continue
        src = str(item.get("from") or "").strip()
        dst = str(item.get("to") or "").strip()
        if src not in module_names or dst not in module_names:
            problems.append(f"依赖 {src!r} → {dst!r} 引用了没有声明的模块")
            continue
        if src == dst:
            problems.append(f"模块 {src} 不能依赖自身")
            continue
        if (src, dst) in seen:
            continue
        seen.add((src, dst))
        dependencies.append({"from": src, "to": dst})

    names = list(module_names)
    edges = [(dep["from"], dep["to"]) for dep in dependencies]
    broken = _back_edges(names, edges)
    if broken:
        problems.append("模块依赖有环：" + "、".join(f"{src} → {dst}" for src, dst in broken))
        drops = set(broken)
        dependencies = [dep for dep in dependencies if (dep["from"], dep["to"]) not in drops]

    linked = {value for dep in dependencies for value in (dep["from"], dep["to"])}
    orphans = [name for name in module_names if name not in linked] if len(module_names) > 1 else []
    if orphans:
        # 孤立模块只影响图的完整度，不影响实现：记成提醒，不值得为它重跑一次架构
        (warnings if warnings is not None else problems).append(
            "这些模块没有任何依赖边（孤立模块）：" + "、".join(orphans))
    return dependencies


def arch_check(value: WorkflowValue) -> WorkflowValue:
    """解析第一步的 JSON，校验并保存架构；设计说明写入 design/README.md。"""
    state = dict(value.data or {})
    if state.get("arch_skip"):
        state["arch_skip"] = False
        return WorkflowValue(text="沿用上一轮的架构与设计说明。", data=state)

    problems: list[str] = []
    warnings: list[str] = []
    data = extract_json(value.text or "")
    modules: list[dict] = []
    interfaces: list[dict] = []
    parsed: dict[str, list] = {}
    dependencies: list[dict] = []
    readme = ""

    if not isinstance(data, dict):
        problems.append("回复里没有找到 JSON 对象")
    else:
        modules = _read_modules(data.get("modules"), problems)
        module_names = {item["name"] for item in modules}
        if len(modules) < 2:
            problems.append("至少要有 2 个模块（存储与错误、业务模块、命令行入口）")
        interfaces, parsed = _read_interfaces(data.get("interfaces"), module_names, problems)
        if not interfaces:
            problems.append("interfaces 为空：至少要为每个模块写出顶层接口")
        dependencies = _read_dependencies(data.get("dependencies"), module_names, problems, warnings)
        readme = str(data.get("readme") or "").strip()
        if len(readme) < README_MIN_CHARS:
            problems.append("readme 太短：要写数据文件布局、错误与退出码映射、输出约定三部分")
        elif "退出码" not in readme:
            problems.append("readme 缺少错误与退出码映射（要说明各退出码的含义与错误的传递方式）")

    if modules:
        state["arch"] = {
            "modules": modules,
            "interfaces": interfaces,
            "dependencies": dependencies,
            "readme": readme,
        }
        state["ifaces"] = parsed
        state["modules"] = [item["name"] for item in modules]
    else:
        state["arch"] = None
        state["ifaces"] = {}
        state["modules"] = []

    if readme:
        design_dir = Path(state["run_dir"]) / "design"
        design_dir.mkdir(parents=True, exist_ok=True)
        (design_dir / "README.md").write_text(readme.rstrip() + "\n", encoding="utf-8")

    state["arch_warnings"] = warnings
    state["arch_ok"] = not problems and bool(modules) and bool(interfaces)
    if problems:
        state["design_feedback"] = "\n".join(problems)
    else:
        state["design_feedback"] = ""
    text = (
        f"架构：{len(modules)} 个模块，{len(interfaces)} 个接口，{len(dependencies)} 条依赖。"
        if state["arch_ok"]
        else "第 %d 轮架构不合格：%s" % (state.get("arch_tries") or 0, "；".join(problems))
    )
    return WorkflowValue(text=text, data=state)


# --------------------------------------------------------------------------- 第二步：追溯与计划


def plan_brief(value: WorkflowValue) -> WorkflowValue:
    """第二步的提示：已定好的模块与接口 + FR/命令清单 + 上一轮的问题。"""
    state = dict(value.data or {})
    _ensure_commands(state)
    if not state.get("arch_ok") or state.get("design_done"):
        state["plan_skip"] = True
        return WorkflowValue(text="", data=state)

    state["plan_skip"] = False
    parts = [
        PLAN_INSTRUCTIONS,
        "已声明的模块与接口：\n" + _interface_lines(state),
        "全部功能需求（共 %d 条）：\n%s" % (len(state.get("frs") or []), _fr_digest(state, compact=True)),
        "接口目录里的命令：\n" + "\n".join(f"- {name}" for name in _command_names(state)),
    ]
    if state.get("design_feedback"):
        parts.append("上一轮的回复有问题，请修正后重新输出完整的 JSON：\n" + str(state["design_feedback"]))
    return WorkflowValue(text="\n\n".join(parts), data=state)


def _merge_trace(state: dict, data: dict, problems: list[str]) -> list[dict]:
    frs = [str(fr) for fr in state.get("frs") or []]
    commands = _command_names(state)
    ifaces = dict(state.get("ifaces") or {})
    program = str(state.get("command_name") or "")
    trace: list[dict] = []

    raw = data.get("fr_trace")
    if not isinstance(raw, list):
        problems.append("fr_trace 必须是数组")
        raw = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            problems.append(f"fr_trace 里有不是对象的条目：{item!r}")
            continue
        fr = normalize_fr_id(item.get("fr"))
        if fr is None:
            problems.append(f"无法识别的 FR 编号：{item.get('fr')!r}")
            continue
        if fr not in frs:
            problems.append(f"{fr} 不是本次需求的功能需求")
            continue
        if fr in seen:
            problems.append(f"{fr} 的追溯重复出现")
            continue
        refs = [str(ref).strip() for ref in item.get("interfaces") or [] if isinstance(ref, str)]
        valid = [ref for ref in refs if ref in ifaces]
        if not valid:
            problems.append(f"{fr} 的 interfaces 没有引用已声明的接口：{refs}")
            continue
        seen.add(fr)
        trace.append({"fr": fr, "interfaces": valid[:6]})
    missing = [fr for fr in frs if fr not in seen]
    if missing:
        problems.append("这些功能需求没有追溯到已声明的接口：" + "、".join(missing[:12]))

    raw = data.get("command_trace")
    if not isinstance(raw, list):
        problems.append("command_trace 必须是数组")
        raw = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            problems.append(f"command_trace 里有不是对象的条目：{item!r}")
            continue
        command = _normalize_command(item.get("command"), program)
        if command not in commands:
            problems.append(f"{command!r} 不在接口目录的命令里")
            continue
        if command in seen:
            problems.append(f"命令 {command!r} 的追溯重复出现")
            continue
        refs = [str(ref).strip() for ref in item.get("interfaces") or [] if isinstance(ref, str)]
        valid = [ref for ref in refs if ref in ifaces]
        if not valid:
            problems.append(f"命令 {command!r} 的 interfaces 没有引用已声明的接口：{refs}")
            continue
        seen.add(command)
        trace.append({"command": command, "interfaces": valid[:6]})
    missing = [command for command in commands if command not in seen]
    if missing:
        problems.append("这些命令没有追溯到已声明的接口：" + "、".join(missing[:12]))
    return trace


def _merge_plan(state: dict, data: dict, problems: list[str]) -> list[dict]:
    frs = [str(fr) for fr in state.get("frs") or []]
    modules = [str(name) for name in state.get("modules") or []]
    raw = data.get("plan")
    if not isinstance(raw, list):
        problems.append("plan 必须是数组")
        return []

    tasks: list[dict] = []
    ids: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            problems.append(f"plan 里有不是对象的条目：{item!r}")
            continue
        task_id = str(item.get("id") or "").strip()
        module = str(item.get("module") or "").strip()
        if not task_id:
            problems.append("plan 里有任务缺少 id")
            continue
        if task_id in ids:
            problems.append(f"任务编号重复：{task_id}")
            continue
        if module not in modules:
            problems.append(f"任务 {task_id} 的 module {module!r} 不是已声明的模块")
            continue
        raw_frs = [normalize_fr_id(fr) for fr in item.get("frs") or []]
        task_frs = [fr for fr in raw_frs if fr]
        for fr in task_frs:
            if fr not in frs:
                problems.append(f"任务 {task_id} 的 frs 里 {fr} 不是本次需求的功能需求")
        task_frs = [fr for fr in task_frs if fr in frs]
        ids.append(task_id)
        tasks.append({
            "id": task_id,
            "module": module,
            "frs": task_frs,
            "depends_on": [str(dep).strip() for dep in item.get("depends_on") or [] if isinstance(dep, str)],
        })

    # 依赖只能指向已有任务，不能指向自己
    for task in tasks:
        deps = []
        for dep in task["depends_on"]:
            if dep == task["id"]:
                problems.append(f"任务 {task['id']} 依赖了自身")
            elif dep not in ids:
                problems.append(f"任务 {task['id']} 依赖了不存在的任务：{dep!r}")
            elif dep not in deps:
                deps.append(dep)
        task["depends_on"] = deps

    edges = [(task["id"], dep) for task in tasks for dep in task["depends_on"]]
    broken = _back_edges(ids, edges)
    if broken:
        problems.append("任务依赖有环：" + "、".join(f"{src} → {dst}" for src, dst in broken))
        drops = set(broken)
        for task in tasks:
            task["depends_on"] = [dep for dep in task["depends_on"] if (task["id"], dep) not in drops]

    planned_modules = {task["module"] for task in tasks}
    miss_modules = [name for name in modules if name not in planned_modules]
    if miss_modules:
        problems.append("plan 没有覆盖这些模块：" + "、".join(miss_modules))
    planned_frs = {fr for task in tasks for fr in task["frs"]}
    miss_frs = [fr for fr in frs if fr not in planned_frs]
    if miss_frs:
        problems.append("plan 没有覆盖这些功能需求：" + "、".join(miss_frs[:12]))
    return tasks


def _write_manifest(state: dict) -> None:
    arch = state.get("arch")
    if not arch:
        return
    manifest = {
        "modules": arch["modules"],
        "interfaces": arch["interfaces"],
        "dependencies": arch["dependencies"],
        "trace": list(state.get("trace") or []),
        "plan": list(state.get("tasks") or []),
    }
    design_dir = Path(state["run_dir"]) / "design"
    design_dir.mkdir(parents=True, exist_ok=True)
    (design_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def plan_check(value: WorkflowValue) -> WorkflowValue:
    """解析第二步的 JSON，合并成 manifest.json 并写盘；不合格就带着问题重做一轮。"""
    state = dict(value.data or {})
    problems: list[str] = []
    if not state.get("plan_skip"):
        state["plan_tries"] = int(state.get("plan_tries") or 0) + 1
        data = extract_json(value.text or "")
        if not isinstance(data, dict):
            problems.append("回复里没有找到 JSON 对象")
            data = {}
        trace = _merge_trace(state, data, problems)
        tasks = _merge_plan(state, data, problems)
        # 重做的一轮如果比上一轮更差，留上一轮的结果（按条数比较，多一条就多一分覆盖）
        if len(trace) < len(state.get("trace") or []):
            trace = list(state["trace"])
        if len(tasks) < len(state.get("tasks") or []):
            tasks = list(state["tasks"])
        state["trace"] = trace
        state["tasks"] = tasks
        if problems:
            state["design_feedback"] = "\n".join(problems)
        else:
            state["design_feedback"] = ""

    _write_manifest(state)

    arch_tries = int(state.get("arch_tries") or 0)
    plan_tries = int(state.get("plan_tries") or 0)
    ok = not problems and bool(state.get("trace")) and bool(state.get("tasks"))
    tries = plan_tries if not state.get("plan_skip") else arch_tries
    done = ok or tries >= MAX_ATTEMPTS or _elapsed(state) > GATE_SECONDS
    if ok:
        text = "设计已写入：%d 个模块，%d 条追溯，%d 个任务。" % (
            len(state.get("modules") or []),
            len(state.get("trace") or []),
            len(state.get("tasks") or []),
        )
    elif state.get("arch") and not state.get("arch_ok"):
        text = "设计未通过校验，先按现有架构落盘：%s" % "；".join(problems)[:300]
    else:
        text = "第 %d 轮设计不合格：%s" % (tries, "；".join(problems)[:300])
    return WorkflowValue(text=text, data={**state, "design_ok": ok, "design_done": done})
