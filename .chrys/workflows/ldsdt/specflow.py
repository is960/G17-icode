"""Lab 1 需求分析：把需求文档整理成 spec/ 下的规约索引、接口目录与规约正文。

分工：
  - 智能体只负责「读需求、抄原句、给切片起名」，回复 JSON；
  - 本模块负责切分需求小节、校验、派生参数与选项、编号、写盘。
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import yaml
from chrys.workflows import WorkflowValue

from specformat import (
    format_md,
    RULE_ID_RE,
    SLUG_RE,
    check_spec_dir,
    extract_json,
    is_error_message,
    is_exit_code,
    normalize_entry,
    normalize_fr_id,
    parse_command,
)

# 一组最多整理多少个 FR：太大容易漏抄，太小则调用次数与耗时上升
GROUP_FR_LIMIT = 10
# 每个任务最多重做几次（含第一次）
MAX_ATTEMPTS = 2
# 时间闸门：超过这个秒数就不再开新的分组任务
GATE_SECONDS = 660

_HEAD_RE = re.compile(r"^---[ \t]*\n(.*?)\n---[ \t]*\n", re.S)
_FUNC_HEADING_RE = re.compile(r"^#[ \t]*功能需求[ \t]*$(.*?)(?=^#[ \t]|\Z)", re.M | re.S)
_STRICT_FR_RE = re.compile(r"^[-*][ \t]*\*\*(FR-\d{3})\*\*", re.M)
_LOOSE_FR_RE = re.compile(r"\*\*(FR-\d{3})\*\*")


# --------------------------------------------------------------------------- 需求切分


def split_head(requirement: str) -> tuple[dict, str]:
    """需求文档 → (YAML 头部的字典, 去掉头部之后的正文)。"""
    text = requirement.lstrip("\ufeff")
    match = _HEAD_RE.match(text)
    if not match:
        return {}, text
    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        meta = None
    return (meta if isinstance(meta, dict) else {}), text[match.end():]


def _fr_order(text: str) -> list[str]:
    ids = _STRICT_FR_RE.findall(text) or _LOOSE_FR_RE.findall(text)
    ordered: list[str] = []
    for fr in ids:
        if fr not in ordered:
            ordered.append(fr)
    return ordered


def split_sections(block: str) -> list[dict]:
    """把「功能需求」一节按 ## 小节切开。

    小节划分必须恰好是功能需求的一个划分；只要对不上就退回整块单小节，
    宁可少分组，也不能漏 FR。
    """
    if not block.strip():
        return []
    parts = re.split(r"^##[ \t]*", block, flags=re.M)
    sections: list[dict] = []
    head_ids = _fr_order(parts[0])
    if head_ids:
        sections.append({"title": "功能需求", "frs": head_ids, "text": parts[0]})
    for part in parts[1:]:
        title = part.splitlines()[0].strip() if part.splitlines() else ""
        ids = _fr_order(part)
        if ids:
            sections.append({"title": title, "frs": ids, "text": part})

    whole = _fr_order(block)
    flattened = [fr for section in sections for fr in section["frs"]]
    if not whole or flattened != whole:
        return [{"title": "功能需求", "frs": whole, "text": block}]
    return sections


def pack_groups(sections: list[dict]) -> list[list[int]]:
    """按 FR 个数把小节贪心打包成几组，尽量少切分、也不超过上限。"""
    groups: list[list[int]] = []
    current: list[int] = []
    count = 0
    for index, section in enumerate(sections):
        if current and count + len(section["frs"]) > GROUP_FR_LIMIT:
            groups.append(current)
            current, count = [], 0
        current.append(index)
        count += len(section["frs"])
    if current:
        groups.append(current)
    return groups


def lab1_prepare(requirement: str) -> dict:
    """Lab 1 的准备：切小节、打包分组、给每条 FR 分配规约编号。"""
    _, body = split_head(requirement)
    match = _FUNC_HEADING_RE.search(body)
    block = match.group(1) if match else body
    sections = split_sections(block)
    for index, section in enumerate(sections, 1):
        section["key"] = f"s{index}"
    frs = [fr for section in sections for fr in section["frs"]]
    return {
        "frs": frs,
        "sections": sections,
        "groups": pack_groups(sections),
        "spec_ids": {fr: f"S-{index:03d}" for index, fr in enumerate(frs, 1)},
        "entries": {},
        "gi": 0,
        "plan_tries": 0,
        "group_tries": 0,
        "done": False,
        "skip": False,
        "start": time.time(),
        "plan": {"names": {}, "deps": {}, "assumptions": [], "errors": [], "rules": []},
    }


# --------------------------------------------------------------------------- 共用小工具


def _elapsed(state: dict) -> float:
    return time.time() - float(state.get("start") or time.time())


def _normalize_errors(raw) -> tuple[list[dict], list[str]]:
    """把智能体给出的错误列表规范化；返回 (错误列表, 问题列表)。"""
    errors: list[dict] = []
    problems: list[str] = []
    if raw is None:
        return errors, problems
    if not isinstance(raw, list):
        return errors, ["错误清单必须是数组"]
    for item in raw:
        if not isinstance(item, dict):
            problems.append(f"错误清单里有不是对象的条目：{item!r}")
            continue
        message = " ".join(str(item.get("message") or "").split())
        exit_code = item.get("exit")
        if not is_error_message(message):
            problems.append(f"错误信息不是 `error: ` 开头的原句：{message!r}")
        if not is_exit_code(exit_code):
            problems.append(f"错误 {message!r} 的退出码必须是非零整数：{exit_code!r}")
        if is_error_message(message):
            errors.append({"message": message, "exit": exit_code})
    return errors, problems


def _fr_list(frs: list[str]) -> str:
    if not frs:
        return "（无）"
    if len(frs) == 1:
        return frs[0]
    return f"{frs[0]} ~ {frs[-1]}"


def _entry_payload(entry: dict) -> dict:
    """按 FORMAT.md 的字段顺序重排一条条目，避免上游把键序打乱。"""
    return {
        "fr": entry.get("fr"),
        "spec_id": entry.get("spec_id"),
        "notes": entry.get("notes"),
        "commands": list(entry.get("commands") or []),
        "checks": [
            {key: check[key] for key in ("message", "exit", "when") if key in check}
            for check in (entry.get("checks") or [])
        ],
        "output": list(entry.get("output") or []),
    }


def _dump_yaml(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False, width=10 ** 6)
    path.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------- 第一步：规则与切片


PLAN_INSTRUCTIONS = """你在做需求分析的第一步：抽出全局规则与错误清单，并给功能切片起名。

需求文档已经按功能小节切好了，清单见下。请输出四部分：

1. rules：「规则」一节里的每一条（编号形如 R-001；需求用了 NFR-001 这类别的编号就照抄，不要改写编号）。
   - text：用一到两句话复述这条规则。
   - errors：该规则里写出的每一个错误，message 原样抄写（含 error: 前缀），exit 是文档写明的退出码。
     规则没有写出错误时给空数组。规则里如果用好几种句式写错误（例如「员工不存在：`error: ...`」），也要抄出来。
2. errors：把整份文档里出现的**所有**错误再汇总一遍（不分章节，功能需求里的和规则一节里的都要）。
   这一步与第 1 步有意重复，用来交叉核对，不要因为重复就省略。
3. slices：给清单里每个小节起一个英文小写短名（如 readers、catalog），并写出它依赖哪些小节。
   - name 只能用小写字母、数字、连字符，不要空格与中文。
   - depends_on 用清单里的 key 表示，例如 ["s1"]；没有依赖给空数组。依赖不能成环。
4. assumptions：需求没有写清楚、需要假定做法的地方，最多 5 条；没有就写空数组。

抄写错误的硬性要求：
- 只收针对某个输入的具体报错；只说明输出格式、不指向具体输入的写法（如「错误信息一律写成 error: <说明>」）不算一条错误，rules 的 errors 与第 2 步的 errors 都不要收；
- message 必须是文档里的原句，连开头的 `error: ` 和冒号后的空格一起抄；
- 会随输入变化的部分在文档里已经写成 <...>，保持原样，不要换成具体值，也不要自己发明占位符；
- exit 必须是数字，不能写成「退出码 4」这样的字符串。

只回复一个 JSON 对象，不要代码块、不要前言、不要解释。形状：

{
  "slices": [{"key": "s1", "name": "readers", "depends_on": []}],
  "rules": [{"id": "R-001", "text": "……", "errors": [{"message": "error: ...", "exit": 2}]}],
  "errors": [{"message": "error: ...", "exit": 2}],
  "assumptions": [{"text": "……", "related": ["FR-001"]}]
}"""


def plan_brief(value: WorkflowValue) -> WorkflowValue:
    """第一步的提示：整份需求 + 小节清单 + 上一轮的问题。"""
    state = dict(value.data or {})
    state["plan_tries"] = int(state.get("plan_tries") or 0) + 1
    listing = "\n".join(
        f"{section['key']} = {section['title']}（{_fr_list(section['frs'])}）"
        for section in state.get("sections") or []
    )
    parts = [PLAN_INSTRUCTIONS, "小节清单：\n" + listing]
    if state.get("feedback"):
        parts.append("上一轮的回复有问题，请修正后重新输出完整的 JSON：\n" + str(state["feedback"]))
    parts.append("===== 需求文档开始 =====\n" + str(state.get("requirement") or "") + "\n===== 需求文档结束 =====")
    return WorkflowValue(text="\n\n".join(parts), data=state)


def plan_check(value: WorkflowValue) -> WorkflowValue:
    """解析第一步的 JSON，校验并写入 spec/rules.yml。"""
    state = dict(value.data or {})
    sections: list[dict] = list(state.get("sections") or [])
    keys = [section["key"] for section in sections]
    problems: list[str] = []
    names: dict[str, str] = {key: f"sec{key[1:]}" for key in keys}
    deps: dict[str, list[str]] = {key: [] for key in keys}
    rules: list[dict] = []
    errors: list[dict] = []
    assumptions: list[dict] = []

    data = extract_json(value.text or "")
    if not isinstance(data, dict):
        problems.append("回复里没有找到 JSON 对象")
    else:
        raw_slices = data.get("slices")
        if not isinstance(raw_slices, list):
            problems.append("slices 必须是数组")
        else:
            seen: set[str] = set()
            used_names: set[str] = set()
            for item in raw_slices:
                if not isinstance(item, dict):
                    problems.append(f"slices 里有不是对象的条目：{item!r}")
                    continue
                key = str(item.get("key") or "").strip()
                if key not in keys:
                    problems.append(f"slices 里的 key 必须是清单里的 key，收到：{key!r}")
                    continue
                if key in seen:
                    problems.append(f"slices 里 {key} 出现了多次")
                    continue
                seen.add(key)
                name = str(item.get("name") or "").strip().lower().replace(" ", "-")
                if not SLUG_RE.match(name) or name in used_names:
                    problems.append(f"{key} 的 name 必须是小写英文短名且不重复，收到：{name!r}")
                else:
                    names[key] = name
                    used_names.add(name)
                raw_deps = item.get("depends_on") or []
                if not isinstance(raw_deps, list):
                    problems.append(f"{key} 的 depends_on 必须是数组")
                    continue
                for dep in raw_deps:
                    dep_key = str(dep).strip()
                    if dep_key not in keys:
                        problems.append(f"{key} 依赖了不存在的 key：{dep_key!r}")
                    elif dep_key == key:
                        problems.append(f"{key} 不能依赖自身")
                    elif dep_key not in deps[key]:
                        deps[key].append(dep_key)
            missing_keys = [key for key in keys if key not in seen]
            if missing_keys:
                problems.append("slices 里缺少这些小节的 key：" + "、".join(missing_keys))

        raw_rules = data.get("rules")
        if not isinstance(raw_rules, list):
            problems.append("rules 必须是数组")
        else:
            seen_rules: set[str] = set()
            for item in raw_rules:
                if not isinstance(item, dict):
                    problems.append(f"rules 里有不是对象的条目：{item!r}")
                    continue
                rid = str(item.get("id") or "").strip().upper()
                if not RULE_ID_RE.match(rid):
                    problems.append(f"规则编号必须是 R-NNN 这样的形式：{rid!r}")
                    continue
                if rid in seen_rules:
                    problems.append(f"规则编号重复：{rid}")
                    continue
                seen_rules.add(rid)
                rule_errors, rule_problems = _normalize_errors(item.get("errors"))
                problems.extend(f"{rid}：{problem}" for problem in rule_problems)
                rules.append({
                    "id": rid,
                    "text": " ".join(str(item.get("text") or "").split()) or rid,
                    "errors": rule_errors,
                })

        errors, error_problems = _normalize_errors(data.get("errors"))
        problems.extend(error_problems)

        raw_assumptions = data.get("assumptions") or []
        if not isinstance(raw_assumptions, list):
            problems.append("assumptions 必须是数组")
        else:
            for item in raw_assumptions:
                if not isinstance(item, dict):
                    problems.append(f"assumptions 里有不是对象的条目：{item!r}")
                    continue
                text = " ".join(str(item.get("text") or "").split())
                if not text:
                    problems.append("assumptions 的条目缺少 text")
                    continue
                related = [fr for fr in (normalize_fr_id(x) for x in (item.get("related") or [])) if fr]
                assumptions.append({"text": text, "related": related})
            if len(assumptions) > 5:
                problems.append("assumptions 最多 5 条")
                assumptions = assumptions[:5]

    # 依赖成环就地打断，保证最终切片一定合法
    if _depends_cycle(deps):
        problems.append("slices 的依赖存在环")
        deps = {key: [] for key in keys}

    state["plan"] = {
        "names": names,
        "deps": deps,
        "assumptions": assumptions,
        "errors": errors,
        "rules": rules,
    }
    run_dir = Path(state["run_dir"])
    _dump_yaml(run_dir / "spec" / "rules.yml", {
        "requirement": state.get("requirement_id") or "",
        "rules": rules,
    })

    ok = not problems or int(state.get("plan_tries") or 0) >= MAX_ATTEMPTS
    if ok:
        text = f"全局规则 {len(rules)} 条，错误清单 {len(errors)} 条，切片 {len(names)} 个。"
    else:
        text = "第 %d 轮不合格：%s" % (state.get("plan_tries") or 0, "；".join(problems))
    return WorkflowValue(text=text, data={**state, "ok": ok, "feedback": "\n".join(problems)})


def _depends_cycle(deps: dict[str, list[str]]) -> bool:
    state: dict[str, int] = {}

    def visit(node: str) -> bool:
        if state.get(node) == 1:
            return True
        if state.get(node) == 2:
            return False
        state[node] = 1
        if any(visit(dep) for dep in deps.get(node, [])):
            return True
        state[node] = 2
        return False

    return any(visit(node) for node in list(deps))


# --------------------------------------------------------------------------- 第二步：逐条整理 FR


GROUP_INSTRUCTIONS = """你在做需求分析的第二步：把给定的功能需求（FR）整理成结构化条目。

对清单里的**每一条** FR 输出一个对象：

- fr：FR 编号，原样抄。
- notes（必填）：用一两句话说明这条需求到底要求什么，包括状态变化、排序规则、单复数、
  单位、边界条件等说明性细节。不能为空，也不能只重复标题。
- commands：这条 FR 写出的命令行，原样抄写，去掉程序名（如 lib、ts）；
  保留 <...> 占位符与 [ ] 可选写法。一条 FR 写了几条命令就抄几条；纯定义型的 FR 给空数组。
- checks：这条 FR 写出的每一个错误各一条，按文档里出现的顺序。
  每条写成 {"message": 原句, "exit": 退出码数字, "when": 什么情况下报这个错}。
  when 可以省略；message 必须含 error: 前缀并原样抄写。
  规则一节里的通用错误（非法日期、非法编号、字段为空等）不要在这里重复。
- output：这条 FR 写出的输出行，原样抄写，一条一行；没有输出给空数组。
  输出行带条件时，条件写进 notes，output 里只留格式本身。

硬性要求：
- 一条 FR 里出现几次「报错」「错误」「否则报错」，就要有几条 checks；
- 不要合并 FR，不要遗漏清单里的 FR，也不要多写清单之外的 FR；
- 不要改写错误原文、不要替换占位符、不要给错误补解释。

只回复一个 JSON 对象，不要代码块、不要前言、不要解释。形状：

{"frs": [{"fr": "FR-001", "notes": "……", "commands": ["demo add <名称> [--flag]"],
          "checks": [{"message": "error: ...", "exit": 3, "when": "……"}],
          "output": ["Added <名称>"]}]}"""


def _render_plan(plan: dict) -> str:
    rules = plan.get("rules") or []
    if not rules:
        return "（需求文档里没有可抽取的全局规则）"
    lines = []
    for rule in rules:
        lines.append(f"- {rule['id']}：{rule['text']}")
        for err in rule["errors"]:
            lines.append(f"    错误：{err['message']}（退出码 {err['exit']}）")
    return "\n".join(lines)


def group_brief(value: WorkflowValue) -> WorkflowValue:
    """第二步的提示：只给本组小节 + 全局规则 + 上一轮的问题。"""
    state = dict(value.data or {})
    groups: list[list[int]] = list(state.get("groups") or [])
    index = int(state.get("gi") or 0)
    if index >= len(groups) or _elapsed(state) > float(state.get("gate_seconds") or GATE_SECONDS):
        state["skip"] = True
        state["done"] = True
        return WorkflowValue(text="", data=state)

    state["skip"] = False
    state["group_tries"] = int(state.get("group_tries") or 0) + 1
    sections: list[dict] = list(state.get("sections") or [])
    group = groups[index]
    expected = [fr for position in group for fr in sections[position]["frs"]]

    parts = [
        GROUP_INSTRUCTIONS,
        "本次要整理的 FR：" + "、".join(expected),
        "全局规则（已经整理好，不要在 checks 里重复）：\n" + _render_plan(state.get("plan") or {}),
    ]
    if state.get("feedback"):
        parts.append("上一轮的回复有问题，请修正后重新输出完整的 JSON：\n" + str(state["feedback"]))
    body = "\n\n".join(f"## {sections[position]['title']}\n{sections[position]['text']}" for position in group)
    parts.append("===== 需求文档（本次要整理的小节）=====\n" + body + "\n===== 结束 =====")
    return WorkflowValue(text="\n\n".join(parts), data=state)


def group_check(value: WorkflowValue) -> WorkflowValue:
    """解析第二步的 JSON，校验本组条目并写盘；不合格就地重做本组。"""
    state = dict(value.data or {})
    if state.get("skip"):
        state["done"] = True
        return WorkflowValue(text="时间预算用尽，跳过剩余分组。", data=state)

    sections: list[dict] = list(state.get("sections") or [])
    groups: list[list[int]] = list(state.get("groups") or [])
    index = int(state.get("gi") or 0)
    tries = int(state.get("group_tries") or 0)
    group = groups[index]
    expected = [fr for position in group for fr in sections[position]["frs"]]

    program_name = str(state.get("command_name") or "")
    spec_ids: dict[str, str] = dict(state.get("spec_ids") or {})
    entries: dict[str, dict] = dict(state.get("entries") or {})
    problems: list[str] = []
    fresh: dict[str, dict] = {}

    data = extract_json(value.text or "")
    if not isinstance(data, dict) or not isinstance(data.get("frs"), list):
        problems.append("回复里没有找到含 frs 数组的 JSON 对象")
    else:
        for raw in data["frs"]:
            if not isinstance(raw, dict):
                problems.append(f"frs 里有不是对象的条目：{raw!r}")
                continue
            fr = normalize_fr_id(raw.get("fr"))
            if fr is None:
                problems.append(f"无法识别的 FR 编号：{raw.get('fr')!r}")
                continue
            if fr not in expected:
                problems.append(f"{fr} 不属于本次要整理的 FR")
                continue
            if fr in fresh:
                problems.append(f"{fr} 出现了多次")
                continue
            entry, entry_problems = normalize_entry(raw, fr, spec_ids.get(fr, ""), program_name)
            if entry_problems:
                problems.extend(entry_problems)
                continue
            fresh[fr] = entry

    missing = [fr for fr in expected if fr not in fresh]
    if missing:
        problems.append("这些功能需求没有整理：" + "、".join(missing))

    ok = not problems
    if ok or tries >= MAX_ATTEMPTS:
        entries.update(fresh)
        run_dir = Path(state["run_dir"])
        names: dict[str, str] = dict((state.get("plan") or {}).get("names") or {})
        for position in group:
            section = sections[position]
            name = names.get(section["key"]) or f"sec{section['key'][1:]}"
            payload = {
                "section": name,
                "title": section["title"],
                "frs": [_entry_payload(entries[fr]) for fr in section["frs"] if fr in entries],
            }
            _dump_yaml(run_dir / "spec" / "fr" / f"{name}.yml", payload)
        state["gi"] = index + 1
        state["group_tries"] = 0
        state["entries"] = entries
        done = state["gi"] >= len(groups)
        state["done"] = done
        text = "第 %d 组完成（%s）。" % (index + 1, "、".join(expected)) if ok else \
            "第 %d 组重做次数用尽，已按现有条目落盘。" % (index + 1)
        return WorkflowValue(text=text, data={**state, "feedback": ""})

    return WorkflowValue(
        text="本组不合格：%s" % "；".join(problems),
        data={**state, "feedback": "\n".join(problems), "done": False},
    )


# --------------------------------------------------------------------------- 收尾：派生索引与接口目录


def _add_error(pool: dict, message: str, exit_code: int, command: str, frs: list[str]) -> None:
    """按「错误原文 + 退出码」归并错误，并记下它出现过的命令。"""
    key = (message, exit_code)
    item = pool.get(key)
    if item is None:
        item = pool[key] = {"message": message, "exit": exit_code, "frs": [], "commands": set()}
    item["commands"].add(command)
    for fr in frs:
        if fr not in item["frs"]:
            item["frs"].append(fr)


def build_interface(state: dict) -> dict:
    """由规约条目派生接口目录：命令从命令模板分词得到，错误取三处的并集。"""
    program_name = str(state.get("command_name") or "")
    plan = state.get("plan") or {}
    frs: list[str] = list(state.get("frs") or [])
    entries: dict[str, dict] = dict(state.get("entries") or {})

    commands: list[dict] = []
    by_name: dict[str, dict] = {}
    errors: dict[tuple, dict] = {}

    for rule in plan.get("rules") or []:
        for err in rule["errors"]:
            _add_error(errors, err["message"], err["exit"], "*", [rule["id"]])
    for err in plan.get("errors") or []:
        _add_error(errors, err["message"], err["exit"], "*", [])

    for fr in frs:
        entry = entries.get(fr)
        if not entry:
            continue
        parsed = [parse_command(template, program_name) for template in entry["commands"]]
        for name, args, options in parsed:
            if not name:
                continue
            if name in by_name:
                existing = by_name[name]
                if fr not in existing["frs"]:
                    existing["frs"].append(fr)
                if len(args) > len(existing["args"]):
                    existing["args"] = args
                for option in options:
                    if option not in existing["options"]:
                        existing["options"].append(option)
                continue
            command = {"name": name, "args": args, "options": options, "frs": [fr]}
            by_name[name] = command
            commands.append(command)
        command_label = parsed[0][0] if len(parsed) == 1 and parsed[0][0] else "*"
        for check in entry["checks"]:
            _add_error(errors, check["message"], check["exit"], command_label, [fr])

    return {
        "requirement_id": state.get("requirement_id") or "",
        "commands": commands,
        "errors": [
            {
                "command": next(iter(item["commands"])) if len(item["commands"]) == 1 else "*",
                "message": item["message"],
                "exit": item["exit"],
                "frs": item["frs"],
            }
            for item in errors.values()
        ],
    }


def spec_finalize(value: WorkflowValue) -> WorkflowValue:
    """补齐没生成的条目，写出 index.json、interface.json 与 FORMAT.md。"""
    state = dict(value.data or {})
    run_dir = Path(state["run_dir"])
    spec_dir = run_dir / "spec"
    spec_dir.mkdir(parents=True, exist_ok=True)

    sections: list[dict] = list(state.get("sections") or [])
    plan = state.get("plan") or {}
    names: dict[str, str] = dict(plan.get("names") or {})
    deps: dict[str, list[str]] = dict(plan.get("deps") or {})
    spec_ids: dict[str, str] = dict(state.get("spec_ids") or {})
    entries: dict[str, dict] = dict(state.get("entries") or {})

    file_of: dict[str, str] = {}
    for section in sections:
        name = names.get(section["key"]) or f"sec{section['key'][1:]}"
        names[section["key"]] = name
        rel = f"spec/fr/{name}.yml"
        payload_frs = []
        for fr in section["frs"]:
            entry = entries.get(fr)
            if not entry:
                entry = {
                    "fr": fr,
                    "spec_id": spec_ids.get(fr, ""),
                    "notes": "该条目未能在时间预算内生成，需要人工补写。",
                    "commands": [],
                    "checks": [],
                    "output": [],
                }
                entries[fr] = entry
            payload_frs.append(_entry_payload(entry))
            file_of[fr] = rel
        _dump_yaml(spec_dir / "fr" / f"{name}.yml", {
            "section": name,
            "title": section["title"],
            "frs": payload_frs,
        })
    state["entries"] = entries

    items = [
        {"fr": fr, "spec_ids": [spec_ids[fr]], "files": [file_of[fr]]}
        for fr in state.get("frs") or []
        if fr in file_of and fr in spec_ids
    ]
    slices = []
    for section in sections:
        name = names[section["key"]]
        depends_on = [names[dep] for dep in deps.get(section["key"], []) if dep in names and dep != section["key"]]
        slices.append({"id": name, "frs": list(section["frs"]), "depends_on": depends_on})
    assumptions = []
    for index, item in enumerate(plan.get("assumptions") or [], 1):
        entry = {"id": f"ASM-{index}", "text": item["text"]}
        if item.get("related"):
            entry["related"] = list(item["related"])
        assumptions.append(entry)

    (spec_dir / "index.json").write_text(
        json.dumps({
            "requirement_id": state.get("requirement_id") or "",
            "items": items,
            "assumptions": assumptions,
            "slices": slices,
        }, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (spec_dir / "interface.json").write_text(
        json.dumps(build_interface(state), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (spec_dir / "FORMAT.md").write_text(format_md(state.get("requirement_id") or ""), encoding="utf-8")

    problems = check_spec_dir(spec_dir)
    if problems:
        text = "spec/ 已生成，但仍有 %d 个问题：%s" % (len(problems), "；".join(problems[:8]))
    else:
        text = "spec/ 已生成：%d 条功能需求，%d 个切片。" % (len(items), len(slices))
    return WorkflowValue(text=text, data={**state, "done": True, "spec_problems": problems})

