"""规约正文的格式定义、命令模板解析与结构校验。

工作流里的校验节点与仓库根目录的 validators/spec.py 共用本模块，
保证「工作流认可的产物」与「validator 认可的产物」是同一套规则。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

ERROR_PREFIX = "error: "
FR_ID_RE = re.compile(r"^FR-\d{3}$")
RULE_ID_RE = re.compile(r"^[A-Z]{1,5}-\d{1,3}$")
SPEC_ID_RE = re.compile(r"^S-\d{3}$")
SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_LOOSE_FR_RE = re.compile(r"(?<![A-Za-z])FR[-\s]?(\d{1,3})", re.I)

FORMAT_MD = """# 规约格式说明

本目录是需求分析模块的产物，供设计与实现模块读取。

## 文件布局

| 文件 | 内容 |
| --- | --- |
| `index.json` | 契约要求的索引：每条功能需求对应哪些规约条目与文件，以及功能切片 |
| `interface.json` | 契约要求的接口目录：命令、参数、选项、错误与退出码 |
| `rules.yml` | 全局规则（需求「规则」一节），对全部命令适用 |
| `fr/<切片>.yml` | 每个功能切片一个文件，装该切片全部功能需求的规约条目 |

## `rules.yml`

```yaml
requirement: @REQUIREMENT_ID@
rules:
- id: R-001
  text: 日期参数一律写作 YYYY-MM-DD，必须是真实存在的日期（示例）
  errors:
  - message: "error: invalid date <原值>"
    exit: 2
```

- `id`：需求里的规则编号，形如 `R-001`（需求用了别的编号体系时照抄，如 `NFR-001`）。
- `text`：该规则的复述。
- `errors`：该规则写出的错误；规则没写错误时为空数组。

## `fr/<切片>.yml`

```yaml
section: tasks
title: 记录
frs:
- fr: FR-001
  spec_id: S-001
  notes: 登记一条记录，类型默认为 simple；名称重复时报错
  commands: ["demo add <名称> [--type simple|full]"]
  checks:
  - message: "error: <名称> already exists"
    exit: 4
    when: 名称已存在
  output: ["Added <名称>"]
```

字段含义：

| 字段 | 说明 |
| --- | --- |
| `fr` | 功能需求编号 |
| `spec_id` | 规约条目编号，全局唯一 |
| `notes` | 这条需求到底要求什么：状态变化、排序、单复数、边界条件等说明性细节 |
| `commands` | 命令行模板，不含程序名。`<...>` 是位置参数或选项取值，`[...]` 表示可选；一条 FR 有几条命令就写几条，纯定义型 FR 为空数组 |
| `checks` | 该 FR 写出的错误，**顺序即检查顺序**（只报告第一个）。`message` 是 stderr 原文（含 `error: ` 前缀），`exit` 是非零退出码，`when` 说明触发条件 |
| `output` | 该 FR 写出的输出行，一条一行，原样照抄需求里的格式 |

## 读取方式

1. 读 `index.json` 的 `slices`，按 `depends_on` 拓扑排序，得到实现顺序。
2. 每个切片的 FR 用 `items` 里的 `fr` 查到 `spec_ids` 与 `files`，读对应文件里的条目。
3. 全局规则只在 `rules.yml` 读一次：它列出对全部命令生效的参数校验与错误（如非法日期、非法编号），条目内部不重复抄写。
4. 实现某条命令时，检查顺序是：先按 `rules.yml` 校验参数格式，再校验对象是否存在，最后按该条目 `checks` 的列出顺序校验业务规则。

## 约定

- 条目里的 `message` 与需求原文逐字一致，会随输入变化的部分写成 `<...>` 占位符。
- `exit` 一律是整数，且不为 0。
- 字段只增不改名；下游遇到不认识的字段应忽略。
"""


def format_md(requirement_id: str) -> str:
    """FORMAT.md 的正文：把示例里的需求编号换成这一次的需求编号。"""
    return FORMAT_MD.replace("@REQUIREMENT_ID@", requirement_id or "（本次需求）")


def is_error_message(value) -> bool:
    """错误信息必须是以 `error: ` 开头、且后面还有内容的字符串。"""
    return isinstance(value, str) and value.startswith(ERROR_PREFIX) and len(value) > len(ERROR_PREFIX)


def normalize_fr_id(value) -> str | None:
    """FR-1 / fr-001 / FR 001 → FR-001；认不出返回 None。"""
    match = _LOOSE_FR_RE.search(str(value or ""))
    return f"FR-{int(match.group(1)):03d}" if match else None


def _close_unbalanced(text: str) -> str | None:
    """把被截断的 JSON 补齐：按括号深度补上缺的收尾符号，字符串没闭合就先补引号。"""
    stack: list[str] = []
    in_str = False
    escaped = False
    for ch in text:
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
    if not stack and not in_str:
        return None
    return text + ('"' if in_str else "") + "".join(reversed(stack))


def extract_json(raw: str) -> dict | None:
    """从回复里找出第一个能解析的 JSON 对象（容忍 ```json 代码块、末尾缺收尾符号等包装）。"""
    start = raw.find("{")
    while start >= 0:
        rest = raw[start:]
        try:
            obj = json.JSONDecoder().raw_decode(rest)[0]
        except ValueError:
            repaired = _close_unbalanced(rest)
            obj = None
            if repaired is not None:
                try:
                    obj = json.loads(repaired)
                except ValueError:
                    obj = None
            if obj is None:
                start = raw.find("{", start + 1)
                continue
        if isinstance(obj, dict):
            return obj
        start = raw.find("{", start + 1)
    return None


def is_exit_code(value) -> bool:
    """退出码必须是非零整数。"""
    return isinstance(value, int) and not isinstance(value, bool) and value != 0


def parse_command(template: str, program_name: str = "") -> tuple[str, list[str], list[str]]:
    """命令行模板 → (命令名, 位置参数, 选项名)。

    只做分词：`--x` 是选项，紧跟其后的一个 token 是它的取值（可能是 `<...>`，
    也可能是 `student|staff` 这样的字面量）；`<...>` 是位置参数；其余 token 属于命令名。
    """
    tokens = str(template).replace("[", " ").replace("]", " ").split()
    if program_name and tokens and tokens[0] == program_name:
        tokens = tokens[1:]

    name: list[str] = []
    args: list[str] = []
    options: list[str] = []
    after_option = False
    seen_option = False

    for token in tokens:
        if token.startswith("--"):
            options.append(token.split("=", 1)[0])
            after_option = True
            seen_option = True
        elif token.startswith("<"):
            if after_option:
                after_option = False
            else:
                args.append(token.strip("<>"))
        elif after_option:
            after_option = False
        elif not seen_option:
            name.append(token)

    return " ".join(name), args, options


def clean_command(template: str, program_name: str = "") -> str:
    """去掉程序名与多余空白，得到规约里存的那一行命令模板。"""
    tokens = " ".join(str(template).split()).split()
    if program_name and tokens and tokens[0] == program_name:
        tokens = tokens[1:]
    return " ".join(tokens)


def normalize_entry(raw: dict, fr: str, spec_id: str, program_name: str = "") -> tuple[dict, list[str]]:
    """智能体给出的一条 FR 条目 → 落盘格式；顺带收集问题。"""
    problems: list[str] = []
    notes = " ".join(str(raw.get("notes") or "").split())
    if not notes:
        problems.append(f"{fr} 的 notes 为空，必须说明这条需求要求什么")

    commands = []
    for item in raw.get("commands") or []:
        command = clean_command(item, program_name)
        if command:
            commands.append(command)

    checks = []
    for item in raw.get("checks") or []:
        if not isinstance(item, dict):
            problems.append(f"{fr} 的 checks 里有不是对象的条目：{item!r}")
            continue
        message = " ".join(str(item.get("message") or "").split())
        exit_code = item.get("exit")
        when = " ".join(str(item.get("when") or "").split())
        if not is_error_message(message):
            problems.append(f"{fr} 的错误信息必须原样抄 `error: ` 开头的原句，收到：{message!r}")
        if not is_exit_code(exit_code):
            problems.append(f"{fr} 的错误 {message!r} 缺少非零整数退出码，收到：{exit_code!r}")
        check = {"message": message, "exit": exit_code}
        if when:
            check["when"] = when
        checks.append(check)

    output = []
    for item in raw.get("output") or []:
        line = str(item).strip()
        if line:
            output.append(line)

    entry = {
        "fr": fr,
        "spec_id": spec_id,
        "notes": notes,
        "commands": commands,
        "checks": checks,
        "output": output,
    }
    return entry, problems


def validate_entry(entry: dict) -> list[str]:
    """落盘格式的条目是否符合 FORMAT.md。"""
    problems: list[str] = []
    fr = entry.get("fr")
    label = fr if isinstance(fr, str) and FR_ID_RE.match(fr) else repr(fr)
    if not (isinstance(fr, str) and FR_ID_RE.match(fr)):
        problems.append(f"条目的 fr 不是 FR-NNN：{fr!r}")
    if not (isinstance(entry.get("spec_id"), str) and SPEC_ID_RE.match(entry["spec_id"])):
        problems.append(f"{label} 的 spec_id 不是 S-NNN：{entry.get('spec_id')!r}")
    if not (isinstance(entry.get("notes"), str) and entry["notes"].strip()):
        problems.append(f"{label} 的 notes 为空")
    if not isinstance(entry.get("commands"), list):
        problems.append(f"{label} 的 commands 必须是数组")
    else:
        for command in entry["commands"]:
            if not (isinstance(command, str) and command.strip()):
                problems.append(f"{label} 的 commands 里有空值")
    if not isinstance(entry.get("checks"), list):
        problems.append(f"{label} 的 checks 必须是数组")
    else:
        for check in entry["checks"]:
            if not isinstance(check, dict):
                problems.append(f"{label} 的 checks 里有不是对象的条目")
                continue
            if not is_error_message(check.get("message")):
                problems.append(f"{label} 的错误信息不是 `error: ` 开头的原句：{check.get('message')!r}")
            if not is_exit_code(check.get("exit")):
                problems.append(f"{label} 的错误退出码必须是非零整数：{check.get('exit')!r}")
            if "when" in check and not isinstance(check["when"], str):
                problems.append(f"{label} 的错误 when 必须是字符串")
    if not isinstance(entry.get("output"), list):
        problems.append(f"{label} 的 output 必须是数组")
    elif any(not isinstance(line, str) for line in entry["output"]):
        problems.append(f"{label} 的 output 里有非字符串")
    return problems


def _has_cycle(graph: dict[str, list[str]]) -> bool:
    state: dict[str, int] = {}

    def visit(node: str) -> bool:
        if state.get(node) == 1:
            return True
        if state.get(node) == 2:
            return False
        state[node] = 1
        for nxt in graph.get(node, []):
            if visit(nxt):
                return True
        state[node] = 2
        return False

    return any(visit(node) for node in list(graph))


def _load(path: Path, problems: list[str], label: str, loader):
    try:
        return loader(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        problems.append(f"缺少 {label}")
    except (ValueError, yaml.YAMLError) as exc:
        problems.append(f"{label} 无法解析：{exc}")
    return None


def check_spec_dir(spec_dir) -> list[str]:
    """检查一个 spec 目录是否符合 FORMAT.md；返回问题列表，空列表表示通过。"""
    spec_dir = Path(spec_dir)
    run_dir = spec_dir.parent
    problems: list[str] = []

    if not spec_dir.is_dir():
        return [f"{spec_dir} 不是目录"]
    for name in ("index.json", "interface.json", "FORMAT.md"):
        if not (spec_dir / name).is_file():
            problems.append(f"缺少 {name}")
    if problems:
        return problems

    index = _load(spec_dir / "index.json", problems, "index.json", json.loads)
    interface = _load(spec_dir / "interface.json", problems, "interface.json", json.loads)
    rules = _load(spec_dir / "rules.yml", problems, "rules.yml", yaml.safe_load)
    if problems or not isinstance(index, dict) or not isinstance(interface, dict) or not isinstance(rules, dict):
        if not problems:
            problems.append("index.json / interface.json / rules.yml 顶层必须是对象")
        return problems

    if not (isinstance(index.get("requirement_id"), str) and index["requirement_id"].strip()):
        problems.append("index.json: requirement_id 必须是非空字符串")

    # ---- items
    items = index.get("items")
    if not isinstance(items, list) or not items:
        problems.append("index.json: items 必须是非空数组")
        items = []
    item_by_fr: dict[str, dict] = {}
    spec_id_owner: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            problems.append("index.json: items 里有不是对象的条目")
            continue
        fr = item.get("fr")
        if not (isinstance(fr, str) and FR_ID_RE.match(fr)):
            problems.append(f"index.json: items 里的 fr 不是 FR-NNN：{fr!r}")
            continue
        if fr in item_by_fr:
            problems.append(f"index.json: {fr} 出现了多次")
            continue
        item_by_fr[fr] = item
        spec_ids = item.get("spec_ids")
        if not isinstance(spec_ids, list) or not spec_ids:
            problems.append(f"index.json: {fr} 的 spec_ids 必须是非空数组")
            spec_ids = []
        for spec_id in spec_ids:
            if not (isinstance(spec_id, str) and SPEC_ID_RE.match(spec_id)):
                problems.append(f"index.json: {fr} 的 spec_id 不是 S-NNN：{spec_id!r}")
            elif spec_id in spec_id_owner:
                problems.append(f"index.json: spec_id {spec_id} 被 {spec_id_owner[spec_id]} 与 {fr} 同时引用")
            else:
                spec_id_owner[spec_id] = fr
        files = item.get("files")
        if not isinstance(files, list) or not files:
            problems.append(f"index.json: {fr} 的 files 必须是非空数组")
            continue
        for rel in files:
            if not isinstance(rel, str):
                problems.append(f"index.json: {fr} 的 files 里有非字符串")
                continue
            path = (run_dir / rel).resolve()
            if spec_dir.resolve() not in path.parents:
                problems.append(f"index.json: {fr} 的 files 指向 spec 目录之外：{rel}")
            elif not path.is_file():
                problems.append(f"index.json: {fr} 的 files 指向的文件不存在：{rel}")

    # ---- 切片
    slices = index.get("slices")
    if not isinstance(slices, list) or not slices:
        problems.append("index.json: slices 必须是非空数组")
        slices = []
    slice_frs: dict[str, list[str]] = {}
    slice_deps: dict[str, list[str]] = {}
    for slc in slices:
        if not isinstance(slc, dict):
            problems.append("index.json: slices 里有不是对象的条目")
            continue
        sid = slc.get("id")
        if not (isinstance(sid, str) and sid.strip()):
            problems.append(f"index.json: 切片缺少 id：{sid!r}")
            continue
        if sid in slice_frs:
            problems.append(f"index.json: 切片 id 重复：{sid}")
            continue
        frs = slc.get("frs")
        if not isinstance(frs, list) or not frs:
            problems.append(f"index.json: 切片 {sid} 的 frs 必须是非空数组")
            frs = []
        slice_frs[sid] = [fr for fr in frs if isinstance(fr, str)]
        deps = slc.get("depends_on")
        if not isinstance(deps, list):
            problems.append(f"index.json: 切片 {sid} 的 depends_on 必须是数组")
            deps = []
        slice_deps[sid] = [dep for dep in deps if isinstance(dep, str)]

    for sid, deps in slice_deps.items():
        for dep in deps:
            if dep not in slice_frs:
                problems.append(f"index.json: 切片 {sid} 依赖了不存在的切片 {dep!r}")
            elif dep == sid:
                problems.append(f"index.json: 切片 {sid} 依赖了自身")

    seen_fr: dict[str, str] = {}
    for sid, frs in slice_frs.items():
        for fr in frs:
            if fr in seen_fr:
                problems.append(f"index.json: {fr} 同时属于切片 {seen_fr[fr]} 与 {sid}")
            else:
                seen_fr[fr] = sid
            if fr not in item_by_fr:
                problems.append(f"index.json: 切片 {sid} 引用了 items 里没有的 {fr}")
    for fr in item_by_fr:
        if fr not in seen_fr:
            problems.append(f"index.json: {fr} 不属于任何切片")
    graph = {
        slc["id"]: [d for d in (slc.get("depends_on") or []) if isinstance(d, str)]
        for slc in slices
        if isinstance(slc, dict) and isinstance(slc.get("id"), str)
    }
    if _has_cycle(graph):
        problems.append("index.json: 切片依赖存在环")

    # ---- 假设
    assumptions = index.get("assumptions")
    if not isinstance(assumptions, list):
        problems.append("index.json: assumptions 必须是数组")
    else:
        for asm in assumptions:
            if not isinstance(asm, dict):
                problems.append("index.json: assumptions 里有不是对象的条目")
                continue
            if not isinstance(asm.get("id"), str) or not asm["id"].strip():
                problems.append("index.json: assumptions 的条目缺少 id")
            if not isinstance(asm.get("text"), str) or not asm["text"].strip():
                problems.append("index.json: assumptions 的条目缺少 text")

    # ---- 规则
    rule_ids: set[str] = set()
    rule_list = rules.get("rules")
    if not isinstance(rule_list, list):
        problems.append("rules.yml: rules 必须是数组")
        rule_list = []
    for rule in rule_list:
        if not isinstance(rule, dict):
            problems.append("rules.yml: rules 里有不是对象的条目")
            continue
        rid = rule.get("id")
        if not (isinstance(rid, str) and RULE_ID_RE.match(rid)):
            problems.append(f"rules.yml: 规则编号不是 R-NNN 这样的形式：{rid!r}")
        elif rid in rule_ids:
            problems.append(f"rules.yml: 规则编号重复：{rid}")
        else:
            rule_ids.add(rid)
        if not isinstance(rule.get("text"), str) or not rule["text"].strip():
            problems.append(f"rules.yml: {rid} 缺少 text")
        errors = rule.get("errors")
        if not isinstance(errors, list):
            problems.append(f"rules.yml: {rid} 的 errors 必须是数组")
            continue
        for err in errors:
            if not isinstance(err, dict):
                problems.append(f"rules.yml: {rid} 的 errors 里有不是对象的条目")
                continue
            if not is_error_message(err.get("message")):
                problems.append(f"rules.yml: {rid} 的错误信息不是 `error: ` 开头的原句：{err.get('message')!r}")
            if not is_exit_code(err.get("exit")):
                problems.append(f"rules.yml: {rid} 的错误退出码必须是非零整数：{err.get('exit')!r}")

    # ---- 条目
    entry_by_spec_id: dict[str, tuple[str, dict]] = {}
    fr_files: dict[str, set[str]] = {}
    fr_dir = spec_dir / "fr"
    if not fr_dir.is_dir():
        problems.append("缺少 fr/ 目录")
    else:
        for path in sorted(fr_dir.glob("*.yml")):
            data = _load(path, problems, f"fr/{path.name}", yaml.safe_load)
            if not isinstance(data, dict):
                continue
            rel = f"spec/fr/{path.name}"
            if not isinstance(data.get("section"), str):
                problems.append(f"{rel}: 缺少 section")
            if not isinstance(data.get("title"), str):
                problems.append(f"{rel}: 缺少 title")
            entries = data.get("frs")
            if not isinstance(entries, list) or not entries:
                problems.append(f"{rel}: frs 必须是非空数组")
                continue
            for entry in entries:
                if not isinstance(entry, dict):
                    problems.append(f"{rel}: frs 里有不是对象的条目")
                    continue
                problems.extend(f"{rel}: {p}" for p in validate_entry(entry))
                fr = entry.get("fr")
                spec_id = entry.get("spec_id")
                if isinstance(fr, str):
                    fr_files.setdefault(fr, set()).add(rel)
                if isinstance(spec_id, str):
                    if spec_id in entry_by_spec_id:
                        problems.append(f"{rel}: spec_id {spec_id} 重复")
                    else:
                        entry_by_spec_id[spec_id] = (rel, entry)

    for fr, item in item_by_fr.items():
        for spec_id in item.get("spec_ids") or []:
            if spec_id not in entry_by_spec_id:
                problems.append(f"index.json: {fr} 引用的 {spec_id} 在规约正文里不存在")
                continue
            rel = entry_by_spec_id[spec_id][0]
            if rel not in (item.get("files") or []):
                problems.append(f"index.json: {fr} 的 {spec_id} 实际在 {rel}，但 files 里没写")
        if fr not in fr_files:
            problems.append(f"规约正文里没有 {fr} 的条目")

    # ---- 接口目录
    commands = interface.get("commands")
    if not isinstance(commands, list) or not commands:
        problems.append("interface.json: commands 必须是非空数组")
        commands = []
    for command in commands:
        if not isinstance(command, dict):
            problems.append("interface.json: commands 里有不是对象的条目")
            continue
        if not isinstance(command.get("name"), str) or not command["name"].strip():
            problems.append("interface.json: 命令缺少 name")
        if not isinstance(command.get("args"), list):
            problems.append("interface.json: 命令缺少 args 数组")
        if not isinstance(command.get("options"), list):
            problems.append("interface.json: 命令缺少 options 数组")
        else:
            for option in command["options"]:
                if not (isinstance(option, str) and option.startswith("--")):
                    problems.append(f"interface.json: 选项名必须写成 --x：{option!r}")
    errors = interface.get("errors")
    if not isinstance(errors, list):
        problems.append("interface.json: errors 必须是数组")
        errors = []
    for err in errors:
        if not isinstance(err, dict):
            problems.append("interface.json: errors 里有不是对象的条目")
            continue
        if not is_error_message(err.get("message")):
            problems.append(f"interface.json: 错误信息不是 `error: ` 开头的原句：{err.get('message')!r}")
        if not is_exit_code(err.get("exit")):
            problems.append(f"interface.json: 错误退出码必须是非零整数：{err.get('exit')!r}")

    return problems