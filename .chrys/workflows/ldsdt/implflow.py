"""Lab 3 实现模块：读设计与规约，把目标仓库写进 run_dir/repo/ 并在工作流里自检。

链路（对应 design-choices.yaml 的 D3.1–D3.5）：
    setup（推导包结构、运行命令与任务队列；入口模块排在最前面）
    → scaffold-loop（智能体写 pyproject/README/__init__/ldsdt-run.json，安装探针校验）
    → stubs（Python 按 manifest 生成只有签名的存根）
    → task-loop（按拓扑序分批并发填充，每批 ast 一致性、哈希审计与场景自检）
    → verify-loop（安装 → 跑全部场景 → 只把失败项反馈给智能体，最多两轮修复）
    → finish（按通过率保留最好一版）

分工：Python 节点只做四件事——按 manifest 生成只有签名的存根、检查设计一致性与场景、
安装并运行目标仓库、把问题反馈给智能体。parser、命令分派、业务逻辑、输出格式与错误处理
全部由智能体写出（Lab 3「实现必须由智能体完成」）。

本模块只用标准库与 pyyaml，不导入课程工具包 ldsdt_kit。
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath

import yaml

from chrys.workflows import WorkflowValue

# --------------------------------------------------------------------------- 闸门与上限

SCAFFOLD_TRIES = 2        # 脚手架智能体最多试几次（含第一次）
TASK_TRIES = 2            # 单个模块任务最多试几次
BATCH_SIZE = 3            # 一批同时填充几个业务模块（iCode 单次运行最多 4 个并发智能体，留一个槽给入口专轨）

# 时间策略：节点超时只用于「失败有替代路径」的地方，绝不用于收紧关键步骤的预算。
#   · 必有后续依赖的智能体（planner/architect/scaffold/写手/修复轮）：失败 = 整次运行失败，
#     没有补偿分支，超时只会把「再等一两分钟就写完」变成「零产出」，因此不设 timeout；
#     断流交给框架的 wire retry 原地重发，也不再配节点级重试（重试会整段重写回复）。
#   · Python 子进程（安装 / 单场景 / --help）：超时 = 这项检查失败，运行照常继续，保留。
#   · 启动前的闸门：剩余时间明显不够时不启动（跳过是少几分，不是归零），用实测成本估算。
WAVE_COST = 180           # 一批写手的典型墙钟（中位；尾部约 400）：只用于跳过闸门
ENTRY_COST = 540          # 入口写手的典型墙钟（实测 8–13 分钟）：只用于跳过闸门
IMPL_REPAIR_COST = 360    # 集成修复一轮的典型墙钟：只用于跳过闸门
IMPL_REPAIR_ROUNDS = 2    # 自检后集成修复最多几轮
TEST_STAGE_RESERVE = 2700 # Lab 4/期末还要留约 45 分钟给测试设计与迭代，集成修复不能挤占
BROKEN_IMPL_RESERVE = 900 # 自检通过率很低时改留 15 分钟：先修实现，再跑测试设计
FINISH_RESERVE = 240      # 留给自检与收尾的时间：自检跑全量场景要几十秒
DEADLINE_SECONDS = 2700   # 45 分钟总上限（评测的超时限制）

INSTALL_TIMEOUT = 300
STEP_TIMEOUT = 30
HELP_TIMEOUT = 60
VENV_TIMEOUT = 180

ACCEPT_HEADING_RE = re.compile(r"^#[ \t]*验收场景[ \t]*$", re.M)
NEXT_H1_RE = re.compile(r"^#[ \t]+\S", re.M)
FENCE_RE = re.compile(r"```ya?ml[ \t]*\n(.*?)```", re.S)

IGNORED_COPY = shutil.ignore_patterns("*.egg-info", "__pycache__", ".venv", ".git")


# --------------------------------------------------------------------------- 小工具


def _elapsed(state: dict) -> float:
    return time.time() - float(state.get("start") or time.time())


def _remaining(state: dict) -> float:
    """距离总上限还剩多少秒。

    Lab 1–3 用 2700（45 分钟）；Lab 4 是 90 分钟（内部留 100 秒余量，5300）；
    期末是 120 分钟（内部留 300 秒余量，6900）。prepare 会把总上限写进 state["deadline"]。
    这只是「还开不开新步骤」的闸门，不是节点超时。
    """
    deadline = float(state.get("deadline") or DEADLINE_SECONDS)
    return deadline - _elapsed(state)


def _room_for(state: dict, cost: float, reserve: float = FINISH_RESERVE) -> bool:
    """闸门：剩余时间是否够走完这个可选步骤，并留出收尾时间。

    只影响「跳不跳过」：跳过是少写几个模块、少修一轮，运行继续；它不是失败，也不受节点超时影响。
    """
    return _remaining(state) >= cost + reserve


def _sig_info(signature) -> tuple[str, str, int | None] | None:
    """`def f(a, b) -> X` / `class C(Base)` → ("def"|"class", 名字, 参数个数或 None)。"""
    text = str(signature or "").strip().rstrip(":").strip()
    if not text:
        return None
    try:
        tree = ast.parse(text + ": ...")
    except SyntaxError:
        return None
    if len(tree.body) != 1:
        return None
    node = tree.body[0]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return "def", node.name, _param_count(node.args)
    if isinstance(node, ast.ClassDef):
        return "class", node.name, None
    return None


def _param_count(node: ast.arguments) -> int:
    return len(node.posonlyargs) + len(node.args) + len(node.kwonlyargs)


def _safe_rel(rel: str) -> bool:
    """与评测一致：相对路径、不含 ..、以 .py 结尾、不含冒号。"""
    text = str(rel or "")
    path = PurePosixPath(text.replace("\\", "/"))
    return bool(text) and not path.is_absolute() and ".." not in path.parts and path.suffix == ".py" and ":" not in text


# --------------------------------------------------------------------------- 设计与布局


def _load_manifest(state: dict) -> dict:
    """读本次运行的 design/manifest.json；读不到就用内存里的架构与计划兜底。"""
    manifest: dict = {}
    path = Path(state["run_dir"]) / "design" / "manifest.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            manifest = data
    except (OSError, ValueError):
        manifest = {}

    modules = [m for m in manifest.get("modules") or []
               if isinstance(m, dict) and m.get("name") and m.get("path")]
    interfaces = [i for i in manifest.get("interfaces") or []
                  if isinstance(i, dict) and i.get("module") and i.get("signature")]
    plan = [t for t in manifest.get("plan") or [] if isinstance(t, dict) and t.get("module")]
    dependencies = manifest.get("dependencies") if isinstance(manifest.get("dependencies"), list) else []

    arch = state.get("arch") if isinstance(state.get("arch"), dict) else {}
    if not modules and arch:
        modules = [m for m in arch.get("modules") or []
                   if isinstance(m, dict) and m.get("name") and m.get("path")]
        interfaces = [i for i in arch.get("interfaces") or []
                      if isinstance(i, dict) and i.get("module") and i.get("signature")]
        dependencies = arch.get("dependencies") if isinstance(arch.get("dependencies"), list) else []
        plan = []
    if not plan and modules:
        plan = _synthesize_plan(modules, dependencies)

    return {
        "modules": [{"name": str(m["name"]),
                     "path": str(m["path"]).replace("\\", "/"),
                     "responsibility": str(m.get("responsibility") or "")} for m in modules],
        "interfaces": [{"module": str(i["module"]), "signature": str(i["signature"])} for i in interfaces],
        "dependencies": [d for d in dependencies if isinstance(d, dict) and d.get("from") and d.get("to")],
        "trace": [t for t in manifest.get("trace") or [] if isinstance(t, dict)],
        "plan": plan,
    }


def _synthesize_plan(modules: list[dict], dependencies: list[dict]) -> list[dict]:
    """manifest 没有 plan 时，按模块依赖的拓扑序补一份（被依赖的先写）。"""
    names = [m["name"] for m in modules]
    deps: dict[str, list[str]] = {name: [] for name in names}
    for dep in dependencies:
        src, dst = str(dep.get("from")), str(dep.get("to"))
        if src in deps and dst in deps and src != dst:
            deps[src].append(dst)
    ordered: list[str] = []
    seen: set[str] = set()

    def visit(name: str) -> None:
        if name in seen:
            return
        seen.add(name)
        for dep in deps.get(name, []):
            visit(dep)
        ordered.append(name)

    for name in names:
        visit(name)
    return [{"id": f"T{index}", "module": name, "frs": [], "depends_on": []}
            for index, name in enumerate(ordered, 1)]


def _layout(manifest: dict) -> dict:
    """从模块路径推导包目录、根目录模块、入口与运行命令（不针对任何具体需求写死）。"""
    modules = manifest.get("modules") or []
    paths = [m["path"] for m in modules]
    tops = {p.split("/")[0] for p in paths if "/" in p}
    root_mods = [p for p in paths if "/" not in p]
    packages = sorted(t for t in tops if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", t))
    package = packages[0] if len(packages) == 1 else None

    entry_module = None
    for item in manifest.get("interfaces") or []:
        info = _sig_info(item.get("signature"))
        if info and info[0] == "def" and info[1] in ("main", "run"):
            entry_module = str(item.get("module"))
            break
    if entry_module is None:
        for module in modules:
            stem = Path(module["path"]).stem
            if "cli" in module["name"] or stem in ("cli", "__main__"):
                entry_module = module["name"]
                break
    if entry_module is None and manifest.get("plan"):
        entry_module = str(manifest["plan"][-1]["module"])

    by_name = {m["name"]: m["path"] for m in modules}
    entry_path = by_name.get(entry_module or "", "")
    entry_top = entry_path.split("/")[0] if "/" in entry_path else ""
    if entry_top and entry_top in packages:
        # 入口在包里：-m 目标用点路径（如 lib.cli / ts.cli）；入口是包的 __main__ 时用包名
        stem = Path(entry_path).stem
        entry = entry_top if stem == "__main__" else f"{entry_top}.{stem}"
    elif entry_path:
        entry = Path(entry_path).stem
    else:
        entry = package or (Path(root_mods[0]).stem if root_mods else "")

    return {
        "package": package,
        "packages": packages,
        "py_modules": [Path(p).stem for p in root_mods],
        "entry_module": entry_module,
        "entry_path": entry_path,
        "entry": entry,
        "install": [["python", "-m", "pip", "install", "-e", "."]],
        "run": ["python", "-m", entry] if entry else ["python", "-m", "app"],
    }


def _run_spec(layout: dict) -> dict:
    return {"install": [list(cmd) for cmd in layout.get("install") or []],
            "run": list(layout.get("run") or [])}


def _load_run_spec(repo: Path) -> tuple[dict | None, str]:
    path = repo / "ldsdt-run.json"
    if not path.is_file():
        return None, "缺少 ldsdt-run.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"ldsdt-run.json 不是合法 JSON：{exc}"
    install, run = data.get("install", []), data.get("run")
    if not (isinstance(install, list) and all(isinstance(c, list) and c and all(isinstance(a, str) for a in c) for c in install)):
        return None, "install 必须是「参数数组」的数组"
    if not (isinstance(run, list) and run and all(isinstance(a, str) for a in run)):
        return None, "run 必须是非空的参数数组"
    return {"install": install, "run": run}, ""


def _layout_lines(manifest: dict, layout: dict) -> str:
    lines = [f"- 目标仓库根目录：{layout.get('repo') or ''}（所有写入都必须在这个目录下）"]
    packages = list(layout.get("packages") or [])
    if not packages and layout.get("package"):
        packages = [layout["package"]]
    if packages:
        need = "、".join(f"{name}/__init__.py" for name in packages)
        entry = str(layout.get("entry") or "")
        if entry in packages:
            need += f"，以及 {entry}/__main__.py"
        lines.append(
            f"- 包目录：{'、'.join(name + '/' for name in packages)}，"
            f"用 `python -m {entry}` 启动，需要 {need}；pyproject 的 packages 必须包含 "
            + "、".join(repr(name) for name in packages))
    if layout.get("py_modules"):
        lines.append("- 根目录模块：" + "、".join(f"{name}.py" for name in layout["py_modules"]))
    lines.append(f"- 运行命令：{layout.get('run')}")
    lines.append("- 模块与路径：")
    for module in manifest.get("modules") or []:
        lines.append(f"    {module['name']} → {module['path']}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- 接口与规约素材


def _interfaces_of(manifest: dict) -> dict[str, tuple[str, str, int | None]]:
    out: dict[str, tuple[str, str, int | None]] = {}
    for item in manifest.get("interfaces") or []:
        info = _sig_info(item.get("signature"))
        module = str(item.get("module") or "")
        if info is None or not module:
            continue
        out[f"{module}.{info[1]}"] = (module, info[0], info[2])
    return out


def _module_signatures(manifest: dict, module: str) -> list[str]:
    return [str(item["signature"]) for item in manifest.get("interfaces") or []
            if str(item.get("module")) == module and _sig_info(item.get("signature"))]


def _module_block(manifest: dict, module: str) -> str:
    item = next((m for m in manifest.get("modules") or [] if m["name"] == module), {})
    lines = [f"- 模块 {module}（{item.get('path', '')}）：{item.get('responsibility', '')}"]
    for signature in _module_signatures(manifest, module):
        lines.append(f"    {signature}")
    return "\n".join(lines)


def _dependency_block(manifest: dict, module: str) -> str:
    names = {m["name"] for m in manifest.get("modules") or []}
    targets = [str(dep.get("to")) for dep in manifest.get("dependencies") or []
               if str(dep.get("from")) == module and str(dep.get("to")) in names]
    if not targets:
        return "（没有声明依赖，可以只用标准库）"
    return "\n".join(_module_block(manifest, target) for target in targets)


def _done_block(manifest: dict, done: list[str]) -> str:
    if not done:
        return "（还没有写完的模块）"
    return "\n".join(_module_block(manifest, name) for name in done)


def _spec_slice(state: dict, frs: list[str]) -> str:
    entries = dict(state.get("entries") or {})
    lines: list[str] = []
    for fr in frs:
        entry = entries.get(fr)
        if not isinstance(entry, dict):
            continue
        lines.append(f"- {fr}：{entry.get('notes') or ''}")
        if entry.get("commands"):
            lines.append("  命令：" + "；".join(str(item) for item in entry["commands"]))
        for check in entry.get("checks") or []:
            if isinstance(check, dict):
                when = f"，触发条件：{check['when']}" if check.get("when") else ""
                lines.append(f"  错误：{check.get('message')}（退出码 {check.get('exit')}{when}）")
        if entry.get("output"):
            lines.append("  输出：" + "；".join(str(item) for item in entry["output"]))
    return "\n".join(lines) if lines else "（没有对应的规约条目，按模块职责与设计说明实现）"


def _load_entries(run_dir: Path) -> tuple[dict, list]:
    """读 spec/index.json 与 spec/fr/*.yml，得到 FR → 规约条目 与需求分析的假设。"""
    spec = run_dir / "spec"
    try:
        index = json.loads((spec / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {}
    if not isinstance(index, dict):
        index = {}

    files: list[Path] = []
    for item in index.get("items") or []:
        if not isinstance(item, dict):
            continue
        for rel in item.get("files") or []:
            path = run_dir / str(rel)
            if path.is_file() and path not in files:
                files.append(path)
    fr_dir = spec / "fr"
    if fr_dir.is_dir():
        files += [path for path in sorted(fr_dir.glob("*.yml")) if path not in files]

    entries: dict[str, dict] = {}
    for path in files:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError, ValueError):
            continue
        for item in (data.get("frs") if isinstance(data, dict) else None) or []:
            if isinstance(item, dict) and item.get("fr"):
                entries.setdefault(str(item["fr"]), item)
    assumptions = [item for item in index.get("assumptions") or [] if isinstance(item, dict)]
    return entries, assumptions


def _assumption_block(state: dict, module: str) -> str:
    """需求分析时为这个模块的功能需求定下的假设。"""
    frs = set(_task_frs(state, module))
    items = [item for item in state.get("assumptions") or [] if isinstance(item, dict)
             and (not frs or frs & {str(rel) for rel in item.get("related") or []})]
    if not items:
        return ""
    return "需求分析时定下的假设（必须遵守）：\n" + "\n".join(
        f"- {item.get('id')}：{item.get('text')}" for item in items)


def _output_block(state: dict) -> str:
    """每条命令成功时该打印的行（逐字来自规约条目）。"""
    lines = []
    for fr, entry in (state.get("entries") or {}).items():
        if not isinstance(entry, dict):
            continue
        outputs = [str(item) for item in entry.get("output") or []]
        commands = [str(item) for item in entry.get("commands") or []]
        if outputs and commands:
            lines.append(f"- {fr}：{'；'.join(commands)} → 输出：" + "；".join(outputs))
    return "\n".join(lines) or "（规约里没有输出行）"


def _module_output_block(state: dict, module: str) -> str:
    """本模块被哪些命令调用、成功时该输出什么：输出行要由函数返回，入口负责打印。"""
    manifest = state.get("impl_manifest") or {}
    commands = [item for item in _interface_json(state).get("commands") or [] if isinstance(item, dict)]
    owners = _command_owners(manifest)
    entries = state.get("entries") or {}
    lines: list[str] = []
    for command in commands:
        if module not in (owners.get(str(command.get("name") or "").strip()) or []):
            continue
        outputs: list[str] = []
        for fr in command.get("frs") or []:
            entry = entries.get(str(fr))
            if isinstance(entry, dict):
                outputs.extend(str(item) for item in entry.get("output") or [])
        if outputs:
            lines.append(f"- `{command.get('name')}` 成功时输出：" + "；".join(outputs))
    if not lines:
        return ""
    return ("下面这些命令会调用本模块的函数，成功时的输出必须由函数**返回**（list[str] 或 str），"
            "入口负责逐行打印：\n" + "\n".join(lines))


def _rules_block(state: dict) -> str:
    rules = [rule for rule in ((state.get("plan") or {}).get("rules") or []) if isinstance(rule, dict)]
    if not rules:
        rules = [rule for rule in _load_rules(Path(state["run_dir"])) if isinstance(rule, dict)]
    if not rules:
        return "（需求里没有可抽取的全局规则）"
    lines = []
    for rule in rules:
        line = f"- {rule.get('id')}：{rule.get('text')}"
        for error in rule.get("errors") or []:
            if isinstance(error, dict) and error.get("message"):
                line += f"（{error['message']}，退出码 {error.get('exit')}）"
        lines.append(line)
    return "\n".join(lines)


def _load_rules(run_dir: Path) -> list:
    """spec/rules.yml 里的全局规则（state 里没有时兜底）。"""
    path = run_dir / "spec" / "rules.yml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError, ValueError):
        return []
    return list(data.get("rules") or []) if isinstance(data, dict) else []


def _readme(state: dict) -> str:
    path = Path(state["run_dir"]) / "design" / "README.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        text = str((state.get("arch") or {}).get("readme") or "")
    return text.strip()[:6000] or "（设计没有写说明）"


def _interface_json(state: dict) -> dict:
    path = Path(state["run_dir"]) / "spec" / "interface.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _command_block(state: dict) -> str:
    commands = [c for c in _interface_json(state).get("commands") or [] if isinstance(c, dict)]
    if not commands:
        return "（接口目录里没有命令）"
    lines = []
    for command in commands:
        args = "、".join(str(arg) for arg in command.get("args") or []) or "无"
        options = "、".join(str(option) for option in command.get("options") or []) or "无"
        lines.append(f"- {command.get('name')}（位置参数：{args}；选项：{options}）")
    return "\n".join(lines)


def _error_block(state: dict) -> str:
    errors = [e for e in _interface_json(state).get("errors") or [] if isinstance(e, dict)]
    if not errors:
        return "（接口目录里没有错误）"
    return "\n".join(
        f"- {e.get('command') or '*'}：{e.get('message')}（退出码 {e.get('exit')}）"
        for e in errors[:40]
    )


def _command_owners(manifest: dict) -> dict[str, list[str]]:
    """命令 → 负责它的模块。只读 manifest 的 trace 与 interfaces，不推导任何代码。"""
    owner: dict[str, str] = {}
    for item in manifest.get("interfaces") or []:
        info = _sig_info(item.get("signature"))
        if info:
            owner[f"{item.get('module')}.{info[1]}"] = str(item.get("module"))
    owners: dict[str, list[str]] = {}
    for item in manifest.get("trace") or []:
        command = str(item.get("command") or "").strip()
        if not command:
            continue
        modules = [owner[ref] for ref in item.get("interfaces") or [] if ref in owner]
        if modules:
            owners[command] = list(dict.fromkeys(modules))
    return owners


def _step_command(run: list[str], known: list[str]) -> str:
    """场景的一步 → 它调用的命令名（在接口目录里找最长的前缀匹配）。"""
    tokens = [str(token) for token in run or []]
    if not tokens or tokens[0].startswith("-"):
        return ""  # 直接给程序加 --help 这类参数，不涉及具体命令
    for size in range(min(3, len(tokens)), 0, -1):
        name = " ".join(tokens[:size])
        if name in known:
            return name
    return tokens[0] if tokens else ""


def _entry_block(state: dict) -> str:
    """入口任务专属的上下文：命令清单、每条命令追溯到的接口、错误与输出原文。"""
    manifest = state.get("impl_manifest") or {}
    owners = _command_owners(manifest)
    commands = [c for c in _interface_json(state).get("commands") or [] if isinstance(c, dict)]
    paths = _manifest_paths(manifest)
    lines = ["设计里每条命令追溯到哪些接口（按 design/manifest.json 的 trace）："]
    for command in commands:
        name = str(command.get("name") or "")
        shown = []
        for module in owners.get(name) or []:
            rel = paths.get(module) or ""
            stem = Path(rel).stem if rel else ""
            shown.append(f"{module}（文件 {rel}，导入名 {stem}）" if stem else module)
        lines.append(f"- {name} → " + ("、".join(shown) or "（设计没有追溯）"))
    owners_order: list[str] = []
    for command in commands:
        for module in owners.get(str(command.get("name") or "")) or []:
            if module not in owners_order:
                owners_order.append(module)
    if owners_order:
        lines.append("")
        lines.append("调用这些模块时按签名来（参数个数、顺序、名字必须一致；返回 list[str] 就逐行打印）：")
        for module in owners_order:
            lines.append(_module_block(manifest, module))
    return "\n".join(lines)


def _failed_targets(state: dict, report: dict) -> tuple[list[str], list[str], list[str]]:
    """失败场景涉及的文件与模块（按命令归属推导）以及没能归属的命令。"""
    repo = Path(state["impl_repo"])
    manifest = state.get("impl_manifest") or {}
    paths = _manifest_paths(manifest)
    owners = _command_owners(manifest)
    known = [str(c.get("name") or "") for c in _interface_json(state).get("commands") or []
             if isinstance(c, dict)]
    steps_of = {str(sc["id"]): sc["steps"] for sc in state.get("scenarios") or []}
    files: list[str] = []
    modules: list[str] = []
    unknown: list[str] = []
    for scenario in report.get("scenarios") or []:
        if scenario.get("passed"):
            continue
        for step in steps_of.get(str(scenario.get("id"))) or []:
            command = _step_command(step.get("run") or [], known)
            if not command:
                continue
            for module in owners.get(command) or []:
                if module not in modules:
                    modules.append(module)
                rel = paths.get(module)
                if rel and str(repo / rel) not in files:
                    files.append(str(repo / rel))
    return files, modules, unknown


def _task_frs(state: dict, module: str) -> list[str]:
    for task in (state.get("impl_manifest") or {}).get("plan") or []:
        if str(task.get("module")) == module:
            return [str(fr) for fr in task.get("frs") or []]
    return []


def _module_spec(state: dict, module: str) -> str:
    """本模块的规约切片；设计清单没分配 FR 时退回全部规约，别让写手在没规约的情况下猜。"""
    frs = _task_frs(state, module)
    if frs:
        return _spec_slice(state, frs)
    everything = list((state.get("entries") or {}).keys())
    if not everything:
        return _spec_slice(state, [])
    return ("（设计清单没有给本模块分配 FR，下面是全部规约；只实现与本模块职责相关的条目）\n"
            + _spec_slice(state, everything))


# --------------------------------------------------------------------------- 存根、一致性与审计


def _stub_member(signature: str) -> str:
    """把一行签名变成只有签名、没有逻辑的存根。"""
    text = str(signature).strip().rstrip(":").strip()
    tree = ast.parse(text + ": ...")
    node = tree.body[0]
    node.decorator_list = []
    if isinstance(node, ast.ClassDef):
        node.keywords = []
        node.body = [ast.Pass()]
    else:
        node.body = [ast.Raise(
            exc=ast.Call(func=ast.Name(id="NotImplementedError", ctx=ast.Load()),
                         args=[ast.Constant(value="待实现")], keywords=[]),
            cause=None,
        )]
    ast.fix_missing_locations(node)
    return ast.unparse(node)


def _stub_module(name: str, signatures: list[str]) -> str:
    parts = [f'"""{name}：模块存根，函数体由智能体填充。"""', "from __future__ import annotations", ""]
    for signature in signatures:
        if _sig_info(signature) is None:
            continue
        parts.append(_stub_member(signature))
        parts.append("")
    return "\n".join(parts)


def _top_defs(path: Path) -> tuple[dict[str, tuple[str, int | None]] | None, str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError) as exc:
        return None, str(exc)
    found: dict[str, tuple[str, int | None]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found[node.name] = ("def", _param_count(node.args))
        elif isinstance(node, ast.ClassDef):
            found[node.name] = ("class", None)
    return found, ""


def _manifest_paths(manifest: dict) -> dict[str, str]:
    return {str(m["name"]): str(m["path"]).replace("\\", "/")
            for m in manifest.get("modules") or [] if m.get("name")}


def _sibling_stems(manifest: dict, module: str) -> set[str]:
    """同一包目录里其他模块的文件名 stem；根目录模块（无包）不需要相对导入，返回空集。"""
    paths = _manifest_paths(manifest)
    folder = PurePosixPath(paths.get(module, "")).parent
    if str(folder) in ("", "."):
        return set()
    return {PurePosixPath(rel).stem for name, rel in paths.items()
            if name != module and PurePosixPath(rel).parent == folder}


def _import_problems(path: Path, rel: str, stems: set[str]) -> list[str]:
    """包内模块把同包兄弟当顶层模块绝对导入：运行时必然 ModuleNotFoundError。"""
    if not stems:
        return []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return []
    problems: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                head = alias.name.split(".", 1)[0]
                if head in stems:
                    problems.append(
                        f"{rel} 第 {node.lineno} 行写了 `import {alias.name}`（绝对导入）："
                        f"同包模块不在 sys.path 上，运行时会 ModuleNotFoundError；"
                        f"改成 `from . import {head}` 或 `from .{head} import ...`")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            head = node.module.split(".", 1)[0]
            if head in stems:
                problems.append(
                    f"{rel} 第 {node.lineno} 行写了 `from {node.module} import ...`（绝对导入）："
                    f"同包模块不在 sys.path 上，运行时会 ModuleNotFoundError；"
                    f"改成 `from . import {head}` 或 `from .{head} import ...`")
    return problems


def _module_problems(repo: Path, manifest: dict, module: str) -> list[str]:
    rel = _manifest_paths(manifest).get(module)
    if not rel or not _safe_rel(rel):
        return [f"模块 {module} 的 path 不可用：{rel!r}"]
    path = repo / rel
    if not path.is_file():
        return [f"模块 {module} 的文件 {rel} 不存在"]
    defs, detail = _top_defs(path)
    if defs is None:
        return [f"{rel} 无法解析：{detail}"]
    problems: list[str] = []
    for ref, (owner, kind, count) in _interfaces_of(manifest).items():
        if owner != module:
            continue
        name = ref.split(".", 1)[1]
        got = defs.get(name)
        if got is None:
            problems.append(f"{rel} 中没有顶层的 {name}")
        elif got[0] != kind or (kind == "def" and got[1] != count):
            problems.append(f"{rel} 中的 {name} 与设计不一致"
                            f"（设计：{kind}，{count} 个参数；实际：{got[0]}，{got[1]} 个参数）")
    problems.extend(_import_problems(path, rel, _sibling_stems(manifest, module)))
    return problems


def _return_annotations(manifest: dict) -> dict[str, str]:
    """接口名 → 声明的返回类型文本（只收有返回注解的函数）。"""
    out: dict[str, str] = {}
    for item in manifest.get("interfaces") or []:
        signature = str(item.get("signature") or "").strip().rstrip(":").strip()
        if not signature:
            continue
        try:
            tree = ast.parse(signature + ": ...")
        except SyntaxError:
            continue
        node = tree.body[0]
        if isinstance(node, ast.FunctionDef) and node.returns is not None:
            out[node.name] = ast.unparse(node.returns)
    return out


def _discarded_results(repo: Path, manifest: dict, rel: str) -> list[str]:
    """入口里把有返回值的业务函数当成语句调用：结果被丢掉，命令就没有输出。"""
    returns = _return_annotations(manifest)
    if not returns or not (_safe_rel(rel) and (repo / rel).is_file()):
        return []
    try:
        tree = ast.parse((repo / rel).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return []
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        func = node.value.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        annotation = returns.get(name)
        if annotation and annotation != "None":
            problems.append(f"{rel} 调用了 {name} 但没有用返回值"
                            f"（{name} 声明返回 {annotation}，结果要打印到 stdout）")
    return problems


def _conformance(repo: Path, manifest: dict) -> tuple[float, list[str]]:
    """与评测同一套规则：模块文件存在且可解析；接口以相同名字与参数个数定义在顶层。"""
    paths = _manifest_paths(manifest)
    ifaces = _interfaces_of(manifest)
    total = len(paths) + len(ifaces)
    if not total:
        return 1.0, []
    passed = 0
    problems: list[str] = []
    defs: dict[str, dict[str, tuple[str, int | None]]] = {}
    for name, rel in paths.items():
        if not (_safe_rel(rel) and (repo / rel).is_file()):
            problems.append(f"模块 {name} 的文件 {rel} 不存在")
            continue
        found, detail = _top_defs(repo / rel)
        if found is None:
            problems.append(f"{rel} 无法解析：{detail}")
            continue
        passed += 1
        defs[name] = found
    for ref, (owner, kind, count) in ifaces.items():
        name = ref.split(".", 1)[1]
        got = defs.get(owner, {}).get(name)
        if got is None:
            problems.append(f"{paths.get(owner, owner)} 中没有顶层的 {name}")
        elif got[0] != kind or (kind == "def" and got[1] != count):
            problems.append(f"{paths.get(owner, owner)} 中的 {name} 与设计不一致"
                            f"（设计：{kind}，{count} 个参数；实际：{got[0]}，{got[1]} 个参数）")
        else:
            passed += 1
    return passed / total, problems


def _hashes(repo: Path, manifest: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for rel in _manifest_paths(manifest).values():
        try:
            out[rel] = hashlib.sha1((repo / rel).read_bytes()).hexdigest()
        except OSError:
            out[rel] = ""
    return out


# --------------------------------------------------------------------------- 验收场景


def parse_scenarios(requirement: str) -> list[dict]:
    """需求文档「验收场景」一节的 YAML 代码块 → 场景列表。"""
    text = requirement or ""
    match = ACCEPT_HEADING_RE.search(text)
    section = text[match.end():] if match else text
    nxt = NEXT_H1_RE.search(section)
    if nxt:
        section = section[:nxt.start()]

    items: list = []
    for raw in FENCE_RE.findall(section):
        try:
            data = yaml.safe_load(raw)
        except (yaml.YAMLError, ValueError):
            continue
        if isinstance(data, list):
            items.extend(data)
    if not items:
        for raw in FENCE_RE.findall(text):
            try:
                data = yaml.safe_load(raw)
            except (yaml.YAMLError, ValueError):
                continue
            if isinstance(data, list) and any(isinstance(x, dict) and x.get("steps") for x in data):
                items.extend(data)
    return _scenario_items(items)


def _scenario_items(items: list) -> list[dict]:
    scenarios: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        steps = item.get("steps")
        if not isinstance(steps, list) or not steps:
            continue
        files = item.get("files") if isinstance(item.get("files"), dict) else {}
        norm_steps = []
        for step in steps:
            if not isinstance(step, dict):
                continue
            run = [str(arg) for arg in step.get("run") or []]
            expect = step.get("expect") if isinstance(step.get("expect"), dict) else {}
            if run:
                norm_steps.append({"run": run, "expect": expect})
        if not norm_steps:
            continue
        scenarios.append({
            "id": str(item.get("id") or f"AS-{len(scenarios) + 1:03d}"),
            "files": {str(name): str(content) for name, content in files.items()},
            "steps": norm_steps,
        })
    return scenarios


def _normalize_output(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"))


def _check_step(expect: dict, code: int, out: str, err: str) -> list[str]:
    failures: list[str] = []
    if "exit" in expect:
        want = expect["exit"]
        if want == "nonzero":
            if code == 0:
                failures.append("期望非 0 退出码，实际为 0")
        else:
            try:
                want_int = int(want)
            except (TypeError, ValueError):
                want_int = None
            if want_int is not None and code != want_int:
                failures.append(f"期望退出码 {want_int}，实际 {code}")
    for text in expect.get("stdout_contains") or []:
        if str(text) not in out:
            failures.append(f"stdout 缺少 {text!r}")
    for text in expect.get("stdout_not_contains") or []:
        if str(text) in out:
            failures.append(f"stdout 不应包含 {text!r}")
    if "stdout_regex" in expect:
        try:
            if not re.search(str(expect["stdout_regex"]), out, re.M):
                failures.append(f"stdout 不匹配 /{expect['stdout_regex']}/")
        except re.error:
            pass
    if expect.get("stderr_nonempty") and not err.strip():
        failures.append("期望 stderr 非空")
    for text in expect.get("stderr_contains") or []:
        if str(text) not in err:
            failures.append(f"stderr 缺少 {text!r}")
    return failures


# --------------------------------------------------------------------------- 虚拟环境与运行


def _venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _env(venv: Path) -> dict:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["VIRTUAL_ENV"] = str(venv)
    env["PATH"] = str(_venv_python(venv).parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["NO_COLOR"] = "1"
    return env


def _resolve(venv: Path, argv: list[str]) -> list[str]:
    head = argv[0]
    if head in ("python", "python3", "py"):
        return [str(_venv_python(venv)), *argv[1:]]
    candidate = _venv_python(venv).parent / (head + (".exe" if os.name == "nt" else ""))
    return [str(candidate), *argv[1:]] if candidate.exists() else list(argv)


def _call(venv: Path, argv: list[str], cwd: Path, timeout: int) -> tuple[int, str, str]:
    try:
        result = subprocess.run(_resolve(venv, argv), cwd=cwd, env=_env(venv),
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return -1, "", f"超时（{timeout} 秒）"
    except OSError as exc:
        return -1, "", f"无法启动：{exc}"
    decode = lambda raw: _normalize_output(raw.decode("utf-8", errors="replace"))
    return result.returncode, decode(result.stdout), decode(result.stderr)


def _install_env(tmp: Path, repo: Path, spec: dict) -> tuple[Path | None, Path | None, str]:
    """把 repo/ 复制到临时目录，建立干净 venv 并按 install 安装；返回 (venv, 副本, 问题)。"""
    copy = tmp / "repo"
    try:
        shutil.copytree(repo, copy, ignore=IGNORED_COPY)
    except OSError as exc:
        return None, None, f"复制仓库失败：{exc}"
    venv = tmp / "venv"
    uv = shutil.which("uv")
    cmd = [uv, "venv", "--seed", "--python", "3.12", str(venv)] if uv else [sys.executable, "-m", "venv", str(venv)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=VENV_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, None, f"创建虚拟环境失败：{exc}"
    if result.returncode != 0:
        return None, None, "创建虚拟环境失败：" + (result.stderr or result.stdout)[-500:]
    for argv in spec.get("install") or []:
        code, out, err = _call(venv, list(argv), copy, INSTALL_TIMEOUT)
        if code != 0:
            return None, copy, f"{argv} 退出码 {code}：" + (err or out)[-800:]
    return venv, copy, ""


def _quick_install(repo: Path, spec: dict) -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="ldsdt-impl-") as tmp:
        venv, _, detail = _install_env(Path(tmp), repo, spec)
        return venv is not None, detail


def _quick_help(repo: Path, layout: dict) -> tuple[bool, str]:
    spec = _run_spec(layout)
    with tempfile.TemporaryDirectory(prefix="ldsdt-impl-") as tmp:
        venv, _, detail = _install_env(Path(tmp), repo, spec)
        if venv is None:
            return False, "安装失败：" + detail
        work = Path(tmp) / "work"
        work.mkdir()
        code, out, err = _call(venv, [*spec["run"], "--help"], work, HELP_TIMEOUT)
        if code != 0 or not out.strip():
            return False, f"退出码 {code}；stdout：{out[-200:]!r}；stderr：{err[-300:]!r}"
        return True, ""


def _accept(repo: Path, layout: dict, scenarios: list[dict]) -> dict:
    """按评测方式安装并运行全部场景，返回报告。"""
    spec = _run_spec(layout)
    readme = repo / "README.md"
    report: dict = {
        "contract_ok": True,
        "readme_ok": readme.is_file() and readme.stat().st_size > 0,
        "install_ok": False,
        "help_ok": False,
        "pass_rate": 0.0,
        "scenarios": [{"id": sc["id"], "passed": False, "failures": ["未能安装"]} for sc in scenarios],
    }
    loaded, detail = _load_run_spec(repo)
    if loaded is None:
        report["contract_ok"] = False
        report["install_detail"] = detail
        return report
    spec = {"install": loaded["install"], "run": loaded["run"]}

    with tempfile.TemporaryDirectory(prefix="ldsdt-impl-") as tmp:
        venv, _, detail = _install_env(Path(tmp), repo, spec)
        if venv is None:
            report["install_detail"] = detail
            return report
        report["install_ok"] = True

        work = Path(tmp) / "help"
        work.mkdir()
        code, out, err = _call(venv, [*spec["run"], "--help"], work, HELP_TIMEOUT)
        report["help_ok"] = code == 0 and bool(out.strip())
        if not report["help_ok"]:
            report["help_detail"] = f"退出码 {code}；stdout：{out[-200:]!r}；stderr：{err[-300:]!r}"

        results = []
        passed = 0
        for scenario in scenarios:
            sc_work = Path(tempfile.mkdtemp(prefix="sc-", dir=tmp))
            for name, content in scenario["files"].items():
                target = sc_work / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8", newline="\n")
            failures: list[str] = []
            for index, step in enumerate(scenario["steps"], 1):
                code, out, err = _call(venv, [*spec["run"], *step["run"]], sc_work, STEP_TIMEOUT)
                step_failures = _check_step(step["expect"], code, out, err)
                if step_failures:
                    failures.extend(f"第 {index} 步 {step['run']}：{msg}" for msg in step_failures)
                    failures.append(f"实际退出码 {code}；实际 stdout：{out.strip()[-400:]!r}")
                    if err.strip():
                        failures.append("stderr 末尾：" + err.strip()[-300:])
                    break
            if not failures:
                passed += 1
            results.append({"id": scenario["id"], "passed": not failures, "failures": failures})

        report["scenarios"] = results
        report["pass_rate"] = round(passed / len(scenarios), 4) if scenarios else 0.0
    return report


# --------------------------------------------------------------------------- 提示词


SCAFFOLD_INSTRUCTIONS = """你在为目标仓库搭脚手架。目标仓库是一个只用 Python 3.12 标准库的命令行程序，
别人 clone 下来照 README 就能安装和使用。

只写下面这些文件（都在目标仓库根目录下）：
- pyproject.toml：项目名用需求编号（小写，只用字母、数字与连字符）；requires-python ">=3.12"；
  构建后端 setuptools.build_meta；用 [tool.setuptools] 的 packages 声明包目录、
  py-modules 声明根目录下的模块；不要声明任何第三方依赖。
- README.md：说明怎样安装（python -m pip install -e .）、怎样运行、数据文件放在当前工作目录、
  退出码的含义。使用者是普通用户。
- 包目录下的 __init__.py。运行命令是 `python -m <包>.<模块>` 时不需要 __main__.py；
  只有运行命令是 `python -m <包名>` 时，才写一个最小的 __main__.py 转调入口模块的 main。
  如果入口是根目录模块，在该模块末尾写 if __name__ == "__main__": raise SystemExit(main())。
- ldsdt-run.json：告诉评测工具怎样安装、怎样运行，内容就是消息里给出的那份 JSON，逐字照抄。

路径与运行命令都已在消息里，不要再列目录或读其他文件，直接写。
不要创建 .git、.venv、tests 或其他多余文件；不要运行任何命令。
写完后回复一两句话说明写了什么。"""


WRITER_INSTRUCTIONS = """你在实现目标仓库里的一个模块。文件已经存在，它的当前内容附在本消息末尾，
里面是按设计生成的存根（函数体是 raise NotImplementedError）。

- 只改这一个文件；可以新增私有函数、模块级常量与 import（只用标准库）；不要动其他文件。
  其他模块正在被别的智能体同时修改，你写它们会互相覆盖。
- 顶层函数与类的名字、参数个数必须与给定签名完全一致（参数个数包括仅限位置、仅限关键字与有默认值的参数），
  不要改名、不要加删参数。
- 行为以给到的规约条目为准：命令模板、错误原文与退出码、输出行逐字照抄；检查顺序按条目顺序。
- 数据文件读写当前工作目录下的相对路径（用 pathlib），encoding="utf-8"；不要读标准输入、
  不要输出颜色或进度条、不要调用系统命令。
- 业务模块不要自己打印成功输出或退出进程：把结果返回给命令行入口统一输出，错误按设计抛出异常。
- 第一个参数 db 是入口传进来的 dict（第一次运行时是空 dict）：读写前用 db.setdefault(键, {}) 之类初始化，
  不要假设顶层键已经存在。
- 异常类按设计的错误与退出码映射设置退出码属性（exit_code 或 code），消息不要带 `error: ` 前缀；
  入口会把消息加上 `error: ` 写到 stderr 并用这个属性当退出码。
- 导入同包的其他模块一律用相对导入：`from . import store`、`from .store import load`。
  不要写 `import store` 或 `from store import ...`：包内模块不在 sys.path 上，
  一导入就 ModuleNotFoundError，入口与全部命令一起失效。
- 实现要紧凑：只写规约要求的行为，整个文件通常不超过 150 行；不要加多余的命令、注释性说明或防御性代码。

写法：文件内容已经在下面，不要再调用 read_file，也不要用 edit_file 分次改；
用一次 write_file 把整个文件写完，然后回复一两句话说明这个文件实现了什么（不要在回复里重复代码）。"""


ANTI_DRIFT = """写之前不要推演：签名、命令模板、错误原文、输出行都已经在上面给全了，
不需要重新推导规则、不需要权衡方案、不需要在回复里解释设计。想清楚要写哪些行，直接写文件。
"""


ENTRY_ADDENDUM = """这个模块是命令行入口，额外要求：
- 它负责 argparse 的解析、把参数转成正确类型、按命令调用业务模块的函数、把函数返回的行逐行打印到 stdout。
- 业务模块的函数返回 list[str]（或 str）就是这一行的输出原文；不要自己重新格式化数字、补齐空格或改写文案。
- 捕获设计里约定的异常基类，把异常消息加上 `error: ` 写到 stderr，用它携带的退出码返回；出错时 stdout 不输出任何东西。
- 参数非法、命令未知等使用 argparse 自身的报错（退出码 2）；业务校验交给业务模块。
- 每个命令的参数顺序、选项名必须与上面的命令清单逐字一致；调用的函数必须来自上面「命令 → 模块」的映射。
- 调用业务函数时参数个数、顺序与默认值必须与上面的签名逐字一致（存储层通常要传 db 与文件路径，
  例如 `store.load(path)`；少传一个参数就是 TypeError，所有命令一起崩）。26 条命令都要在分派里出现一次，
  宁可共用一个小函数，也不要漏掉任何一条。
- 导入业务模块时用文件名 stem 作为导入名（例如 `from . import import_export`），不要用设计里的模块名：
  设计可能把模块叫 `import-export`，而文件名是 `import_export.py`，导入名只能是 `import_export`。
  写错导入名会让整个入口 ImportError，所有命令一起失效。
- 分派写成分派表：一个字典把「子命令 → 处理函数」放进去，主函数只做「解析 → 查表 → 调用 → 打印 → 捕获异常」，
  不要为每条命令单独写 if/elif 分支，也不要重复写打印与异常处理代码。命令有十几条时，
  查表写法文件更短、更快写完，也更容易和 argparse 的属性名对齐。
- 查表用的键来自解析结果里那些 dest 的**值**：写 `args.command`、`args.subcommand`，
  不要遍历 `vars(args)` 的**键名**（键名永远是 `command`、`subcommand` 这些字面量，查表必然全部落空，
  所有命令都会变成「未知命令」）。分派表的键必须与命令清单里的命令路径逐字一致，如 `("item", "add")`。
- 这个文件会被 `python -m ...` 直接运行：文件末尾必须有
  `if __name__ == "__main__": raise SystemExit(main())`。
  少了这段，`python -m` 只导入模块、什么都不输出，所有场景都会失败。
"""


INTEGRATE_INSTRUCTIONS = """你在做集成：把所有命令接到业务模块，并保证仓库能安装、能启动。

- 主要改入口文件与包入口 __main__.py，也可以小幅调整业务模块里与调用方式相关的地方；
  但设计里声明的函数名与参数个数不能变（评测会逐条核对）。
- 每个命令都要真正调用对应函数；错误统一捕获并映射退出码；stdout 输出逐字符合规约。
- 业务函数返回 list[str] 或 str 时，必须把结果逐行打印到 stdout（返回 None 的函数没有输出）；
  丢掉返回值是最常见的「命令没有输出」原因。
- 入口只做参数解析、分派与错误映射：不要在入口里实现业务逻辑或格式校验，缺的补在业务模块里。
- 运行命令是 `python -m <模块>` 时，入口文件末尾要有 if __name__ == "__main__": raise SystemExit(main())。
- --help 输出用法、退出码 0；未知命令、缺少参数、多余参数、非法选项输出用法到 stderr、退出码 2。
- 所有模块都要能被导入：导入用包名或相对导入，不要依赖当前工作目录。
- 不要为通过场景写特判，要按需求实现通用逻辑。

骨架（parser、子命令与错误映射）已经在入口文件里，保留它，只补分派。
签名、命令清单、错误清单与设计说明都在消息里：不要列目录、不要通读全部模块，只读入口文件与要改的模块。
完成后不要运行命令，回复一两句话说明改了什么。"""

# --------------------------------------------------------------------------- 节点：setup


def impl_setup(value: WorkflowValue) -> WorkflowValue:
    """建立 repo/、推导包结构与运行命令、排出模块任务队列。"""
    state = dict(value.data or {})
    run_dir = Path(state["run_dir"]).resolve()
    repo = run_dir / "repo"
    impl_dir = run_dir / "impl"
    impl_dir.mkdir(parents=True, exist_ok=True)

    backup = impl_dir / "previous-repo"
    if repo.exists() and any(repo.iterdir()):
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        shutil.move(str(repo), str(backup))
    if (impl_dir / "best").exists():
        shutil.rmtree(impl_dir / "best", ignore_errors=True)
    repo.mkdir(parents=True, exist_ok=True)

    notes = list(state.get("impl_notes") or [])
    if (repo / ".git").exists():
        shutil.move(str(repo / ".git"), str(impl_dir / "git-backup"))
        notes.append("repo/ 里有 .git，已移到 impl/git-backup；否则提交时会漏掉整个目录。")

    manifest = _load_manifest(state)
    layout = _layout(manifest)
    layout["repo"] = str(repo)
    entries, assumptions = _load_entries(run_dir)
    state.update({
        "entries": entries,
        "assumptions": assumptions,
        "impl_repo": str(repo),
        "impl_manifest": manifest,
        "impl_layout": layout,
        "impl_feedback": {},
        "impl_pre_hashes": {},
        "impl_done_modules": [],
        "impl_unfinished": [],
        "impl_pending": [],
        "impl_tries": {},
        "impl_batch": [],
        "impl_batch_names": [],
        "impl_batch_replies": {},
        "impl_best_score": [-1.0, -1.0],
        "impl_last_score": None,
        "impl_report": {},
        "impl_repair_round": 0,
        "impl_repair_done": False,
        "impl_repair_notes": [],
        "impl_notes": notes,
        "impl_skip": not manifest["modules"],
        "impl_done": False,
        "scaffold_ok": False,
        "integrate_ok": False,
    })
    if state["impl_skip"]:
        return WorkflowValue(text="设计里没有可用的模块，跳过实现模块。", data=state)

    modules = {m["name"]: m for m in manifest["modules"]}
    entry_module = str(layout.get("entry_module") or "")
    # 入口模块排在最前面：它只依赖签名，而签名在存根落盘时就固定了，
    # 所以它可以和第一批业务模块同时写，不必卡在关键路径末端。
    queue = [str(task["module"]) for task in manifest["plan"]
             if str(task.get("module")) in modules]
    queue += [name for name in modules if name not in queue]
    queue = list(dict.fromkeys(queue))
    # 入口与 parser 是每个场景都要过的一层：写了 parser 才能分派、才能跑场景自检，
    # 所以把 build_parser 所在的模块挨着入口提前，别让它排到闸门要跳过的那一批。
    parser_module = ""
    for item in manifest.get("interfaces") or []:
        info = _sig_info(item.get("signature"))
        module = str(item.get("module") or "")
        if info and info[1] == "build_parser" and module and module != entry_module:
            parser_module = module
            break
    for name in (parser_module, entry_module):
        if name in queue:
            queue.remove(name)
    head = [name for name in (entry_module, parser_module) if name in modules]
    queue = head + queue
    state["impl_queue"] = queue
    state["impl_pending"] = list(queue)
    state["impl_smoke"] = {}
    state["impl_reopened"] = []
    state["impl_spec_gaps"] = []
    state["scenarios"] = parse_scenarios(str(state.get("requirement") or ""))
    state["impl_entry_module"] = entry_module
    return WorkflowValue(
        text=f"实现模块启动：{len(queue)} 个模块，入口模块 {entry_module or '未指定'}（{layout['run']}）排在最前。",
        data=state)


# --------------------------------------------------------------------------- 节点：脚手架


def _scaffold_problems(repo: Path, layout: dict) -> list[str]:
    problems: list[str] = []
    readme = repo / "README.md"
    if not readme.is_file() or readme.stat().st_size == 0:
        problems.append("缺少 README.md 或内容为空")

    pyproject = repo / "pyproject.toml"
    if not pyproject.is_file():
        problems.append("缺少 pyproject.toml")
    else:
        try:
            import tomllib
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 解析失败要作为反馈交给智能体
            problems.append(f"pyproject.toml 无法解析：{exc}")
            data = {}
        project = data.get("project") or {}
        if project.get("dependencies"):
            problems.append("pyproject.toml 声明了第三方依赖，只允许 Python 标准库")
        backend = (data.get("build-system") or {}).get("build-backend")
        if backend != "setuptools.build_meta":
            problems.append("pyproject.toml 的 build-backend 必须是 setuptools.build_meta")
        config = (data.get("tool") or {}).get("setuptools") or {}
        declared = [str(name) for name in config.get("packages") or []]
        packages = list(layout.get("packages") or [])
        if not packages and layout.get("package"):
            packages = [layout["package"]]
        for package in packages:
            if package not in declared:
                problems.append(f"[tool.setuptools] packages 里必须包含 {package!r}")
            if not (repo / package / "__init__.py").is_file():
                problems.append(f"缺少 {package}/__init__.py")
            if layout.get("entry") == package and not (repo / package / "__main__.py").is_file():
                problems.append(f"缺少 {package}/__main__.py（run 用 python -m {package}）")
        if not packages:
            modules = [str(name) for name in declared]
            missing = [name for name in layout.get("py_modules") or [] if name not in modules]
            if missing:
                problems.append("py-modules 里必须包含根目录模块：" + "、".join(missing))

    spec, detail = _load_run_spec(repo)
    if spec is None:
        problems.append(detail)
    if problems:
        return problems

    ok, detail = _quick_install(repo, spec)
    if not ok:
        problems.append("安装失败：" + detail)
    return problems


def impl_scaffold_brief(value: WorkflowValue) -> WorkflowValue:
    state = dict(value.data or {})
    if state.get("impl_skip") or state.get("scaffold_ok"):
        state["skip"] = True
        state["scaffold_done"] = True
        return WorkflowValue(text="", data=state)

    state["skip"] = False
    state["scaffold_tries"] = int(state.get("scaffold_tries") or 0) + 1
    layout = state.get("impl_layout") or {}
    parts = [
        SCAFFOLD_INSTRUCTIONS,
        _layout_lines(state.get("impl_manifest") or {}, layout),
        "ldsdt-run.json 的内容（逐字写进仓库根目录的这个文件）：\n"
        + json.dumps(_run_spec(layout), ensure_ascii=False, indent=2),
        "需求编号：" + str(state.get("requirement_id") or ""),
    ]
    if state.get("scaffold_feedback"):
        parts.append("上一轮的问题，请修正后重新写：\n" + str(state["scaffold_feedback"]))
    return WorkflowValue(text="\n\n".join(parts), data=state)


def impl_scaffold_check(value: WorkflowValue) -> WorkflowValue:
    state = dict(value.data or {})
    if state.get("impl_skip"):
        return WorkflowValue(text="跳过脚手架。", data={**state, "scaffold_ok": False, "scaffold_done": True})
    if state.get("skip"):
        return WorkflowValue(text="沿用已通过的脚手架。", data={**state, "scaffold_done": True})

    problems = _scaffold_problems(Path(state["impl_repo"]), state["impl_layout"])
    state["scaffold_feedback"] = "\n".join(problems)
    state["scaffold_ok"] = not problems
    tries = int(state.get("scaffold_tries") or 0)
    state["scaffold_done"] = not problems or tries >= SCAFFOLD_TRIES
    text = "脚手架通过。" if not problems else f"第 {tries} 轮脚手架不合格：" + "；".join(problems)
    return WorkflowValue(text=text, data=state)


# --------------------------------------------------------------------------- 节点：存根


def impl_stubs(value: WorkflowValue) -> WorkflowValue:
    """按 manifest 生成只有签名的存根：一次落盘即锁定设计一致性。"""
    state = dict(value.data or {})
    if state.get("impl_skip"):
        return WorkflowValue(text="跳过存根。", data={**state, "stubs_ok": False})

    repo = Path(state["impl_repo"])
    manifest = state["impl_manifest"]
    created: list[str] = []
    for module in manifest["modules"]:
        rel = module["path"]
        if not _safe_rel(rel):
            continue
        path = repo / rel
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_stub_module(module["name"], _module_signatures(manifest, module["name"])),
                        encoding="utf-8")
        created.append(rel)
    state["impl_pre_hashes"] = _hashes(repo, manifest)
    return WorkflowValue(text=f"生成 {len(created)} 个模块存根。", data={**state, "stubs_ok": True})


# --------------------------------------------------------------------------- 节点：入口


# --------------------------------------------------------------------------- 节点：逐模块填充


def _file_text(repo: Path, rel: str) -> str:
    try:
        return (repo / rel).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _is_entry_like(manifest: dict, module: str) -> bool:
    """这个模块是否承担命令行入口（含 main/run 或 build_parser）。"""
    for item in manifest.get("interfaces") or []:
        if str(item.get("module")) != module:
            continue
        info = _sig_info(item.get("signature"))
        if info and info[1] in ("main", "run", "build_parser"):
            return True
    return False


def _task_text(state: dict, module: str) -> str:
    """单个模块任务的提示词：全局不变项 + 签名 + 规约切片 + 本文件当前内容。"""
    repo = Path(state["impl_repo"])
    manifest = state["impl_manifest"]
    rel = _manifest_paths(manifest).get(module, "")
    parts = [
        WRITER_INSTRUCTIONS,
        ANTI_DRIFT,
        _layout_lines(manifest, state["impl_layout"]),
        f"本任务的模块：{module}，只允许修改这一个文件：{repo / rel}",
        f"写文件时请用上面这个完整路径（{repo / rel}）。{rel} 是它相对仓库根目录的位置，"
        "不要把文件写到别处，也不要顺手改别的文件。",
        "本模块的签名（必须原样保留）：\n" + _module_block(manifest, module),
        "依赖模块的签名（调用时用）：\n" + _dependency_block(manifest, module),
        "本模块负责的规约：\n" + _module_spec(state, module),
        "全局规则：\n" + _rules_block(state),
        "设计说明（数据布局、错误与退出码映射、输出约定）：\n" + _readme(state),
        "已经写完的模块（可以直接导入）：\n" + _done_block(manifest, list(state.get("impl_done_modules") or [])),
    ]
    if module == str(state.get("impl_entry_module") or "") or _is_entry_like(manifest, module):
        parts.append("全部命令（来自本次运行的 spec/interface.json）：\n" + _command_block(state))
        parts.append(ENTRY_ADDENDUM)
        parts.append(_entry_block(state))
        parts.append("错误与退出码（接口目录）：\n" + _error_block(state))
        parts.append("每条命令成功时的输出（逐字）：\n" + _output_block(state))
    outputs = _module_output_block(state, module)
    if outputs:
        parts.append(outputs)
    assumptions = _assumption_block(state, module)
    if assumptions:
        parts.append(assumptions)
    others = [name for name in state.get("impl_batch_names") or [] if name != module]
    if others:
        parts.append("同一批的其它模块（别的智能体正在写，不要碰它们的文件）：" + "、".join(others))
    parts.append(f"{rel} 的当前内容：\n```python\n{_file_text(repo, rel)}\n```")
    feedback = (state.get("impl_feedback") or {}).get(module)
    if feedback:
        parts.append("上一轮这个模块的问题，请修正后重新写：\n" + str(feedback))
    return "\n\n".join(parts)


def impl_batch_brief(value: WorkflowValue) -> WorkflowValue:
    """选这一批要并行填充的模块（业务模块按拓扑序取前 BATCH_SIZE 个；入口另有专轨）。"""
    state = dict(value.data or {})
    pending = [str(name) for name in state.get("impl_pending") or []]
    entry = str(state.get("impl_entry_module") or "")
    work = [name for name in pending if name != entry]
    if state.get("impl_skip") or not work or not _room_for(state, WAVE_COST):
        state["skip"] = True
        if not state.get("impl_skip") and work:
            state["impl_gate_hit"] = True
        state["impl_batch"] = []
        state["impl_batch_names"] = []
        state["impl_done"] = True
        return WorkflowValue(text="", data=state)

    state["skip"] = False
    repo = Path(state["impl_repo"])
    paths = _manifest_paths(state["impl_manifest"])
    batch = work[:BATCH_SIZE]
    state["impl_batch_names"] = batch
    state["impl_pre_hashes"] = _hashes(repo, state["impl_manifest"])
    state["impl_batch_replies"] = {}
    state["impl_batch"] = [
        {"module": name, "rel": paths.get(name, ""), "text": _task_text(state, name)}
        for name in batch
    ]
    return WorkflowValue(text=f"本批 {len(batch)} 个模块：" + "、".join(batch), data=state)


def make_task_brief(index: int):
    """循环体里第 index 个写手的提示词节点；这一批没有第 index 个模块时跳过。"""

    def brief(value: WorkflowValue) -> WorkflowValue:
        state = dict(value.data or {})
        batch = list(state.get("impl_batch") or [])
        if state.get("skip") or index >= len(batch):
            return WorkflowValue(text="", data={"skip": True})
        item = batch[index]
        return WorkflowValue(text=str(item.get("text") or ""),
                             data={"skip": False, "module": item.get("module")})

    return brief


def combine_batch(sources) -> WorkflowValue:
    """同一批写手的回复 + 批前状态 → 校验节点。"""
    state: dict = {}
    replies: dict[str, str] = {}
    for item in sources:
        name = str(item.node_id).rsplit(":", 1)[-1]
        if name == "impl-batch-brief":
            state = dict(item.value.data or {})
        elif name.startswith("impl-writer-"):
            slot = name.rsplit("-", 1)[-1]
            if slot.isdigit():
                replies[slot] = str(item.value.text or "")
    batch = list(state.get("impl_batch") or [])
    named = {str(batch[int(slot)]["module"]): text for slot, text in replies.items()
             if int(slot) < len(batch)}
    state["impl_batch_replies"] = named
    text = "\n".join(f"- {name}：{reply.strip()[:200]}" for name, reply in named.items())
    return WorkflowValue(text=text or "（本批没有写手回复）", data=state)


def impl_entry_brief(value: WorkflowValue) -> WorkflowValue:
    """入口专轨：这一批只放入口模块。

    入口单次要写的行数与命令数最多（实测 8–13 分钟，业务模块 3–5 分钟），
    和业务模块同批会让另外两个并发槽位在它的长尾里空等，所以让它单独占一路。
    """
    state = dict(value.data or {})
    entry = str(state.get("impl_entry_module") or "")
    pending = [str(name) for name in state.get("impl_pending") or []]
    if state.get("impl_skip") or not entry or entry not in pending or not _room_for(state, ENTRY_COST):
        state["skip"] = True
        state["impl_batch"] = []
        state["impl_batch_names"] = []
        state["impl_entry_done"] = True
        return WorkflowValue(text="", data=state)

    state["skip"] = False
    repo = Path(state["impl_repo"])
    paths = _manifest_paths(state["impl_manifest"])
    state["impl_batch_names"] = [entry]
    state["impl_pre_hashes"] = _hashes(repo, state["impl_manifest"])
    state["impl_batch_replies"] = {}
    state["impl_batch"] = [{"module": entry, "rel": paths.get(entry, ""), "text": _task_text(state, entry)}]
    return WorkflowValue(text=f"本批 1 个模块：{entry}", data=state)


def combine_entry(sources) -> WorkflowValue:
    """入口专轨的「brief 状态 + 写手回复」→ 校验节点。"""
    state = dict(sources[0].value.data or {})
    if state.get("skip"):
        return WorkflowValue(text="（入口专轨没有要写的模块）", data=state)
    reply = sources[1].value.text if len(sources) > 1 else ""
    batch = list(state.get("impl_batch") or [])
    if not batch:
        return WorkflowValue(text="（入口专轨没有要写的模块）", data=state)
    name = str(batch[0]["module"])
    state["impl_batch_replies"] = {name: str(reply or "")}
    return WorkflowValue(text=f"- {name}：{str(reply or '').strip()[:200]}", data=state)


def impl_entry_check(value: WorkflowValue) -> WorkflowValue:
    """入口批的校验：复用整批校验，跑完把「入口是否还欠着」记成专轨的结束条件。"""
    state = dict(value.data or {})
    if state.get("skip"):
        return WorkflowValue(text="（入口专轨已结束）", data={**state, "impl_entry_done": True})
    result = impl_task_check(WorkflowValue(text=value.text, data=state))
    after = dict(result.data or {})
    entry = str(after.get("impl_entry_module") or "")
    pending = [str(name) for name in after.get("impl_pending") or []]
    after["impl_entry_done"] = not entry or entry not in pending
    return WorkflowValue(text=result.text, data=after)


def combine_tracks(sources) -> WorkflowValue:
    """入口专轨与业务轨并行后合并：完成/未完成取并集，待写清单取交集。"""
    states = [dict(item.value.data or {}) for item in sources]
    base = states[0]
    done: list[str] = []
    unfinished: list[str] = []
    notes: list[str] = []
    pendings: list[list[str]] = []
    for data in states:
        for name in data.get("impl_done_modules") or []:
            if str(name) not in done:
                done.append(str(name))
        for name in data.get("impl_unfinished") or []:
            if str(name) not in unfinished:
                unfinished.append(str(name))
        for note in data.get("impl_notes") or []:
            if str(note) not in notes:
                notes.append(str(note))
        if "impl_pending" in data:
            pendings.append([str(name) for name in data.get("impl_pending") or []])
    everywhere = [name for name in (pendings[0] if pendings else []) if all(name in other for other in pendings)]
    pending = [name for name in everywhere if name not in done and name not in unfinished]
    merged = dict(base)
    merged.update(impl_done_modules=done, impl_unfinished=unfinished, impl_pending=pending, impl_notes=notes)
    return WorkflowValue(
        text=f"入口轨与业务轨合并：已完成 {len(done)} 个，待写 {len(pending)} 个。",
        data=merged,
    )


def _write_status(state: dict, done: list[str], pending: list[str],
                  unfinished: list[str], notes: list[str]) -> None:
    """每批结束落一份进度：即使外层超时把整个运行掐掉，也能看出走到了哪一步。"""
    try:
        path = Path(state["run_dir"]) / "impl" / "status.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "elapsed_seconds": round(_elapsed(state)),
            "done": list(done),
            "pending": list(pending),
            "unfinished": list(unfinished),
            "smoke": state.get("impl_smoke") or {},
            "spec_gaps": state.get("impl_spec_gaps") or [],
            "notes": list(notes)[-20:],
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def _deepest_frame(traceback_text: str) -> str:
    """traceback 里最后一层 `File "..."`：崩在谁的文件里。"""
    deepest = ""
    for line in traceback_text.splitlines():
        if 'File "' not in line:
            continue
        rest = line.split('File "', 1)[1]
        if '"' not in rest:
            continue
        deepest = rest.split('"', 1)[0]
    return deepest


def _entry_traceback(repo: Path, state: dict) -> str:
    """入口跑不起来时，把 traceback 尾部原样给修复智能体：省一轮猜测。"""
    target = str((state.get("impl_layout") or {}).get("entry") or "")
    if not target:
        return ""
    try:
        done = subprocess.run([sys.executable, "-m", target, "--help"], cwd=str(repo),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=STEP_TIMEOUT,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    err = (done.stderr or "").strip()
    if "Traceback" not in err:
        return ""
    return "\n".join(err.splitlines()[-8:])


def _parser_rel(manifest: dict, entry_module: str) -> str:
    """设计里声明了 build_parser 的模块（入口的 parser 通常在这个文件）。"""
    paths = _manifest_paths(manifest)
    for item in manifest.get("interfaces") or []:
        info = _sig_info(item.get("signature"))
        module = str(item.get("module") or "")
        if info and info[1] == "build_parser" and module and module != entry_module:
            return paths.get(module, "")
    return ""


def _namespace_problems(repo: Path, state: dict) -> list[str]:
    """cli 读的 args.X 是否都在 parser 真正产出的 Namespace 里（不看业务逻辑就能查）。

    参数名对不上时每个命令都在分派处 AttributeError；等业务模块写完才发现就太晚了。
    """
    manifest = state["impl_manifest"]
    paths = _manifest_paths(manifest)
    entry = str(state.get("impl_entry_module") or "")
    cli_rel = paths.get(entry, "")
    parser_rel = _parser_rel(manifest, entry)
    if not cli_rel or not parser_rel:
        return []
    parser_text = _file_text(repo, parser_rel)
    if not parser_text or "NotImplementedError" in parser_text:
        return []
    module = parser_rel[: -len(".py")].replace("/", ".") if parser_rel.endswith(".py") else ""
    if not module:
        return []
    script = (
        "import json\n"
        f"from {module} import build_parser\n"
        "seen = set()\n"
        "def walk(parser):\n"
        "    for action in parser._actions:\n"
        "        seen.add(getattr(action, 'dest', None))\n"
        "        choices = getattr(action, 'choices', None)\n"
        "        if isinstance(choices, dict):\n"
        "            for sub in choices.values():\n"
        "                walk(sub)\n"
        "walk(build_parser())\n"
        "print(json.dumps(sorted(x for x in seen if x and x != 'help')))\n"
    )
    env = dict(os.environ, PYTHONPATH=str(repo))
    try:
        done = subprocess.run([sys.executable, "-c", script], cwd=str(repo), env=env,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=STEP_TIMEOUT,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return []
    if done.returncode != 0:
        return []
    try:
        dests = [str(item) for item in json.loads((done.stdout or "").strip() or "[]")]
    except ValueError:
        return []
    if not dests:
        return []
    try:
        tree = ast.parse((repo / cli_rel).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return []
    used: list[str] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id == "args" and node.attr not in used):
            used.append(node.attr)
    missing = [name for name in used if name not in dests]
    if not missing:
        return []
    return [f"{cli_rel} 读 args.{'、args.'.join(missing)}，但 {parser_rel} 给的 Namespace 属性是："
            f"{'、'.join(dests[:40])}（两边必须一致，改一边让它们对上）"]


def _dispatch_problems(repo: Path, state: dict, limit: int = 3) -> list[str]:
    """真的跑几条命令：入口能 --help 不代表分派能走通。

    参数名对不上（cli 读 args.action、parser 给的是 sub）这类问题只在运行时才炸，
    而且一炸就是全部场景，必须在修复轮之前摆到智能体面前。
    """
    layout = state.get("impl_layout") or {}
    run = [str(item) for item in layout.get("run") or []]
    target = str(layout.get("entry") or "")
    if not target or len(run) < 2:
        return []
    probes: list[list[str]] = []
    for command in _interface_json(state).get("commands") or []:
        if not isinstance(command, dict):
            continue
        name = str(command.get("name") or "").strip()
        if not name:
            continue
        tokens = name.split() + ["1"] * len([a for a in command.get("args") or [] if str(a).strip()])
        for option in command.get("options") or []:
            option = str(option).strip()
            if option.startswith("--"):
                tokens += [option, "1"]
        probes.append(tokens)
        if len(probes) >= limit:
            break
    if not probes:
        return []
    env = dict(os.environ, PYTHONPATH=str(repo))
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ldsdt-dispatch-") as tmp:
        for tokens in probes:
            try:
                done = subprocess.run([sys.executable, *run[1:], *tokens], cwd=tmp, env=env,
                                      capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=STEP_TIMEOUT,
                                      stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                return problems
            err = done.stderr or ""
            if "Traceback (most recent call last)" not in err:
                continue
            last = [line.strip() for line in err.strip().splitlines() if line.strip()][-1]
            problems.append(f"运行 `{' '.join(tokens)}` 时崩溃：{last}"
                            f"（{_deepest_frame(err)}）——所有命令都会这样崩，先修这一处")
    return problems


_DISPATCH_PROBE = """
import importlib, json, sys
mod = importlib.import_module(sys.argv[1])
tables = {}
for name, value in vars(mod).items():
    if isinstance(value, dict) and value:
        keys = list(value.keys())
        if all(isinstance(k, tuple) and k and all(isinstance(x, str) for x in k) for k in keys):
            tables[name] = [list(k) for k in keys]
print(json.dumps(tables))
"""


def _dispatch_table_problems(repo: Path, state: dict) -> list[str]:
    """分派表必须覆盖设计里的每条命令路径（如 ("item", "add")）。

    模型常写成「遍历 vars(args) 的键名」取子命令，查表全部落空，
    每条命令都变成「未知命令」——这种失败不抛 traceback，只能静态看表。
    """
    layout = state.get("impl_layout") or {}
    target = str(layout.get("entry") or "")
    if not target:
        return []
    paths: list[tuple[str, ...]] = []
    for command in _interface_json(state).get("commands") or []:
        if not isinstance(command, dict):
            continue
        name = str(command.get("name") or "").strip()
        if name:
            paths.append(tuple(name.split()))
    if not paths:
        return []
    try:
        done = subprocess.run([sys.executable, "-c", _DISPATCH_PROBE, target], cwd=str(repo),
                              env=dict(os.environ, PYTHONPATH=str(repo)),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=STEP_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return []
    if done.returncode != 0:
        return []
    text = (done.stdout or "").strip().splitlines()
    try:
        tables = json.loads(text[-1]) if text else {}
    except ValueError:
        return []
    covered = {tuple(key) for keys in tables.values() for key in keys}
    if not covered:
        return []
    missing = [path for path in paths if path not in covered]
    if not missing:
        return []
    shown = "、".join(" ".join(path) for path in missing[:6])
    return [f"入口的分派表缺这些命令：{shown}——分派表的键要用命令路径元组（如 ('item', 'add')），"
            f"查表要用 args 的属性值，不能遍历 vars(args) 的键名"]


def _empty_probe_problems(repo: Path, state: dict) -> list[str]:
    """空数据下跑无参数的命令（如 `item list`），必须退出 0。

    分派取错（遍历 vars(args) 的键名）时每条命令都回「未知命令」，
    既不抛 traceback、表看起来也齐全，只有真跑一条才知道。
    """
    layout = state.get("impl_layout") or {}
    run = [str(item) for item in layout.get("run") or []]
    if not run:
        return []
    probes: list[list[str]] = []
    for command in _interface_json(state).get("commands") or []:
        if not isinstance(command, dict):
            continue
        name = str(command.get("name") or "").strip()
        if name and not [a for a in command.get("args") or [] if str(a).strip()] \
                and not [o for o in command.get("options") or [] if str(o).strip()]:
            probes.append(name.split())
        if len(probes) >= 2:
            break
    if not probes:
        return []
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ldsdt-empty-") as tmp:
        for tokens in probes:
            try:
                done = subprocess.run([sys.executable, *run[1:], *tokens], cwd=tmp,
                                      env=dict(os.environ, PYTHONPATH=str(repo)),
                                      capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=STEP_TIMEOUT,
                                      stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                return problems
            if done.returncode == 0:
                continue
            err = (done.stderr or "").strip().splitlines()
            tail = err[-1][:120] if err else (done.stdout or "").strip()[:120]
            problems.append(f"空数据下跑 `{' '.join(tokens)}` 退出码 {done.returncode}：{tail}")
    return problems


def _entry_problems(repo: Path, state: dict) -> list[str]:
    """入口必须真的能跑起来：`python -m <入口> --help` 要有输出。

    查两种静默失败：模块定义了 main 却没有 `__main__` 保护（`python -m` 会正常退出但什么都不打印），
    以及崩溃发生在入口文件自己身上。崩在依赖模块里的不报——那是那个模块的事。
    """
    layout = state.get("impl_layout") or {}
    rel = str(layout.get("entry_path") or "")
    target = str(layout.get("entry") or "")
    if not rel or not target:
        return []
    problems: list[str] = []
    if target.rpartition(".")[2] != "__main__":
        text = _file_text(repo, rel)
        if re.search(r"if\s+__name__\s*==\s*[\"']__main__[\"']", text) is None:
            problems.append(f"{rel} 末尾缺少 if __name__ == \"__main__\": raise SystemExit(main())；"
                            f"python -m {target} 只会导入模块、什么都不输出，所有场景都会失败")
            return problems
    try:
        done = subprocess.run([sys.executable, "-m", target, "--help"], cwd=str(repo),
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=STEP_TIMEOUT,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"python -m {target} --help 没能运行：{exc}"]
    if done.returncode == 0 and (done.stdout or "").strip():
        return problems
    out = (done.stdout or "") + (done.stderr or "")
    deepest = _deepest_frame(out)
    if deepest and Path(deepest).resolve() != (repo / rel).resolve():
        return problems
    tail = " / ".join(out.strip().splitlines()[-3:])
    problems.append(f"python -m {target} --help 退出码 {done.returncode}、stdout 为空（{tail or '无输出'}）")
    return problems


def impl_task_check(value: WorkflowValue) -> WorkflowValue:
    """整批校验：签名与实现、是否动到别的模块；不合格的模块留在队列里下一批重做。"""
    state = dict(value.data or {})
    if state.get("skip"):
        return WorkflowValue(text="不再开始新的模块任务。", data={**state, "impl_done": True})

    repo = Path(state["impl_repo"])
    manifest = state["impl_manifest"]
    paths = _manifest_paths(manifest)
    batch = [str(item.get("module")) for item in state.get("impl_batch") or []]
    before = dict(state.get("impl_pre_hashes") or {})
    after = _hashes(repo, manifest)

    pending = [str(name) for name in state.get("impl_pending") or []]
    tries = dict(state.get("impl_tries") or {})
    feedback = dict(state.get("impl_feedback") or {})
    done = list(state.get("impl_done_modules") or [])
    unfinished = list(state.get("impl_unfinished") or [])
    notes = list(state.get("impl_notes") or [])

    # 入口模块走自己的专轨，它的改动不算「动了不属于本批的文件」
    batch_rels = {paths.get(name, "") for name in batch}
    batch_rels.add(paths.get(str(state.get("impl_entry_module") or ""), ""))
    for rel, digest in before.items():
        if rel in batch_rels or not digest or after.get(rel) == digest:
            continue
        notes.append(f"{rel} 在模块填充期间被改动（不属于本批），集成时会重新核对一致性。")

    lines: list[str] = []
    entry = str(state.get("impl_entry_module") or "")
    for name in batch:
        rel = paths.get(name, "")
        problems = _module_problems(repo, manifest, name)
        if name == entry:
            problems.extend(_entry_problems(repo, state))
        if before.get(rel) and before.get(rel) == after.get(rel):
            stray = Path.cwd() / rel
            if stray.is_file() and stray.resolve() != (repo / rel).resolve():
                problems.append(f"{rel} 没有被修改：你把内容写到了 {stray}。"
                                f"请改成写 {repo / rel}，用完整路径")
            elif "NotImplementedError" in _file_text(repo, rel):
                problems.append(f"{rel} 没有被修改，请把实现写进这个文件（完整路径 {repo / rel}）")
            else:
                lines.append(f"{name} 的文件没有变化（已有实现），是否合格交给场景自检。")
        if problems:
            tries[name] = int(tries.get(name) or 0) + 1
            feedback[name] = "\n".join(problems)
            if tries[name] >= TASK_TRIES:
                unfinished.append(name)
                pending = [item for item in pending if item != name]
                feedback.pop(name, None)
                lines.append(f"{name} 两轮都不合格，先跳过（集成轮再补）：" + "；".join(problems)[:200])
            else:
                lines.append(f"第 {tries[name]} 轮 {name} 不合格：" + "；".join(problems)[:200])
        else:
            done.append(name)
            pending = [item for item in pending if item != name]
            tries.pop(name, None)
            feedback.pop(name, None)
            lines.append(f"{name} 完成（{len(done)}/{len(state.get('impl_queue') or [])}）。")

    # 批间自检：命令都已实现的场景立刻跑一遍，失败的模块放回队列（每个模块最多重开一次）
    reopened = list(state.get("impl_reopened") or [])
    # 入口跑一条真命令：cli 与 parser 的参数名对不上时，所有场景都会崩，发现就把入口放回队列
    entry = str(state.get("impl_entry_module") or "")
    if entry and done and state.get("scaffold_ok") and not state.get("impl_entry_crash"):
        crash = [item for item in [*_namespace_problems(repo, state), *_dispatch_problems(repo, state),
                                   *_dispatch_table_problems(repo, state),
                                   *_empty_probe_problems(repo, state)]
                 if "NotImplementedError" not in item]
        if crash:
            state["impl_entry_crash"] = True
            parser_rel = _parser_rel(manifest, entry)
            source = _file_text(repo, parser_rel) if parser_rel else ""
            hint = (f"\nparser 现在的声明（直接用它的 dest 改分派）：\n```python\n{source}\n```"
                    if source and "NotImplementedError" not in source else
                    (f"；先 read_file 看一眼 {repo / parser_rel} 给 Namespace 设的 dest" if parser_rel else ""))
            message = ("入口的命令分派对不上，所有命令都会失败：\n" + "\n".join(crash)
                       + f"\n按 parser 实际的属性名改入口的分派{hint}（两边必须一致），只改入口文件。")
            feedback[entry] = message
            if entry in done:
                done.remove(entry)
                pending.insert(0, entry)
                tries.pop(entry, None)
                lines.append(f"{entry} 分派对不上，放回队列重写一次（优先）。")
    _write_status(state, done, pending, unfinished, notes)

    state.update({
        "impl_pending": pending,
        "impl_tries": tries,
        "impl_feedback": feedback,
        "impl_done_modules": done,
        "impl_unfinished": unfinished,
        "impl_notes": notes,
        "impl_reopened": reopened,
        "impl_entry_crash": bool(state.get("impl_entry_crash")),
        "impl_done": not [name for name in pending if name != str(state.get("impl_entry_module") or "")],
    })
    return WorkflowValue(text="\n".join(lines) or "本批没有模块。", data=state)


# --------------------------------------------------------------------------- 节点：集成


# --------------------------------------------------------------------------- 节点：自检


def _impl_repair_reserve(state: dict) -> float:
    """集成修复不能吃掉后续测试阶段的时间：Lab 4/期末保留约 45 分钟，Lab 3 只需收尾。

    自检通过率低于 0.6（实现明显没写对）时改留 15 分钟：这时修实现比多跑几路测试设计更值。
    """
    if int(state.get("lab") or 0) < 4:
        return FINISH_RESERVE
    report = state.get("impl_report") or {}
    if float(report.get("pass_rate") or 0.0) < 0.6:
        return BROKEN_IMPL_RESERVE
    return TEST_STAGE_RESERVE


def _verify_impl(state: dict) -> tuple[dict, float]:
    """安装并跑全部验收场景、检查设计一致性，按通过率保存最好的一版。"""
    repo = Path(state["impl_repo"])
    layout = state["impl_layout"]
    manifest = state["impl_manifest"]
    scenarios = parse_scenarios(str(state.get("requirement") or ""))

    report = _accept(repo, layout, scenarios)
    conformance, conf_problems = _conformance(repo, manifest)
    report["conformance"] = round(conformance, 4)
    report["conformance_problems"] = conf_problems[:20]
    state["impl_report"] = report

    score = [float(report.get("pass_rate") or 0.0), float(conformance)]
    best = list(state.get("impl_best_score") or [-1.0, -1.0])
    if score > best and report.get("install_ok"):
        best_dir = Path(state["run_dir"]) / "impl" / "best"
        if best_dir.exists():
            shutil.rmtree(best_dir, ignore_errors=True)
        shutil.copytree(repo, best_dir, ignore=IGNORED_COPY)
        state["impl_best_score"] = score

    state["impl_last_score"] = score
    state["impl_verify_done"] = True
    return report, conformance


def impl_verify(value: WorkflowValue) -> WorkflowValue:
    """安装、跑全部验收场景、检查设计一致性，并按通过率保存最好的一版。"""
    state = dict(value.data or {})
    if state.get("impl_skip"):
        return WorkflowValue(text="跳过自检。", data={**state, "impl_verify_done": True})

    report, conformance = _verify_impl(state)
    text = (f"实现自检：安装 {'ok' if report.get('install_ok') else '失败'}，"
            f"--help {'ok' if report.get('help_ok') else '失败'}，"
            f"场景通过率 {report.get('pass_rate')}，设计一致性 {round(conformance, 3)}")
    return WorkflowValue(text=text, data=state)


def _impl_report_needs_repair(report: dict) -> bool:
    if not report.get("contract_ok", True) or not report.get("install_ok") or not report.get("help_ok"):
        return True
    if any(not sc.get("passed") for sc in report.get("scenarios") or []):
        return True
    return float(report.get("conformance") or 0.0) < 1.0


def _inline_files(files: list[str], limit: int = 40000) -> tuple[str, list[str]]:
    blocks: list[str] = []
    skipped: list[str] = []
    total = 0
    for path in files:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError:
            skipped.append(path)
            continue
        if total + len(text) > limit:
            skipped.append(path)
            continue
        total += len(text)
        blocks.append(f"--- {path} ---\n{text}")
    return "\n\n".join(blocks), skipped


IMPL_REPAIR_INSTRUCTIONS = """实现自检没有通过，请在目标仓库里直接修代码。

- 先修导致全部/多条场景失败的那一处公共原因（入口、参数解析、公共函数），再处理零散失败。
- 可以改仓库里的任意文件；不要改 run_dir/spec、run_dir/design 或需求文档。保持设计声明的函数名与参数个数。
- 按需求规约和失败场景修通用逻辑，不要为场景输入写特判，也不要改与失败无关的格式。
- 文件内容已经附在下面，直接用完整路径 edit_file 或 write_file；不要列目录、不要通读仓库、不要运行命令。
- 改完后工作流会重新安装并跑全部验收场景；你只需回复一两句话说明改了哪些文件、修了什么。"""


def impl_repair_brief(value: WorkflowValue) -> WorkflowValue:
    """自检失败后启动一轮集成修复：把完整失败信息与仓库代码交给一个能改任意文件的智能体。"""
    state = dict(value.data or {})
    report = state.get("impl_report") or {}
    round_no = int(state.get("impl_repair_round") or 0)
    needs = (not state.get("impl_skip")) and _impl_report_needs_repair(report)
    if not needs or round_no >= IMPL_REPAIR_ROUNDS or not _room_for(
            state, IMPL_REPAIR_COST, _impl_repair_reserve(state)):
        state["skip"] = True
        state["impl_repair_done"] = True
        return WorkflowValue(text="实现自检没有需要修复的问题，或时间不够，跳过集成修复。", data=state)

    round_no += 1
    state["impl_repair_round"] = round_no
    state["skip"] = False
    state["impl_repair_done"] = False
    repo = Path(state["impl_repo"])
    layout = state.get("impl_layout") or {}
    manifest = state["impl_manifest"]
    paths = _manifest_paths(manifest)
    state["impl_repair_hashes"] = _hashes(repo, manifest)

    failed = [sc for sc in report.get("scenarios") or [] if not sc.get("passed")]
    lines = [f"第 {round_no}/{IMPL_REPAIR_ROUNDS} 轮集成修复。",
             f"仓库根目录：{repo}",
             f"上一轮：安装 {'ok' if report.get('install_ok') else '失败'}，"
             f"--help {'ok' if report.get('help_ok') else '失败'}，"
             f"验收通过 {len(report.get('scenarios') or []) - len(failed)}/{len(report.get('scenarios') or [])}，"
             f"设计一致性 {report.get('conformance')}"]
    if not report.get("contract_ok", True):
        lines.append("接口契约失败：" + str(report.get("install_detail") or ""))
    if not report.get("install_ok"):
        lines.append("安装失败：" + str(report.get("install_detail") or ""))
    if not report.get("help_ok"):
        lines.append("--help 检查失败：" + str(report.get("help_detail") or ""))
        trace = _entry_traceback(repo, state)
        if trace:
            lines.append("入口报错：\n```\n" + trace + "\n```")
    if failed:
        lines.append("验收失败：")
        for sc in failed[:8]:
            lines.append(f"- {sc.get('id')}：")
            for item in (sc.get("failures") or [])[:6]:
                lines.append("  " + str(item))
        if len(failed) > 8:
            lines.append(f"- 另有 {len(failed) - 8} 个失败场景（见 {Path(state['run_dir']) / 'impl' / 'report.json'}）")
    if report.get("install_ok"):
        probes = []
        for check in (_namespace_problems, _dispatch_problems, _dispatch_table_problems,
                      _empty_probe_problems):
            try:
                probes.extend(check(repo, state))
            except Exception:  # noqa: BLE001 - 诊断探针失败不该阻断修复
                continue
        if probes:
            lines.append("命令行探针发现的问题（先修这些）：\n" + "\n".join(f"- {item}" for item in probes))
    if report.get("conformance_problems"):
        lines.append("设计一致性问题：\n" + "\n".join(f"- {item}" for item in report["conformance_problems"]))

    parts = [
        IMPL_REPAIR_INSTRUCTIONS,
        "\n".join(lines),
        "设计说明（数据布局与错误约定）：\n" + _readme(state)[:3000],
        "全局规则：\n" + _rules_block(state),
        "每条命令成功时的输出（逐字）：\n" + _output_block(state),
        "规约要点：\n" + _spec_slice(state, [str(fr) for fr in state.get("expected") or []]),
    ]

    files: list[str] = []
    for rel in list(paths.values()) + [str(layout.get("entry_path") or ""),
                                       _parser_rel(manifest, str(layout.get("entry_module") or ""))]:
        if not rel:
            continue
        path = repo / rel
        if path.is_file() and str(path) not in files:
            files.append(str(path))
    if report.get("install_ok") is False or report.get("contract_ok") is False:
        for name in ("pyproject.toml", "ldsdt-run.json"):
            path = repo / name
            if path.is_file() and str(path) not in files:
                files.append(str(path))
    if files:
        parts.append("仓库代码文件（用完整路径读写）：\n" + "\n".join(f"- {path}" for path in files))
        blocks, skipped = _inline_files(files)
        if blocks:
            parts.append("这些文件的当前内容：\n" + blocks)
        if skipped:
            parts.append("其余文件内容未内联，确实需要时再用 read_file 读取：\n"
                         + "\n".join(f"- {path}" for path in skipped))
    return WorkflowValue(text="\n\n".join(parts), data=state)


def impl_repair_check(value: WorkflowValue) -> WorkflowValue:
    """一轮集成修复后重新跑自检，按结果/时间/轮次决定是否继续。"""
    state = dict(value.data or {})
    if state.get("skip") or state.get("impl_skip"):
        state["impl_repair_done"] = True
        return WorkflowValue(text="跳过集成修复。", data=state)

    repo = Path(state["impl_repo"])
    manifest = state["impl_manifest"]
    changed = _hashes(repo, manifest) != (state.get("impl_repair_hashes") or {})
    report, conformance = _verify_impl(state)
    round_no = int(state.get("impl_repair_round") or 0)
    needs = _impl_report_needs_repair(report)
    room = _room_for(state, IMPL_REPAIR_COST, _impl_repair_reserve(state))
    done = (not needs) or (not changed) or round_no >= IMPL_REPAIR_ROUNDS or not room
    state["impl_repair_done"] = done
    note = (f"集成修复第 {round_no} 轮：{'有改动' if changed else '无改动'}，"
            f"验收通过率 {report.get('pass_rate')}，设计一致性 {round(conformance, 3)}")
    state["impl_repair_notes"] = [*(state.get("impl_repair_notes") or []), note]
    return WorkflowValue(text=note, data=state)


# --------------------------------------------------------------------------- 节点：收尾


def impl_finish(value: WorkflowValue) -> WorkflowValue:
    """按通过率恢复最好的一版 repo/，写出运行摘要。"""
    state = dict(value.data or {})
    run_dir = Path(state["run_dir"])
    repo = Path(state.get("impl_repo") or (run_dir / "repo"))
    impl_dir = run_dir / "impl"
    impl_dir.mkdir(parents=True, exist_ok=True)

    if state.get("impl_skip"):
        summary = {"skipped": True, "reason": "设计里没有可用的模块"}
    else:
        best_dir = impl_dir / "best"
        current = state.get("impl_last_score")
        best = state.get("impl_best_score")
        if best_dir.is_dir() and best and current and list(best) > list(current):
            shutil.rmtree(repo, ignore_errors=True)
            shutil.copytree(best_dir, repo, ignore=IGNORED_COPY)
            state["impl_report"] = dict(state.get("impl_report") or {}, restored="best")
            summary = {
                "restored": "best",
                "best_score": best,
                "last_score": current,
            }
        else:
            summary = {"restored": "last", "last_score": current}
        report = state.get("impl_report") or {}
        summary.update({
            "layout": state.get("impl_layout"),
            "modules": [m["path"] for m in (state.get("impl_manifest") or {}).get("modules") or []],
            "finished": state.get("impl_done_modules") or [],
            "unfinished": state.get("impl_unfinished") or [],
            "gate_hit": bool(state.get("impl_gate_hit")),
            "smoke": state.get("impl_smoke") or {},
            "spec_gaps": state.get("impl_spec_gaps") or [],
            "reopened": state.get("impl_reopened") or [],
            "repair_rounds": int(state.get("impl_repair_round") or 0),
            "repair_notes": state.get("impl_repair_notes") or [],
            "install_ok": report.get("install_ok"),
            "help_ok": report.get("help_ok"),
            "pass_rate": report.get("pass_rate"),
            "conformance": report.get("conformance"),
            "conformance_problems": report.get("conformance_problems") or [],
            "failures": [sc for sc in report.get("scenarios") or [] if not sc.get("passed")],
            "notes": state.get("impl_notes") or [],
        })

    (impl_dir / "report.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if state.get("impl_skip"):
        text = "实现模块跳过：设计里没有可用的模块。"
    else:
        text = (f"repo/ 已生成：安装 {'ok' if summary.get('install_ok') else '失败'}，"
                f"--help {'ok' if summary.get('help_ok') else '失败'}，"
                f"场景通过率 {summary.get('pass_rate')}，设计一致性 {summary.get('conformance')}"
                f"，{'恢复最好一版' if summary.get('restored') == 'best' else '保留最后一版'}。")
    return WorkflowValue(text=text, data=state)