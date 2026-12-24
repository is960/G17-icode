"""Lab 4 测试模块：测试设计、合并校验、运行、分诊与迭代修复。

链路（对应 design-choices.yaml 的 D4.1–D4.5）：
    setup（读规约与设计，建立 tests/）
    → 8 路窄目标测试设计（边界值、错误优先级、状态序列、输出格式、功能交叉各拆窄目标），
      每波 4 路并行，每路独立校验重做
    → merge（去重、去掉验收场景副本、重新编号、截到 80 条、检查 FR 覆盖）
    → 迭代：安装一次并复用 → 跑验收 + 生成场景 → 机械分诊 → 歧义按同因分组交分诊智能体
             → 同一轮先修场景（只动 tests/）再修实现（只动 repo/）→ 逐段哈希审计 → 保留最好版本
             → 首轮结束后做一次覆盖补缺（补没有场景的 FR 与未断言的错误文本）
    → 收尾：恢复验收通过数最高的仓库与最后一份合法场景文件

分工：Python 只做格式校验、合并去重、运行与统计、按规则分诊、保存/恢复版本。
场景的步骤与期望、以及代码修复全部由智能体完成。不导入课程工具包 ldsdt_kit。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

import yaml

from chrys.workflows import WorkflowValue

from implflow import (
    HELP_TIMEOUT,
    IGNORED_COPY,
    INSTALL_TIMEOUT,
    STEP_TIMEOUT,
    VENV_TIMEOUT,
    _call,
    _check_step,
    _command_block,
    _command_owners,
    _conformance,
    _dispatch_problems,
    _entry_problems,
    _entry_traceback,
    _elapsed,
    _error_block,
    _interface_json,
    _load_entries,
    _load_manifest,
    _load_rules,
    _load_run_spec,
    _manifest_paths,
    _output_block,
    _parser_rel,
    _readme,
    _remaining,
    _room_for,
    _rules_block,
    _spec_slice,
    _step_command,
    _task_frs,
    _venv_python,
    parse_scenarios,
)
from specformat import extract_json

# --------------------------------------------------------------------------- 上限与预算

TEST_METHODS = 12           # 测试设计路数：12 个窄目标（一次回复必须小到能在单请求时限内写完）
TEST_ATTEMPTS = 2           # 每路最多写几次（含第一次）
MAX_SCENARIOS = 80
SOFT_SCENARIOS = 4          # 每路的目标上限：一条窄目标只写 4 条场景，单次输出远低于模型单请求时限
MAX_STEPS = 20
MAX_FIX_ROUNDS = 5          # 最多修复 5 轮
TEST_FINISH_RESERVE = 420   # 收尾：恢复版本、写 report、格式终检（留足余量，避免最后一轮修复被超时打断）
MAX_COVERAGE_TARGETS = 8    # 补缺一轮最多写多少条目标（一次回复也要能在单请求时限内写完）

TEST_DESIGN_COST = 300      # 一路测试设计的典型墙钟：只用于「补缺 / 再开一轮」的闸门
RUN_COST = 180              # 跑一遍验收 + 生成场景的典型墙钟
TRIAGE_COST = 120
TRIAGE_GROUPS = 6           # 分诊一轮最多看几组「同因」失败：同组共用一条判定（多了模型推演太长会超单请求时限）
TRIAGE_LIMIT = 4            # 一轮最多让测试修复者改几条场景：实测每条要 2–3 分钟（重写整条步骤序列）
FIX_COST = 330
INLINE_FILES_LIMIT = 16000  # 附进实现修复 brief 的代码总字符上限：一次 read_file 就是一次完整往返

EXPECT_KEYS = {
    "exit", "stdout_contains", "stdout_not_contains",
    "stdout_regex", "stderr_nonempty", "stderr_contains",
}
LIST_KEYS = {"stdout_contains", "stdout_not_contains", "stderr_contains"}
TRACEBACK_RE = re.compile(
    r"Traceback|ImportError|ModuleNotFoundError|NameError|AttributeError|TypeError|SyntaxError"
)

# --------------------------------------------------------------------------- 场景格式


def _rel_path(name: str) -> bool:
    path = PurePosixPath(str(name or "").replace("\\", "/"))
    return bool(path.parts) and not path.is_absolute() and ".." not in path.parts


def _validate_scenario(item, where: str) -> tuple[dict | None, list[str]]:
    """一个场景条目 → (规范化场景, 问题列表)。只做格式检查，不生成也不改写任何内容。"""
    if not isinstance(item, dict):
        return None, [f"{where} 不是对象：{item!r}"]
    problems: list[str] = []

    sid = item.get("id")
    if not isinstance(sid, str) or not sid.strip():
        hint = "，YAML 会把它读成数字，必须加引号" if isinstance(sid, int) else ""
        problems.append(f"{where} 的 id 必须有且是字符串{hint}")

    covers = item.get("covers") or []
    if not isinstance(covers, list) or any(not isinstance(fr, str) for fr in covers):
        problems.append(f"{where} 的 covers 必须是字符串列表")

    extra_top = sorted(set(item) - {"id", "covers", "files", "steps"})
    if extra_top:
        problems.append(f"{where} 有未知字段 {extra_top}；场景只允许 id、covers、files、steps")

    files = item.get("files") or {}
    if not isinstance(files, dict):
        problems.append(f"{where} 的 files 必须是「文件名 → 字符串」的对象")
        files = {}
    norm_files: dict[str, str] = {}
    for name, content in files.items():
        if not _rel_path(name):
            problems.append(f"{where} 的 files 键 {name!r} 必须是工作目录内的相对路径")
            continue
        if not isinstance(content, str):
            problems.append(f"{where} 的 files[{name!r}] 内容必须是字符串（多行用 |）")
            continue
        norm_files[str(name)] = content

    steps = item.get("steps")
    if not isinstance(steps, list) or not steps:
        return None, problems + [f"{where} 的 steps 必须是非空列表"]
    if len(steps) > MAX_STEPS:
        problems.append(f"{where} 有 {len(steps)} 步，超过上限 {MAX_STEPS}")

    norm_steps: list[dict] = []
    unknown: list[str] = []
    checked = 0
    for index, step in enumerate(steps, 1):
        label = f"{where} 第 {index} 步"
        if not isinstance(step, dict):
            problems.append(f"{label} 不是对象")
            continue
        extra = sorted(set(step) - {"run", "expect"})
        if extra:
            hint = ""
            if "files" in extra:
                hint = "；files 要写在场景顶层（一次建好），需要中途换内容就用不同文件名或拆成多个场景"
            problems.append(
                f"{label} 有未知字段 {extra}；一步只允许 run 与 expect，没有 write_file 步骤{hint}")
        run = step.get("run")
        if not isinstance(run, list) or not run:
            problems.append(
                f"{label} 的 run 必须是非空参数列表（准备输入文件用场景顶层的 files，不要写 write_file 步骤）")
            continue
        args: list[str] = []
        bad = False
        for arg in run:
            if not isinstance(arg, str):
                problems.append(f"{label} 的参数 {arg!r} 不是字符串，YAML 会把它读成 {type(arg).__name__}；请加引号")
                bad = True
            else:
                args.append(arg)
        expect = step.get("expect")
        if expect is None:
            expect = {}
        if not isinstance(expect, dict):
            problems.append(f"{label} 的 expect 必须是对象")
            expect = {}
        for key, value in expect.items():
            if key not in EXPECT_KEYS:
                problems.append(f"{label} 的 expect 字段 {key!r} 不在允许的六个字段里")
                unknown.append(key)
                continue
            if key in LIST_KEYS:
                if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
                    problems.append(f"{label} 的 {key} 必须是字符串列表（只有一项也要写 ['...']）")
                    unknown.append(key)
            elif key == "exit":
                if not (isinstance(value, int) or value == "nonzero"):
                    problems.append(f"{label} 的 exit 必须是整数或 'nonzero'")
                    unknown.append(key)
            elif key == "stdout_regex":
                if not isinstance(value, str):
                    problems.append(f"{label} 的 stdout_regex 必须是单个字符串（不是列表，用单引号）")
                    unknown.append(key)
            elif key == "stderr_nonempty":
                if not isinstance(value, bool):
                    problems.append(f"{label} 的 stderr_nonempty 必须是 true/false")
                    unknown.append(key)
        # 机械检查：字面量 \t/\n、自相矛盾的断言、非法正则
        for key in ("stdout_contains", "stdout_not_contains", "stderr_contains"):
            for value in expect.get(key) or []:
                if isinstance(value, str) and ("\\t" in value or "\\n" in value):
                    problems.append(
                        f"{label} 的 {key} 里 {value!r} 含的是反斜杠加字母（两个字符），YAML 单引号不会转义；"
                        '要表示制表符或换行就写真实字符或用双引号，例如 "a.txt\\t0"')
        contains = [v for v in expect.get("stdout_contains") or [] if isinstance(v, str) and v]
        for value in expect.get("stdout_not_contains") or []:
            if isinstance(value, str) and value:
                hit = next((item for item in contains if value in item), None)
                if hit is not None:
                    problems.append(
                        f"{label} 的 stdout_not_contains {value!r} 是 stdout_contains {hit!r} 的一部分，两条断言自相矛盾")
        regex = expect.get("stdout_regex")
        if isinstance(regex, str):
            try:
                re.compile(regex)
            except re.error as exc:
                problems.append(f"{label} 的 stdout_regex 不是合法正则：{exc}")
                unknown.append("stdout_regex")
        if bad:
            continue
        if expect:
            checked += 1
        norm_steps.append({"run": args, "expect": expect})

    if unknown:
        return None, problems
    if checked == 0:
        problems.append(f"{where} 至少要有一处写 expect 的步骤（只查退出码很难发现缺陷）")
    if not norm_steps:
        return None, problems
    scenario = {
        "id": str(sid).strip() if isinstance(sid, str) else "",
        "covers": [str(fr) for fr in covers],
        "files": norm_files,
        "steps": norm_steps,
    }
    return scenario, problems


def _load_scenarios_file(path: Path, unique: bool = True) -> tuple[list[dict], list[str]]:
    """读一份「直接写 YAML」的场景文件；返回 (合法场景, 问题列表)。"""
    if not path.is_file():
        return [], [f"文件不存在：{path}"]
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except ValueError as exc:  # 未加引号的非法日期（如 2026-02-30）在 YAML 解析阶段就会抛 ValueError
        return [], [f"YAML 里的日期/时刻值要加引号（如 '2026-02-30'），当前无法解析：{exc}"]
    except (OSError, yaml.YAMLError) as exc:
        return [], [f"不是合法的 YAML：{exc}"]
    if not isinstance(data, list):
        return [], ["文件内容必须是 YAML 列表（每个场景一个对象，外面不要代码块标记）"]

    scenarios: list[dict] = []
    problems: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(data, 1):
        scenario, issues = _validate_scenario(item, f"第 {index} 个场景")
        problems.extend(issues)
        if scenario is None:
            continue
        if unique and scenario["id"]:
            if scenario["id"] in seen:
                problems.append(f"id {scenario['id']} 重复")
            seen.add(scenario["id"])
        scenarios.append(scenario)
    return scenarios, problems


def _scenario_key(scenario: dict) -> str:
    return json.dumps({"files": scenario["files"], "steps": scenario["steps"]},
                      sort_keys=True, ensure_ascii=False)


def _dump_scenarios(scenarios: list[dict]) -> str:
    rows: list[dict] = []
    for scenario in scenarios:
        row = {"id": scenario["id"], "covers": list(scenario.get("covers") or [])}
        if scenario.get("files"):
            row["files"] = scenario["files"]
        row["steps"] = scenario["steps"]
        rows.append(row)
    return yaml.safe_dump(rows, allow_unicode=True, sort_keys=False, default_flow_style=False)


def _merge_scenarios(parts: list[dict], acceptance: list[dict],
                     cap: int = MAX_SCENARIOS) -> tuple[list[dict], list[str]]:
    """合并各路场景：去重、去掉验收场景的副本、重新编号、截断。"""
    notes: list[str] = []
    seen: set[str] = set()
    copies = {_scenario_key(sc) for sc in acceptance}
    merged: list[dict] = []
    for scenario in parts:
        key = _scenario_key(scenario)
        if key in copies:
            notes.append(f"{scenario['id']} 与验收场景相同，已去掉")
            continue
        if key in seen:
            notes.append(f"{scenario['id']} 与前一条重复，已去掉")
            continue
        seen.add(key)
        merged.append(scenario)

    if len(merged) > cap:
        merged.sort(key=lambda sc: (-len(sc["covers"]), -len(sc["steps"])))
        notes.append(f"场景超过 {cap} 条，按覆盖数与步数保留前 {cap} 条")
        merged = merged[:cap]

    for index, scenario in enumerate(merged, 1):
        scenario["id"] = f"T-{index:03d}"
    return merged, notes


def _fr_coverage(scenarios: list[dict], frs: list[str]) -> tuple[list[str], list[str]]:
    known = {str(fr) for fr in frs}
    covered = {fr for sc in scenarios for fr in sc["covers"] if fr in known}
    gaps = [fr for fr in frs if fr not in covered]
    return gaps, sorted(covered)


_ERROR_PLACEHOLDER = re.compile(r"<[^>]+>")


def _expect_texts(expect) -> list[str]:
    if isinstance(expect, dict):
        return [text for value in expect.values() for text in _expect_texts(value)]
    if isinstance(expect, list):
        return [text for value in expect for text in _expect_texts(value)]
    return [expect.strip()] if isinstance(expect, str) else []


def _error_pattern(message: str) -> re.Pattern:
    """把错误原文里的 <占位符> 当作通配，再与场景里的期望字符串整行匹配。"""
    parts = [re.escape(part) for part in _ERROR_PLACEHOLDER.split(message)]
    return re.compile("^" + ".+?".join(parts) + "$")


def _error_gaps(state: dict, scenarios: list[dict]) -> list[dict]:
    """错误清单里还没有任何场景断言过的错误文本；供补缺一路定向补场景。"""
    errors = [error for error in _interface_json(state).get("errors") or []
              if isinstance(error, dict) and error.get("message")]
    texts = [text for scenario in scenarios for step in scenario.get("steps") or []
             for text in _expect_texts(step.get("expect") or {})]
    gaps: list[dict] = []
    for error in errors:
        message = str(error["message"])
        pattern = _error_pattern(message)
        if any(text == message or pattern.search(text) for text in texts):
            continue
        gaps.append({"frs": [str(fr) for fr in error.get("frs") or []],
                     "command": str(error.get("command") or "*"),
                     "message": message, "exit": error.get("exit")})
    return gaps


def _rule_list(state: dict) -> list[dict]:
    """全局规则清单（R-xxx）：优先用需求分析结果，缺失时读 spec/rules.yml。"""
    rules = [rule for rule in ((state.get("plan") or {}).get("rules") or []) if isinstance(rule, dict)]
    if not rules:
        rules = [rule for rule in _load_rules(Path(state["run_dir"])) if isinstance(rule, dict)]
    return rules


def _rule_gaps(state: dict, scenarios: list[dict]) -> list[str]:
    """全局规则里还没有任何场景在 covers 里声明断言过的编号。

    以 expect 断言为准：只有写了 expect 的场景才算数，不能只贴 FR 标签。
    """
    asserted = {
        str(item) for scenario in scenarios
        if any(step.get("expect") for step in scenario.get("steps") or [])
        for item in scenario.get("covers") or []
    }
    return [str(rule["id"]) for rule in _rule_list(state)
            if rule.get("id") and str(rule["id"]) not in asserted]


def _focused_entries(state: dict, focus: tuple[str, ...], limit: int = 8) -> list[str]:
    """这一路方法最相关的规约条目编号（按命中次数取前几条）；一条都匹配不上时退回全部条目。"""
    entries = dict(state.get("entries") or {})
    scored: list[tuple[int, str]] = []
    for fr, entry in entries.items():
        text = json.dumps(entry, ensure_ascii=False)
        score = sum(text.count(word) for word in focus)
        if score:
            scored.append((score, fr))
    if not scored:
        return list(entries)
    scored.sort(key=lambda item: (-item[0], item[1]))
    picked = {fr for _, fr in scored[:limit]}
    return [fr for fr in entries if fr in picked]


def _write_scenarios(path: Path, scenarios: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(_dump_scenarios(scenarios), encoding="utf-8")
    tmp.replace(path)


# --------------------------------------------------------------------------- 安装与运行


_VENVS: dict[str, Path] = {}


def _venv(state: dict) -> Path:
    """目标仓库的运行环境放在仓库外的临时目录：runs/lab* 下的内容要随提交进入 git，
    虚拟环境有几十兆且带绝对路径，不能混进去。同一进程内复用，避免每轮重装。"""
    key = str(Path(state["run_dir"]).resolve())
    cached = _VENVS.get(key)
    if cached is None:
        cached = Path(tempfile.mkdtemp(prefix="ldsdt-venv-"))
        _VENVS[key] = cached
    return cached


def _ensure_venv(path: Path) -> str:
    """建立（或复用）一个干净的 Python 3.12 虚拟环境；返回问题描述。"""
    python = _venv_python(path)
    if python.exists():
        return ""
    uv = shutil.which("uv")
    cmd = ([uv, "venv", "--seed", "--python", "3.12", str(path)] if uv
           else [sys.executable, "-m", "venv", str(path)])
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=VENV_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"创建虚拟环境失败：{exc}"
    if result.returncode != 0:
        return "创建虚拟环境失败：" + (result.stderr or result.stdout)[-500:]
    return ""


def _install_key(repo: Path) -> str:
    """安装键：pyproject、运行清单与全部 .py 路径。editable 安装下改函数体不需要重装。"""
    parts: list[str] = []
    for rel in ("pyproject.toml", "setup.cfg", "ldsdt-run.json"):
        path = repo / rel
        if path.is_file():
            parts.append(rel + ":" + hashlib.sha1(path.read_bytes()).hexdigest())
    modules = sorted(
        str(path.relative_to(repo)).replace("\\", "/")
        for path in repo.rglob("*.py")
        if "__pycache__" not in path.parts and ".egg-info" not in str(path)
    )
    parts.append("py:" + ",".join(modules))
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()


def _install(state: dict, repo: Path, spec: dict) -> tuple[bool, str]:
    venv = _venv(state)
    detail = _ensure_venv(venv)
    if detail:
        return False, detail
    key = _install_key(repo)
    if state.get("test_install_ok") and state.get("test_install_key") == key:
        return True, ""
    for argv in spec.get("install") or []:
        code, out, err = _call(venv, list(argv), repo, INSTALL_TIMEOUT)
        if code != 0:
            state["test_install_ok"] = False
            state["test_install_key"] = key
            return False, f"{argv} 退出码 {code}：" + (err or out)[-800:]
    state["test_install_ok"] = True
    state["test_install_key"] = key
    return True, ""


def _run_one(venv: Path, run_cmd: list[str], scenario: dict, root: Path) -> dict:
    """一个场景：新目录 → 写 files → 逐步运行；第一步不满足就停。"""
    work = Path(tempfile.mkdtemp(prefix="sc-", dir=root))
    result = {"id": scenario["id"], "passed": False, "failures": []}
    try:
        for name, content in scenario.get("files", {}).items():
            target = work / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8", newline="\n")
        for index, step in enumerate(scenario["steps"], 1):
            code, out, err = _call(venv, [*run_cmd, *step["run"]], work, STEP_TIMEOUT)
            issues = _check_step(step.get("expect") or {}, code, out, err)
            if not issues:
                continue
            result.update({
                "failures": [f"第 {index} 步 {step['run']}：{msg}" for msg in issues]
                            + [f"实际退出码 {code}；实际 stdout：{out.strip()[-400:]!r}",
                               *([f"stderr 末尾：{err.strip()[-300:]}"] if err.strip() else [])],
                "step": index,
                "run": list(step["run"]),
                "expect": step.get("expect") or {},
                "exit": code,
                "stdout": out.strip()[-600:],
                "stderr": err.strip()[-400:],
            })
            return result
        result["passed"] = True
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _run_batch(venv: Path, run_cmd: list[str], scenarios: list[dict], root: Path) -> list[dict]:
    if not scenarios:
        return []
    workers = max(1, min(8, (os.cpu_count() or 4)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda sc: _run_one(venv, run_cmd, sc, root), scenarios))


def _suite(state: dict, repo: Path, acceptance: list[dict],
           generated: list[dict]) -> dict:
    """安装一次（之后复用），跑验收与生成场景；返回本轮结果。"""
    out: dict = {
        "install_ok": False, "help_ok": False, "install_detail": "",
        "acceptance": [], "generated": [],
        "acceptance_passed": 0, "generated_passed": 0,
    }
    loaded, detail = _load_run_spec(repo)
    if loaded is None:
        out["install_detail"] = detail
        out["generated"] = [{"id": sc["id"], "passed": False,
                             "failures": ["仓库无法安装：" + detail]} for sc in generated]
        return out
    spec = {"install": loaded["install"], "run": loaded["run"]}
    ok, detail = _install(state, repo, spec)
    if not ok:
        out["install_detail"] = detail
        out["generated"] = [{"id": sc["id"], "passed": False,
                             "failures": ["仓库无法安装：" + detail]} for sc in generated]
        return out
    out["install_ok"] = True
    venv = _venv(state)

    work_root = Path(tempfile.mkdtemp(prefix="tests-", dir=Path(state["run_dir"]) / "tests"))
    try:
        help_dir = work_root / "help"
        help_dir.mkdir()
        code, out_text, err = _call(venv, [*spec["run"], "--help"], help_dir, HELP_TIMEOUT)
        out["help_ok"] = code == 0 and bool(out_text.strip())
        if not out["help_ok"]:
            out["help_detail"] = f"退出码 {code}；stdout：{out_text[-200:]!r}；stderr：{err[-300:]!r}"

        out["acceptance"] = _run_batch(venv, spec["run"], acceptance, work_root)
        out["generated"] = _run_batch(venv, spec["run"], generated, work_root)
        out["acceptance_passed"] = sum(1 for sc in out["acceptance"] if sc["passed"])
        out["generated_passed"] = sum(1 for sc in out["generated"] if sc["passed"])
    finally:
        shutil.rmtree(work_root, ignore_errors=True)
    return out


# --------------------------------------------------------------------------- 报告、审计与版本


def _write_report(run_dir: Path, iterations: list[dict]) -> None:
    path = run_dir / "tests" / "report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"iterations": iterations}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _file_hashes(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    out: dict[str, str] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = str(path.relative_to(root)).replace("\\", "/")
        if "__pycache__" in path.parts or ".egg-info" in rel or rel.startswith(".venv/"):
            continue
        try:
            out[rel] = hashlib.sha1(path.read_bytes()).hexdigest()
        except OSError:
            continue
    return out


def _snapshot(src: Path, dst: Path) -> None:
    shutil.rmtree(dst, ignore_errors=True)
    if src.is_dir():
        shutil.copytree(src, dst, ignore=IGNORED_COPY)


def _restore(src: Path, dst: Path) -> None:
    if not src.is_dir():
        return
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(src, dst, ignore=IGNORED_COPY)


# --------------------------------------------------------------------------- 提示词

COMMON_RULES = """写测试场景时必须遵守：
- 只输出一个 YAML 列表（文件里直接写 YAML，不要 ```yaml 标记，不要前言与解释）。
- 每个场景：id 用字符串（如 'T-001'），covers 是断言到的编号列表，steps 是 1–20 步。
  covers 写这条场景断言到的 FR 编号；如果某个断言验证了某条全局规则 R-xxx（排序、并列、汇总、
  默认值、错误检查顺序、状态转移等），把该 R 编号也写进 covers（如 ['FR-009', 'R-011']）。
  全局规则清单里的每一条都应当至少被一条场景断言到。
- 每一步 run 是参数列表，只写子命令与参数，不要写程序名（运行器会自动拼上启动命令）：
  run: [add, "示例名称", --date, "2026-01-15"]。至少一步写 expect；expect 只能用这六个字段：
  exit（整数或 'nonzero'）、stdout_contains、stdout_not_contains、stdout_regex、
  stderr_nonempty、stderr_contains。
- 所有参数与期望字符串都加引号：no、yes、null、007、以及带「冒号加空格」的文本不加引号会被 YAML 读错。
  日期与时刻也一律加引号（如 '2026-01-15'、'2026-02-30'、'09:00'）：不加引号时 YAML 会把
  '2026-02-30' 这类非法日期当成时间戳解析，整份文件都无法读取。
- stdout_contains、stdout_not_contains、stderr_contains 的值是列表，只有一项也要写 ['...']。
- stdout_regex 是**单个字符串**（不是列表），正则用单引号；files 的键是工作目录内的相对路径，内容是字符串。
- 需求里用 `\\t`、`\\n` 表示真实制表符与换行。在 YAML 单引号字符串里它们**不会**被转义，
  写成 'a.txt\\t0' 会得到反斜杠加 t 两个字符；要写真实制表符，或用双引号 "a.txt\\t0"。
- 字符数、行数、词数这类计数，先按需求给的定义算准再写进期望（例如「字符数包括换行符」）。
  同样，期望里的日期、时刻与数字要先自己算一遍：按需求的定义计算日期、期限与时长（包括再次计算或顺延后的值），
  导入结果里成功与跳过的数字必须与逐行列出的原因对得上（先给每一行写出原因，再数总数）。
- 列表、排行、报表这类有顺序的输出，不能只用 stdout_contains（它不检查先后）：至少一条场景用
  stdout_regex 断言行的先后关系，例如 '(?s)A2.*A1'。并列时如何排序、按多个键排序、按数值升序或降序
  都要把顺序写进期望。
- 写「成功」断言前，先对照需求里按 1、2、3…列出的业务规则逐条核对当前状态：每条业务规则的前置条件
  （前置状态、数量或配额上限、时间与状态约束）都要满足。构造出的状态若会被前面的
  规则先拒绝，就必须改成失败场景或补足前置状态，不能直接写成功输出。
- 一个场景只有 id、covers、files、steps 四个字段。要准备输入文件，就把文件写在**场景顶层**的
  files（不是 steps 里），例如：
    files:
      fixtures/a.txt: |
        alpha
  **没有 write_file 这一步**：每一行 steps 都必须有非空的 run 参数列表。
  用 files 建好文件后，再在 steps 里运行命令去读它。
  expect 里只写 exit 与上面列的断言字段：不要写 files，也不要写别的键（files 只在场景顶层）。
- 不要照抄需求文档里的验收场景；它们已经被写过了。
- 每个改变状态的命令（添加、修改、删除、结算、导入、导出等）成功之后，至少在后面再跑一次
  能看到这个状态的命令（列表、详情、统计、汇总、报表）并断言它的输出，确认改动真的落盘、统计也跟着变；
  不要只断言这条命令自己的成功行就结束。
- 需求把多条检查按 1、2、3… 排了顺序时，除了每条单独触发，至少再写一条让**相邻两条同时成立**的场景
  （例如数量已达上限又重复操作同一项、对象已处于某状态又触发另一条限制、已在等待队列中而对应的资源
  后来又有可用名额），期望写先命中的那条错误文本，验证检查顺序。
- 列表、汇总、报表这类会一次输出多行的命令，至少一条场景放 3 条以上记录且插入顺序打乱，需要并列时构造并列，
  用 stdout_regex 断言完整先后顺序（含并列时的次序）。
- 长度、分钟、百分比这类边界要按定义数准（40 个字符就是 40 个字符）：同一规则写「恰好等于」（合法）
  与「多一位」（拒绝）两条；时刻的分钟范围是 00–59，要测「合法小时 + 越界分钟」（如 09:60）。
- 期望必须能从需求原文或规约条目推出。推不出来的情况宁可不写，不要猜。
- 报错场景只写需求原文里逐字出现过的 stderr 文本；原文只说「报错」「输出到 stderr」时，
  就只查 stderr_nonempty 与退出码，不要自己编报错文字。
- 写文件时带上 overwrite: true：同一路径会被重写，不带会因为「文件已存在」失败。
  写完就结束回复，不要 read_file 回头自查、不要第二次改这个文件。
"""

METHODS = (
    (
        ("上限", "最大", "最多", "最少", "至少", "不超过", "位", "次", "长度", "范围"),
        """本轮负责：数值约束（其一：数量、长度、次数与范围）。
挑 3–4 条最关键的数量约束（数量上限、次数、条数、长度、编号、序号与切片索引），
每条用「恰好等于上限」「超过一位」或空集合、零值、只有一项、最小合法值其中之一来测，
不要把需求里的每个约束都列一遍。
期望里写出具体输出行与退出码，不要只查 exit 0。""",
    ),
    (
        ("日期", "时刻", "时间", "期限", "星期", "周", "天", "表"),
        """本轮负责：日期、时刻与分类数值表（其二：按类型分行的数值表）。
日期要测「当天」「前一天」「后一天」与不存在的日期（如 2026-02-30）；按需求核对「当天是否仍有效」、
「次日是否失效」这类含端点的边界。
时刻要测上限本身与后一位（23:59 合法、24:00 或 09:60 非法），跨日或跨零点的记录要测它按需求如何显示与归属。
需求里出现分类表、费率表或按类型分行的数值表（如不同类型各自的数值、期限或费率）时，
挑差异最大的 2 行核对数值、上限与边界，不要逐行穷举。
期望里写出具体输出行与退出码，不要只查 exit 0。""",
    ),
    (
        ("金额", "费用", "数值", "价格", "字符", "文本", "名称", "姓名"),
        """本轮负责：恰等边界、金额与字符类别（其三）。
测「恰好等于」的合法与拒绝：可移除或可扣减的数量恰好等于可用数量（成功）与多 1（失败）、
数值恰好等于上限（允许）与多一位（拒绝）、金额 0 / 0.01 / 最小单位、四舍五入到分。
文本长度恰好等于上限（合法）与多一位（拒绝）。需求里凡是说了字符类别的（Unicode 字母、
字母或数字、大小写、全角半角、空白字符），就用非 ASCII 输入各测一次（café、希腊或西里尔字母、
全角数字），确认按需求的定义分类，而不是只按 ASCII 分类。
期望里写出具体输出行与退出码，不要只查 exit 0。""",
    ),
    (
        ("错误", "报错", "非法", "不存在", "已存在", "重复", "越界"),
        """本轮负责：错误文本（其一：逐条错误）。
从需求规定的错误里挑 3–4 条最典型的（非法参数、未知命令、越界、重复、状态不允许、文件坏行、
不存在的日期如 2026-02-30、不存在的引用等），每条一个场景，不要逐条遍历全部错误。
错误场景要查退出码、stderr 内容，并确认 stdout 没有成功输出（stdout_not_contains 或空断言）。
同一错误文本对应多条命令时，只覆盖差异最大的两种命令即可。""",
    ),
    (
        ("顺序", "规则", "先", "检查", "业务规则"),
        """本轮负责：错误优先级（其二：检查顺序与相邻规则同时成立）。
业务规则若按 1、2、3… 顺序列出多条检查，挑 2–3 条相邻检查各写一个场景（构造输入时不要让排在前面的检查先命中），不要每条检查都写；
再写一条让**相邻两条规则同时成立**的场景（例如数量已达上限又重复操作同一项、对象已处于某状态又触发另一条限制、
已在等待队列中而对应的资源后来又有可用名额），期望写先命中的那条错误文本，验证检查顺序。
还要检查合法输入不会误报错误。错误场景要查退出码、stderr 内容，并确认 stdout 没有成功输出。""",
    ),
    (
        ("编号", "删除", "新增", "增加", "更新", "持久", "完成", "标识"),
        """本轮负责：状态序列（其一：编号与增删改后的持久化）。
用一串连续操作检查累积状态：添加/删除后再添加（编号是否复用）、更新后列表与详情是否同步、
两步之间数据是否持久化、同一操作重复执行会怎样。
只要需求写了「编号递增、删除后不复用」，就必须有一条场景在删除某一项之后**连续添加两项**，
确认两个新编号都不复用、也不与现有编号重复——只在删除后加一项查不出「按当前条数编号」这类缺陷。
再补一次操作失败后状态有没有被部分修改（不该落盘/不该消耗编号）、两次独立启动之间数据是否一致。
每个场景用 3–6 步；要查完整输出行而不是只查退出码。""",
    ),
    (
        ("状态", "队列", "保留", "关闭", "停用", "取消", "可用", "激活", "等待"),
        """本轮负责：状态序列（其二：资源队列与状态转移）。
资源或队列里挑 3–4 条最容易出错的转移链各写一个场景：等待中的请求被顺延为已就绪或已确认、已就绪的请求被后续操作消耗、
取消已就绪的请求后空出名额顺延给下一位等待者、数量或配额到上限后再操作被拒绝；
停用/关闭之类的状态变化后，哪些命令被拒绝、已有数据是否照常参与统计。
配额或资源被占用时另一个操作是否按规则受影响。
期望写在关键步骤上，要查完整输出行而不是只查退出码。""",
    ),
    (
        ("统计", "汇总", "报表", "导入", "导出", "合计"),
        """本轮负责：状态序列（其三：长序列交叉与回读）。
本路只写 1–2 条 8–12 步的长场景：把多类命令串起来（登记 → 多次新增/修改/记录 → 结算/关闭/删除 → 统计或报表），
每一步改变状态的命令之后，至少在后面再跑一次能看到这个状态的命令并断言输出，确认改动真的落盘、
汇总与明细对得上；再补一条「操作失败后状态没有被部分修改」的场景。
其余条数用 4–6 步把同一条规则测到即可。期望查完整输出行而不是只查退出码。""",
    ),
    (
        ("输出", "格式", "显示", "小数", "单数", "复数", "路径", "文件名"),
        """本轮负责：输出格式（逐字文本、单复数、小数位、路径）。
核对成功输出的逐字格式：整行文本、列间空格、单复数（如 1 item / 2 items 或需求规定的词形变化）、金额保留两位小数、
日期与时刻格式、空集合时的提示行（No ...）、含子目录路径按原样打印（fixtures/a.txt）。
期望直接抄需求原文里的整行文本，不要只查 exit 0。""",
    ),
    (
        ("排序", "升序", "降序", "并列", "名次", "合计", "总计", "汇总", "排行", "报表"),
        """本轮负责：排序、并列名次与汇总聚合（其二）。
列表、排行、报表这类会一次输出多行的命令，写一条放 3 条以上记录且插入顺序打乱、需要并列的场景：
用 stdout_regex 断言完整先后顺序（含并列时的次序），并列名次按需求核对（次数 3、3、2、1 时名次是 1、1、3、4，
三个都相等时是 1、1、1），截断选项（如 --limit）与并列被截断也按需求核对。
再写一条核对合计/总计行（求和、计数与明细对得上）与空结果时的输出。
需求里有多条「按 X 排序」的规则时，只挑最复杂的一条（多键或带并列）断言行序，不要每条都写。""",
    ),
    (
        ("导入", "导出", "CSV", "行", "表头", "文件", "import", "export"),
        """本轮负责：功能交叉（其一：导入导出与坏行）。
核对导入文件的坏行处理（字段数不对、非法值、重复、未知引用等各类跳过原因，统计数字要与逐行原因对得上）、
导入后编号是否接续、导入导出的排序与边界、导出文件（再用导入读回或直接断言报错）来回一致。
把文件写在场景顶层 files，用带子目录的路径验证打印的是原样。
期望查完整输出行而不是只查退出码。""",
    ),
    (
        ("默认", "可选", "可省略", "参数", "筛选", "搜索", "范围", "--"),
        """本轮负责：功能交叉（其二：默认值、可省略参数与跨命令影响）。
挑几条命令把容易漏的字段用上：可省略参数与默认值（省略时按默认值生效）、
有默认值的字段、自由文本字段（搜索同时测多个可搜索字段）、范围参数（省略一端、含两端边界）。
再核对一条命令之后另一条命令的结果是否按规则变化，以及筛选类命令（只列某种状态、按范围过滤）的边界。
期望查完整输出行而不是只查退出码。""",
    ),
)

TEST_DESIGN_INSTRUCTIONS = """你在为一份命令行程序的需求设计测试场景。你会看到需求分析产出的规约条目
（命令形态、错误原文、输出原文）、全局规则、命令清单与错误清单。

你的任务不是复述验收场景，而是找出需求里没有写成例子、但很可能出错的情况。
不要读目标仓库的代码，也不要看程序的实际输出：期望只能来自需求原文与规约条目。

只写下面这个文件（用一次 write_file 写完整份，不要分次改）：
{path}

数量控制在 {limit} 条以内；每条尽量 3–6 步，只写该场景必需的步数与 1–2 个 expect 字段。
本路只挑最典型、最容易错的几种情况：同一条规则或同一类错误最多写一条场景，
不要逐条穷举需求里的全部规则、错误、类型表或排序规则（别的路会从别的角度覆盖）。
下面只附了与本路最相关的规约条目（全局规则、命令清单、错误清单与输出清单是完整的）。
数量超了就少写，宁少勿多：一次请求有硬时限，不要在回复里逐条推演、反复验算或复述需求，
想清楚期望就直接用一次 write_file 写完文件。{method}

{common}
{feedback}"""

COVERAGE_INSTRUCTIONS = """下面这些目标还没有被任何测试场景覆盖，请为每一条目标各写一个场景（一共最多 {limit} 条）。

{targets}

只写这个文件（一次写完）：
{path}

每个场景尽量只写 2–4 步：先用最少步骤构造触发条件，再在 expect 里断言目标要求的结果（错误目标同时写退出码
与 stderr_contains，逐字使用目标里的错误文本，不要改写或自行编造；规则目标要断言这条规则生效后的实际输出）。
covers 写目标对应的 FR 编号；目标里有 R 编号时把该 R 编号也写进 covers。

{common}
全局规则：
{rules}
规约条目：
{spec}"""

TRIAGE_INSTRUCTIONS = """你在判断测试失败的责任方。你会看到失败场景的步骤、期望与实际输出、
涉及 FR 的规约原文、全局规则（编号 R-xxx）以及每条命令成功时的输出。

只回复一个 JSON 对象，不要代码块、不要解释：
{"verdicts": [{"id": "T-003", "verdict": "impl", "reason": "一句话"}]}

verdict 只能是：
- "impl"：期望能从需求原文推出，而实现偏离了原文（报错、少输出、顺序错、退出码错）。
- "test"：期望本身在需求原文里找不到依据，或与原文冲突（测试写错了）。

判断前先通读「全局规则」：格式、取值范围、报错的检查顺序常常写在那里。
先按顺序看完失败场景的完整步骤，确认失败的那一步之前做过什么，再判断期望在需求原文里有没有依据。
先找期望对应的需求原句，找不到就判 test，找到了再判 impl。
同一命令在验收场景里失败，只能说明那条验收场景自己有问题；除非这次失败的断言踩的就是同一条规则，
否则不能当成本次实现有错的证据。
每条判定只看它失败的那一步与期望，核对完就下结论，不要展开推演其他命令与其他场景。"""

FIX_IMPL_INSTRUCTIONS = """上一轮测试有失败，其中被判为实现错误的项需要你修代码。

- 先修验收场景的失败：它们一定是正确的。
- 生成场景的失败只有在需求原文明确支持期望时才改代码；找不到依据就不要改。
- 多处失败往往是同一个公共函数或入口的问题，先修那一处。
- 只改与失败相关的文件；保持设计声明的函数名与参数个数；不要改 tests/ 下的任何文件。
- 不要针对场景输入写特判，按需求实现通用逻辑。
- 要改的文件内容已经附在下面：直接用 edit_file 改那几处，改完就回复，不要再去读别的文件、
  不要列目录、不要读 tests/、不要运行命令。真的缺一个接口时最多再读那一个文件。
- 不要为了「确认」把整个仓库读一遍：每次读取都是一次完整往返，读一遍就要好几分钟。

完成后回复一两句话说明改了什么、还剩什么问题。"""

FIX_CASES_INSTRUCTIONS = """这些测试场景被判为期望写错了。不要直接改 tests/scenarios.yaml，也不要改代码。

只写一个补丁文件（完整路径）：
{path}

文件内容是一个 YAML 映射，可以只包含 `delete`、`replace` 两个键：
delete: ["T-003"]
replace:
  - id: T-004
    covers: ["FR-001"]
    files:
      fixtures/a.txt: |
        ...
    steps:
      - run: [...]
        expect: {{...}}

- delete 列出要删除的场景 id；replace 列出修正后的完整场景对象（保留原 id，结构同原场景）。
- 只处理下面列出的失败场景；没有问题的场景不要放进补丁。
- 改写时只动有问题的那条期望（或那一步的 run），其余步骤与 files 原样保留，不要顺手改写。
- 期望必须能在需求原文里找到依据；找不到依据就把这条放进 delete。
- 不要照着程序的实际输出写期望，也不要为了让程序通过而放宽期望。
- expect 只能用这六个字段：exit、stdout_contains、stdout_not_contains、stdout_regex、
  stderr_nonempty、stderr_contains；没有 stderr_regex（要查 stderr 顺序就拆断言或用 stderr_contains）。
- 场景缺输入文件时，在该场景**顶层**补 files（文件名 → 内容），不要在 steps 里加文件步骤。
- 保持 YAML 格式：参数与期望字符串加引号，三个 *_contains 是列表，id 不重复。
- 每一步 run 只写子命令与参数，不要写程序名（运行器会自动拼上启动命令）。
- write_file 带 overwrite: true；写完直接结束回复，不要 read_file 回读或二次修改。

完成后回复一两句话说明改了哪几条、删了哪几条。"""


# --------------------------------------------------------------------------- 节点：准备与设计


def test_setup(value: WorkflowValue) -> WorkflowValue:
    """建立 tests/，清掉上次运行留下的场景与报告，读规约与设计。"""
    state = dict(value.data or {})
    run_dir = Path(state["run_dir"]).resolve()
    tests = run_dir / "tests"
    for path in (tests / "parts", run_dir / "impl" / "test-best", run_dir / "impl" / "audit"):
        shutil.rmtree(path, ignore_errors=True)
    (tests / "parts").mkdir(parents=True, exist_ok=True)
    for name in ("scenarios.yaml", "report.json"):
        path = tests / name
        if path.exists():
            path.unlink()

    entries, assumptions = _load_entries(run_dir)
    manifest = _load_manifest(state)
    state.update({
        "entries": entries or state.get("entries") or {},
        "assumptions": assumptions or state.get("assumptions") or [],
        "test_manifest": manifest,
        "test_round": 0,
        "test_part_tries": {},
        "test_part_ok": {},
        "test_part_feedback": {},
        "test_generated": [],
        "test_gaps": [],
        "test_error_gaps": [],
        "test_rule_gaps": [],
        "test_iterations": [],
        "test_best_score": None,
        "test_last": {},
        "test_verdicts": {},
        "test_reasons": {},
        "test_done": False,
        "test_fix_cost": FIX_COST,
        "test_coverage_done": False,
        "test_notes": [],
        "test_wave_start": time.time(),
        "test_wave_cost": float(TEST_DESIGN_COST),
        "test_skip_rest": False,
        "skip": False,
    })
    return WorkflowValue(
        text=f"测试模块启动：{len(state['entries'])} 条规约条目，{TEST_METHODS} 路窄目标设计场景。",
        data=state)


def test_part_brief_at(index: int):
    def brief(value: WorkflowValue) -> WorkflowValue:
        state = dict(value.data or {})
        if state.get("test_skip_rest"):
            state["test_part_skip"] = True
            state["skip"] = True
            return WorkflowValue(text="", data=state)
        path = Path(state["run_dir"]) / "tests" / "parts" / f"m{index + 1}.yaml"
        focus, method = METHODS[index]
        entries = _focused_entries(state, focus)
        feedback = (state.get("test_part_feedback") or {}).get(str(index), "")
        head = TEST_DESIGN_INSTRUCTIONS.format(
            path=path,
            limit=SOFT_SCENARIOS,
            method=method,
            common=COMMON_RULES,
            feedback=("上一轮不合格，问题如下，请整份重写：\n" + feedback + "\n") if feedback else "",
        )
        parts = [
            head,
            "与本路相关的规约条目：\n" + _spec_slice(state, entries),
            "全局规则：\n" + _rules_block(state),
            "命令清单：\n" + _command_block(state),
            "错误清单：\n" + _error_block(state),
            "每条命令成功时的输出（逐字）：\n" + _output_block(state),
        ]
        return WorkflowValue(text="\n\n".join(parts), data=state)
    return brief


def test_part_check_at(index: int):
    def check(value: WorkflowValue) -> WorkflowValue:
        state = dict(value.data or {})
        if state.get("test_part_skip"):
            state["test_part_skip"] = False
            state["test_part_done"] = True
            return WorkflowValue(text=f"第 {index + 1} 路：时间预算不足，跳过。", data=state)
        tries = dict(state.get("test_part_tries") or {})
        tries[str(index)] = int(tries.get(str(index)) or 0) + 1
        path = Path(state["run_dir"]) / "tests" / "parts" / f"m{index + 1}.yaml"
        scenarios, problems = _load_scenarios_file(path)
        ok = bool(scenarios) and not problems

        feedback = dict(state.get("test_part_feedback") or {})
        if ok:
            feedback.pop(str(index), None)
        else:
            shown = problems[:12] or ["没有写出任何可运行的场景"]
            feedback[str(index)] = "\n".join(f"- {item}" for item in shown)
        state["test_part_tries"] = tries
        state["test_part_feedback"] = feedback
        state["test_part_ok"] = {**(state.get("test_part_ok") or {}), str(index): ok}
        done = ok or tries[str(index)] >= TEST_ATTEMPTS
        state["test_part_done"] = done

        if ok:
            state = _checkpoint_scenarios(state)
            state["test_part_done"] = True
            text = f"第 {index + 1} 路：{len(scenarios)} 条场景合格。"
        elif done:
            text = f"第 {index + 1} 路：{tries[str(index)]} 轮仍不合格，这一路放弃。"
        else:
            text = f"第 {index + 1} 路不合格：{'；'.join(problems[:5])}"
        return WorkflowValue(text=text, data=state)
    return check


def combine_parts(sources) -> WorkflowValue:
    """合并几路测试设计的完成状态；场景本身由 merge 节点从磁盘读。"""
    base = dict(sources[0].value.data or {})
    ok: dict = {}
    for source in sources:
        ok.update((source.value.data or {}).get("test_part_ok") or {})
    base["test_part_ok"] = ok
    return WorkflowValue(text="", data=base)


def test_part_wave_gate(value: WorkflowValue) -> WorkflowValue:
    """一波收齐后再开下一波：按上一波实测耗时判断剩余预算是否还够下一波。"""
    state = dict(value.data or {})
    now = time.time()
    started = float(state.get("test_wave_start") or now)
    cost = max(60.0, now - started)
    state["test_wave_cost"] = cost
    state["test_wave_start"] = now
    enough = _remaining(state) >= cost + TEST_FINISH_RESERVE
    state["test_skip_rest"] = bool(state.get("test_skip_rest")) or not enough
    state["test_part_done"] = False
    if state["test_skip_rest"]:
        return WorkflowValue(text="剩余时间不够再开一波测试设计，跳过后续波次，先合并已有场景并进入实测。", data=state)
    return WorkflowValue(text="本波测试设计收齐，开始下一波。", data=state)


def _merge_all(state: dict) -> tuple[list[dict], list[str], list[str], list[str], list[dict], list[str]]:
    """把各路测试设计写好的部分合并成一份。"""
    tests = Path(state["run_dir"]) / "tests"
    notes: list[str] = []
    parts: list[dict] = []
    for index in range(TEST_METHODS):
        path = tests / "parts" / f"m{index + 1}.yaml"
        scenarios, problems = _load_scenarios_file(path)
        if problems:
            notes.append(f"m{index + 1}.yaml 有 {len(problems)} 个格式问题，只采用合法的 {len(scenarios)} 条")
        parts.extend(scenarios)
    acceptance = parse_scenarios(str(state.get("requirement") or ""))
    merged, merge_notes = _merge_scenarios(parts, acceptance)
    notes.extend(merge_notes)
    gaps, covered, error_gaps, rule_gaps = _fresh_gaps(state, merged)
    return merged, notes, gaps, covered, error_gaps, rule_gaps


def _fresh_gaps(state: dict, scenarios: list[dict]) -> tuple[list[str], list[str], list[dict], list[str]]:
    frs = [str(fr) for fr in state.get("frs") or []]
    gaps, covered = _fr_coverage(scenarios, frs)
    error_gaps = _error_gaps(state, scenarios)
    rule_gaps = _rule_gaps(state, scenarios)
    return gaps, covered, error_gaps, rule_gaps


def _checkpoint_scenarios(state: dict) -> dict:
    """每写完一路就落一次 scenarios.yaml：任何后续智能体卡死或失败，已生成的场景都还在。"""
    merged, notes, gaps, covered, error_gaps, rule_gaps = _merge_all(state)
    tests = Path(state["run_dir"]) / "tests"
    _write_scenarios(tests / "scenarios.yaml", merged)
    if merged:
        _write_scenarios(Path(state["run_dir"]) / "impl" / "test-best" / "scenarios.yaml", merged)
    state.update({
        "test_generated": merged,
        "test_gaps": gaps,
        "test_error_gaps": error_gaps,
        "test_rule_gaps": rule_gaps,
        "test_covered": covered,
        "test_notes": notes,
    })
    return state


def test_merge(value: WorkflowValue) -> WorkflowValue:
    """合并各路场景：去重、去掉验收副本、重新编号、截断，并检查 FR、规则与错误文本覆盖。"""
    state = _checkpoint_scenarios(dict(value.data or {}))
    merged = state["test_generated"]
    covered = state["test_covered"]
    gaps = state["test_gaps"]
    error_gaps = state["test_error_gaps"]
    rule_gaps = state["test_rule_gaps"]
    notes = state["test_notes"]
    frs = [str(fr) for fr in state.get("frs") or []]
    state["test_merge_done"] = True
    text = f"合并后 {len(merged)} 条场景，覆盖 {len(covered)}/{len(frs)} 个 FR"
    if gaps:
        text += "；还没有场景的 FR：" + "、".join(gaps[:12])
    if rule_gaps:
        text += "；还没有场景断言的规则：" + "、".join(rule_gaps[:12])
    if error_gaps:
        text += f"；{len(error_gaps)} 条错误文本还没有场景断言"
    if notes:
        text += "\n" + "\n".join(notes[:8])
    return WorkflowValue(text=text, data=state)


def coverage_brief(value: WorkflowValue) -> WorkflowValue:
    """在首轮实测与修复之后，为没有场景的 FR、未断言的规则与错误文本补一轮；没缺口或时间不够就跳过。"""
    state = dict(value.data or {})
    if state.get("test_done") or state.get("test_coverage_done"):
        state["skip"] = True
        return WorkflowValue(text="", data=state)
    path = Path(state["run_dir"]) / "tests" / "scenarios.yaml"
    scenarios, problems = _load_scenarios_file(path)
    gaps, covered, error_gaps, rule_gaps = _fresh_gaps(state, scenarios)
    state.update({"test_gaps": gaps, "test_covered": covered,
                  "test_error_gaps": error_gaps, "test_rule_gaps": rule_gaps})
    if (problems or (not gaps and not error_gaps and not rule_gaps)
            or not _room_for(state, TEST_DESIGN_COST, TEST_FINISH_RESERVE)):
        state["test_coverage_done"] = True
        state["skip"] = True
        return WorkflowValue(text="", data=state)
    state["test_coverage_done"] = True
    state["skip"] = False
    targets: list[str] = []
    spec_frs: list[str] = []
    for fr in gaps[:MAX_COVERAGE_TARGETS]:
        targets.append(f"- FR 缺口：{fr} 还没有任何场景，写一个体现它的核心行为与一个容易出错细节的场景。")
        spec_frs.append(fr)
    rules_by_id = {str(rule.get("id")): str(rule.get("text") or "") for rule in _rule_list(state)}
    for rid in rule_gaps:
        if len(targets) >= MAX_COVERAGE_TARGETS:
            break
        text_rule = rules_by_id.get(rid, "")
        targets.append(f"- 规则缺口：{rid} 还没有任何场景断言它：{text_rule} "
                       "写一个让这条规则实际生效、并在 expect 里断言结果的场景，covers 里带上这个 R 编号。")
    for item in error_gaps:
        if len(targets) >= MAX_COVERAGE_TARGETS:
            break
        frs = [str(fr) for fr in item.get("frs") or [] if fr]
        owner = "、".join(frs)
        targets.append(f"- 错误文本缺口：{owner + ' ' if owner else ''}命令 {item.get('command') or '*'} "
                       f"的 {item.get('message')}（退出码 {item.get('exit')}）还没有场景断言。")
        spec_frs.extend(frs)
    out = Path(state["run_dir"]) / "tests" / "parts" / "coverage.yaml"
    # 先清掉旧文件：本轮智能体没写就当作没有补缺，不能误用上一份
    out.unlink(missing_ok=True)
    text = COVERAGE_INSTRUCTIONS.format(
        path=out, limit=len(targets), targets="\n".join(targets),
        common=COMMON_RULES, rules=_rules_block(state),
        spec=_spec_slice(state, list(dict.fromkeys(spec_frs))))
    return WorkflowValue(text=text, data=state)


def coverage_merge(value: WorkflowValue) -> WorkflowValue:
    """把补缺场景追加到当前场景之后：保留本轮已修正的条目与 id，新条目从末尾续编号。"""
    state = dict(value.data or {})
    if state.get("skip"):
        return WorkflowValue(text="", data=state)
    run_dir = Path(state["run_dir"]).resolve()
    tests = run_dir / "tests"
    path = tests / "parts" / "coverage.yaml"
    if not path.is_file():
        notes = list(state.get("test_notes") or [])
        notes.append("覆盖补缺没有产出合法补丁，场景保持不变。")
        state["test_notes"] = notes
        return WorkflowValue(text="补缺未产出。", data=state)
    extra, problems = _load_scenarios_file(path)
    current, cur_problems = _load_scenarios_file(tests / "scenarios.yaml")
    notes = list(state.get("test_notes") or [])
    if problems:
        notes.append(f"补缺文件有 {len(problems)} 个格式问题，只采用合法的 {len(extra)} 条")
    if cur_problems:
        notes.append("当前 scenarios.yaml 不合法，补缺未追加：" + "；".join(cur_problems[:3]))
        state["test_notes"] = notes
        return WorkflowValue(text="补缺未追加。", data=state)

    existing = {_scenario_key(sc) for sc in current}
    acceptance = parse_scenarios(str(state.get("requirement") or ""))
    existing |= {_scenario_key(sc) for sc in acceptance}
    numbers = [int(m.group(1)) for sc in current if (m := re.match(r"^T-(\d+)$", str(sc.get("id") or "")))]
    next_num = max(numbers, default=0) + 1
    slots = max(0, MAX_SCENARIOS - len(current))
    added: list[dict] = []
    for scenario in extra:
        if len(added) >= slots:
            notes.append(f"已达 {MAX_SCENARIOS} 条上限，其余补缺场景未加入")
            break
        key = _scenario_key(scenario)
        if key in existing:
            continue
        existing.add(key)
        item = dict(scenario)
        item["id"] = f"T-{next_num:03d}"
        next_num += 1
        added.append(item)
    if not added:
        notes.append("补缺场景为空或都与已有场景重复，场景未变。")
        state["test_notes"] = notes
        return WorkflowValue(text="补缺无可加入条目。", data=state)

    current = current + added
    _write_scenarios(tests / "scenarios.yaml", current)
    _write_scenarios(run_dir / "impl" / "test-best" / "scenarios.yaml", current)
    gaps, covered, error_gaps, rule_gaps = _fresh_gaps(state, current)
    state.update({
        "test_generated": current,
        "test_gaps": gaps,
        "test_covered": covered,
        "test_error_gaps": error_gaps,
        "test_rule_gaps": rule_gaps,
        "test_changed_round": int(state.get("test_round") or 0),
        "test_notes": notes,
    })
    return WorkflowValue(text=f"补缺新增 {len(added)} 条场景，共 {len(current)} 条。", data=state)


# --------------------------------------------------------------------------- 失败素材


def _failure_block(failures: list[dict], limit: int = 8) -> str:
    if not failures:
        return "（无）"
    lines: list[str] = []
    for failure in failures[:limit]:
        lines.append(f"- {failure.get('id')}：第 {failure.get('step')} 步 "
                     + json.dumps(failure.get("run") or [], ensure_ascii=False))
        lines.append("  期望：" + json.dumps(failure.get("expect") or {}, ensure_ascii=False))
        lines.append(f"  实际：退出码 {failure.get('exit')}；"
                     f"stdout={str(failure.get('stdout') or '')[:300]!r}；"
                     f"stderr={str(failure.get('stderr') or '')[:200]!r}")
    if len(failures) > limit:
        lines.append(f"（另有 {len(failures) - limit} 个失败场景，见 tests/report.json）")
    return "\n".join(lines)


def _scenario_block(state: dict, failures: list[dict], limit: int = 8) -> str:
    """把失败场景的完整步骤列出来。

    只给失败的那一步时，修复者看不到前面步骤积累的状态，会反复猜测文件或步骤内容；
    验收场景从 state["scenarios"] 取，生成场景从 state["test_generated"] 取。
    """
    if not failures:
        return "（无）"
    acc = {str(sc.get("id")): sc for sc in state.get("scenarios") or []}
    gen = {str(sc.get("id")): sc for sc in state.get("test_generated") or []}
    lines: list[str] = []
    for failure in failures[:limit]:
        sid = str(failure.get("id"))
        scenario = gen.get(sid) or acc.get(sid)
        if not scenario:
            continue
        steps = scenario.get("steps") or []
        failed_step = int(failure.get("step") or 0)
        lines.append(f"- {sid}（共 {len(steps)} 步）：")
        files = scenario.get("files") or {}
        for name, content in list(files.items())[:3]:
            lines.append(f"  初始文件 {name}：{str(content)[:400]!r}")
        for index, step in enumerate(steps, 1):
            mark = "  ← 失败" if index == failed_step else ""
            lines.append(f"  {index}. run={json.dumps(step.get('run') or [], ensure_ascii=False)}"
                         f" expect={json.dumps(step.get('expect') or {}, ensure_ascii=False)}{mark}")
    if len(failures) > limit:
        lines.append(f"（另有 {len(failures) - limit} 个失败场景，见 tests/scenarios.yaml）")
    return "\n".join(lines) or "（无）"


def _command_name(failure: dict, commands: list[str]) -> str:
    return _step_command(failure.get("run") or [], commands)


def _failure_targets(state: dict, failures: list[dict]) -> tuple[list[str], list[str], list[str]]:
    """失败场景涉及的代码文件、模块与 FR（按命令归属与 covers 推导）。"""
    run_dir = Path(state["run_dir"])
    manifest = state.get("test_manifest") or _load_manifest(state)
    owners = _command_owners(manifest)
    paths = _manifest_paths(manifest)
    commands = [str(c.get("name") or "") for c in _interface_json(state).get("commands") or []
                if isinstance(c, dict)]
    by_id = {sc["id"]: sc for sc in state.get("test_generated") or []}
    files: list[str] = []
    modules: list[str] = []
    frs: list[str] = []
    for failure in failures:
        command = _command_name(failure, commands)
        for module in owners.get(command) or []:
            if module not in modules:
                modules.append(module)
            rel = paths.get(module)
            if rel and str(run_dir / "repo" / rel) not in files:
                files.append(str(run_dir / "repo" / rel))
        for fr in (by_id.get(str(failure.get("id"))) or {}).get("covers") or []:
            if str(fr) not in frs:
                frs.append(str(fr))
        for item in _interface_json(state).get("commands") or []:
            if isinstance(item, dict) and str(item.get("name") or "") == command:
                for fr in item.get("frs") or []:
                    if str(fr) not in frs:
                        frs.append(str(fr))
    deps: dict[str, list[str]] = {}
    for item in manifest.get("dependencies") or []:
        if isinstance(item, dict):
            src, dst = str(item.get("from") or ""), str(item.get("to") or "")
            if src and dst:
                deps.setdefault(src, []).append(dst)
    for module in list(modules):
        for dep in deps.get(module, []):
            rel = paths.get(dep)
            if rel and str(run_dir / "repo" / rel) not in files:
                files.append(str(run_dir / "repo" / rel))
    if not frs:
        for module in modules:
            for fr in _task_frs(state, module):
                if fr not in frs:
                    frs.append(fr)
    return files, modules, frs


# --------------------------------------------------------------------------- 节点：运行


def test_run(value: WorkflowValue) -> WorkflowValue:
    """安装一次并复用，跑验收 + 生成场景，写本轮 report，并保留最好的仓库。"""
    state = dict(value.data or {})
    run_dir = Path(state["run_dir"]).resolve()
    repo = run_dir / "repo"
    tests = run_dir / "tests"
    tests.mkdir(parents=True, exist_ok=True)
    state["test_round"] = int(state.get("test_round") or 0) + 1
    round_no = state["test_round"]

    generated, problems = _load_scenarios_file(tests / "scenarios.yaml")
    notes = list(state.get("test_notes") or [])
    if problems:
        notes.extend(f"场景文件：{item}" for item in problems[:6])
    acceptance = list(state.get("scenarios") or [])

    result = _suite(state, repo, acceptance, generated)
    conformance, conf_problems = _conformance(
        repo, state.get("test_manifest") or _load_manifest(state))

    acc_fail = [sc for sc in result["acceptance"] if not sc["passed"]]
    gen_fail = [sc for sc in result["generated"] if not sc["passed"]]
    score = [result["acceptance_passed"], result["generated_passed"], round(conformance, 3)]
    previous_best = state.get("test_best_score")
    if result["install_ok"] and (previous_best is None or score > list(previous_best)):
        _snapshot(repo, run_dir / "impl" / "test-best" / "repo")
        state["test_best_score"] = score

    iteration = {"round": round_no, "scenarios": len(result["generated"]),
                 "passed": result["generated_passed"], "dispatch": {}}
    iterations = [*(state.get("test_iterations") or []), iteration]
    state["test_iterations"] = iterations
    _write_report(run_dir, iterations)

    state["test_last"] = {
        "round": round_no,
        "install_ok": result["install_ok"],
        "install_detail": result.get("install_detail") or "",
        "help_ok": result["help_ok"],
        "help_detail": result.get("help_detail") or "",
        "acceptance_passed": result["acceptance_passed"],
        "acceptance_total": len(result["acceptance"]),
        "generated_passed": result["generated_passed"],
        "generated_total": len(result["generated"]),
        "acceptance_failures": acc_fail,
        "generated_failures": gen_fail,
        "conformance": conformance,
        "conformance_problems": conf_problems[:12],
    }
    state["test_notes"] = notes

    total_failures = len(acc_fail) + len(gen_fail)
    # 「上一轮改过东西」之后的一轮是在看修复效果：改场景不涨通过数（删掉写错的场景也是白赚），
    # 所以不能只按分数判没进展，否则修完场景的那一轮会被当成原地踏步而终止。
    changed = int(state.get("test_changed_round") or 0) == round_no - 1
    no_gain = (previous_best is not None and round_no > 1
               and score <= list(previous_best) and not changed)
    # 一轮修复的墙钟由「模型在回复里推演多久」决定，不跟失败条数成比例：实测 7 条失败的一轮
    # 比 22 条的那一轮更慢（12 分钟 vs 10 分钟）。所以只按上一轮修复段的实测用时估，
    # 不再按失败条数打折——不然会在只剩十几分钟时开一轮修不完的活，被 90 分钟上限掐断。
    cost = float(state.get("test_fix_cost") or FIX_COST)
    room = _room_for(state, cost + TRIAGE_COST, TEST_FINISH_RESERVE)
    done = (total_failures == 0 or round_no >= MAX_FIX_ROUNDS + 1 or not room or no_gain)
    state["test_done"] = done

    text = (f"第 {round_no} 轮：验收 {result['acceptance_passed']}/{len(result['acceptance'])}，"
            f"生成场景 {result['generated_passed']}/{len(result['generated'])}，"
            f"一致性 {round(conformance, 3)}"
            + ("；结束迭代。" if done else "；继续分诊与修复。"))
    return WorkflowValue(text=text, data=state)


# --------------------------------------------------------------------------- 节点：分诊


def test_triage_brief(value: WorkflowValue) -> WorkflowValue:
    state = dict(value.data or {})
    last = state.get("test_last") or {}
    if state.get("test_done"):
        state["skip"] = True
        return WorkflowValue(text="", data=state)

    commands = [str(c.get("name") or "") for c in _interface_json(state).get("commands") or []
                if isinstance(c, dict)]
    known = {name for name in commands if name}
    acc_cmds = {_command_name(f, commands) for f in last.get("acceptance_failures") or []}
    verdicts = dict(state.get("test_verdicts") or {})
    reasons = dict(state.get("test_reasons") or {})
    ambiguous: list[dict] = []
    for failure in last.get("generated_failures") or []:
        command = _command_name(failure, commands)
        raw = " ".join(failure.get("failures") or []) + " " + str(failure.get("stderr") or "")
        if command and command not in known:
            verdicts[failure["id"]] = "test"
            reasons[failure["id"]] = "命令不在命令清单里"
        elif TRACEBACK_RE.search(raw) or not last.get("install_ok"):
            verdicts[failure["id"]] = "impl"
            reasons[failure["id"]] = "程序无法启动或运行时报错"
        elif failure["id"] not in verdicts:
            # 判过的失败不再重判：判定留在 verdicts 里，下一轮直接按它派活，
            # 这样一轮里没轮到的失败可以在后续轮次接着分诊。
            ambiguous.append(failure)
    for failure in last.get("acceptance_failures") or []:
        verdicts[failure["id"]] = "impl"
        reasons[failure["id"]] = "验收场景失败"
    state["test_verdicts"] = verdicts
    state["test_reasons"] = reasons

    # 同一根因造成的失败（退出码与报错原文一样）归成一组，只把代表摆给分诊：
    # 分诊一次请求的时限很紧（实测 12 条就要 580 秒），一组几十条时逐条问必然超时。
    groups: dict[str, list[dict]] = {}
    for failure in ambiguous:
        groups.setdefault(_failure_signature(failure), []).append(failure)
    ordered = sorted(groups.values(), key=lambda members: -len(members))[:TRIAGE_GROUPS]
    reps = [members[0] for members in ordered]
    state["test_triage_groups"] = {str(members[0]["id"]): [str(item["id"]) for item in members]
                                   for members in ordered}
    state["test_ambiguous"] = [str(rep["id"]) for rep in reps]
    if not reps:
        state["skip"] = True
        return WorkflowValue(text="", data=state)

    state["skip"] = False
    shown = [item for members in ordered for item in members]
    _, modules, frs = _failure_targets(state, shown)
    by_id = {sc["id"]: sc for sc in state.get("test_generated") or []}
    lines = [TRIAGE_INSTRUCTIONS, "失败场景（同一组的失败根因相同，一条判定对全组生效）："]
    for failure in reps:
        scenario = by_id.get(failure["id"]) or {}
        members = state["test_triage_groups"].get(str(failure["id"])) or [str(failure["id"])]
        lines.append(f"- id: {failure['id']}（覆盖 "
                     + (", ".join(scenario.get("covers") or []) or "未写 covers")
                     + f"；同因共 {len(members)} 条：" + "、".join(members[:12])
                     + ("等" if len(members) > 12 else "") + "）")
        lines.append("  步骤：" + json.dumps(failure.get("run") or [], ensure_ascii=False))
        lines.append("  期望：" + json.dumps(failure.get("expect") or {}, ensure_ascii=False))
        lines.append(f"  实际：退出码 {failure.get('exit')}；"
                     f"stdout={str(failure.get('stdout') or '')[:300]!r}；"
                     f"stderr={str(failure.get('stderr') or '')[:200]!r}")
        command = _command_name(failure, commands)
        mark = "失败" if command in acc_cmds else ("通过" if command else "没有覆盖")
        lines.append(f"  同一命令的验收场景：{mark}")
    lines.append("失败场景的完整步骤（按顺序，判断期望是否有依据时必须看）：\n"
                 + _scenario_block(state, reps, limit=TRIAGE_GROUPS))
    if modules:
        lines.append("涉及模块：" + "、".join(modules))
    lines.append("这些 FR 的规约原文：\n" + _spec_slice(state, frs))
    lines.append("全局规则：\n" + _rules_block(state))
    lines.append("每条命令成功时的输出（逐字）：\n" + _output_block(state))
    return WorkflowValue(text="\n".join(lines), data=state)


def _failure_signature(failure: dict) -> str:
    """同一根因的失败指纹：退出码 + 归一化后的 stderr（没有就取失败描述里的最后一句）。"""
    stderr = str(failure.get("stderr") or "").strip().replace("\n", " ")
    if not stderr:
        items = [str(x) for x in failure.get("failures") or []]
        stderr = items[-1] if items else ""
    digits = re.sub(r"\w*\d\w*", "#", stderr)[:120]
    return f"{failure.get('exit')}|{digits}"


def test_triage_check(value: WorkflowValue) -> WorkflowValue:
    state = dict(value.data or {})
    ambiguous = {str(x) for x in state.get("test_ambiguous") or []}
    verdicts = dict(state.get("test_verdicts") or {})
    reasons = dict(state.get("test_reasons") or {})
    if state.get("skip") or not ambiguous:
        state["test_triage_done"] = True
        return WorkflowValue(text="无需分诊。", data=state)

    data = extract_json(value.text or "")
    got: dict[str, str] = {}
    why: dict[str, str] = {}
    if isinstance(data, dict):
        for item in data.get("verdicts") or []:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("id") or "")
            verdict = str(item.get("verdict") or "").strip().lower()
            if sid in ambiguous and verdict in ("impl", "test"):
                got[sid] = verdict
                why[sid] = " ".join(str(item.get("reason") or "").split())[:200]
    for sid in ambiguous:
        # 分诊没有给出可用的判定时保守处理：不为一条来路不明的失败去改实现
        got.setdefault(sid, "test")
        why.setdefault(sid, "分诊未给出判定，按测试处理")
    groups = state.get("test_triage_groups") or {}
    for sid, verdict in got.items():
        for member in [str(x) for x in groups.get(sid) or [sid]]:
            verdicts[member] = verdict
            reasons[member] = why[sid]
    state["test_verdicts"] = verdicts
    state["test_reasons"] = reasons
    state["test_triage_done"] = True
    impl = sum(1 for value_ in verdicts.values() if value_ == "impl")
    test = sum(1 for value_ in verdicts.values() if value_ == "test")
    return WorkflowValue(text=f"分诊：实现 {impl} 个，测试 {test} 个。", data=state)


# --------------------------------------------------------------------------- 节点：修复


def test_fix_brief(value: WorkflowValue) -> WorkflowValue:
    """本轮先修场景（快、不碰代码），再修实现（慢、改代码）：两个修复者在同一轮里按顺序跑。"""
    state = dict(value.data or {})
    last = state.get("test_last") or {}
    verdicts = state.get("test_verdicts") or {}
    gen = last.get("generated_failures") or []
    acc = last.get("acceptance_failures") or []
    impl_failures = [failure for failure in gen if verdicts.get(failure["id"]) == "impl"]
    test_failures = [failure for failure in gen if verdicts.get(failure["id"]) == "test"]
    # 一轮只派 TRIAGE_LIMIT 条：每条都要模型重写一整条步骤序列，派多了单轮就要十几分钟。
    # 先派没修过的，改过还在失败的排后面，留到后续轮次。
    tried = {str(x) for x in state.get("test_cases_tried") or []}
    test_failures.sort(key=lambda failure: (str(failure["id"]) in tried, str(failure["id"])))
    test_failures = test_failures[:TRIAGE_LIMIT]
    state["test_cases_tried"] = sorted(tried | {str(failure["id"]) for failure in test_failures})

    # 两类修复落在两棵不同的目录上，互不覆盖：场景修复快快做完，实现修复再动手，
    # 不必分成两轮——分轮时只要还有实现失败，判为测试写错的项永远排不上。
    busy = not state.get("test_done")
    state["fix_cases"] = bool(test_failures) and busy
    state["fix_impl"] = bool(acc or impl_failures) and busy
    state["test_cases_changed"] = False
    dispatch: dict[str, int] = {}
    if state["fix_cases"]:
        dispatch["测试"] = len(test_failures)
    if state["fix_impl"]:
        dispatch["实现"] = len(acc) + len(impl_failures)
    state["test_dispatch"] = dispatch

    if not dispatch:
        state["skip"] = True
        state["test_fix_start"] = 0.0
        return WorkflowValue(text="本轮不修。", data=state)

    run_dir = Path(state["run_dir"]).resolve()
    repo = run_dir / "repo"
    tests = run_dir / "tests"
    audit = run_dir / "impl" / "audit"
    audit.mkdir(parents=True, exist_ok=True)
    state["test_fix_start"] = time.time()
    state["test_audit_repo"] = _file_hashes(repo)
    state["test_audit_tests"] = _file_hashes(tests)

    state["skip"] = not state["fix_cases"]
    if state["skip"]:
        return WorkflowValue(text="本轮只修实现。", data=state)

    _snapshot(repo, audit / "repo")
    _snapshot(tests, audit / "tests")
    _, _, frs = _failure_targets(state, test_failures)
    patch = audit / "fix-cases.yaml"
    # 上一轮留下的补丁不能复用：本轮没写就当作没改
    patch.unlink(missing_ok=True)
    state["test_case_patch"] = str(patch)
    state["test_failed_tests"] = [str(failure["id"]) for failure in test_failures]
    by_id = {sc["id"]: sc for sc in state.get("test_generated") or []}
    failed_scenarios = [by_id[sid] for sid in state["test_failed_tests"] if sid in by_id]
    parts = [
        FIX_CASES_INSTRUCTIONS.format(path=patch),
        "被判为测试写错的场景（完整原文，可直接据此改写；不要再去读整个 scenarios.yaml）：\n"
        + yaml.safe_dump(failed_scenarios, allow_unicode=True, sort_keys=False, default_flow_style=False),
        "失败时的实际输出：\n" + _failure_block(test_failures, limit=20),
        "这些 FR 的规约原文（期望必须能在这里找到依据）：\n"
        + (_spec_slice(state, frs) if frs else "（没有对应的规约条目，宁可不写这条期望）"),
        "全局规则：\n" + _rules_block(state),
        "每条命令成功时的输出（逐字）：\n" + _output_block(state),
    ]
    return WorkflowValue(text="\n\n".join(parts), data=state)


def _apply_case_patch(current: list[dict], patch_path: Path,
                      allowed: set[str]) -> tuple[list[dict] | None, bool, list[str]]:
    """应用测试修复补丁：只允许删除或替换本轮失败过的场景，保留其余场景不动。"""
    if not patch_path.is_file():
        return None, False, [f"补丁文件不存在：{patch_path}"]
    try:
        data = yaml.safe_load(patch_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        return None, False, [f"补丁文件不是合法 YAML（日期/时刻要加引号）：{exc}"]
    if data is None:
        return None, False, ["补丁文件为空"]
    if isinstance(data, list):
        deletes, replaces = [], data
    elif isinstance(data, dict):
        unknown = sorted(str(key) for key in data if key not in ("delete", "replace"))
        if unknown:
            return None, False, [f"补丁里只能有 delete / replace 两个键，多了：{'、'.join(unknown)}"]
        deletes = data.get("delete") or []
        replaces = data.get("replace") or []
    else:
        return None, False, ["补丁必须是含 delete / replace 的 YAML 映射"]
    if not isinstance(deletes, list) or any(not isinstance(x, str) for x in deletes):
        return None, False, ["delete 必须是场景 id 字符串列表"]
    if not isinstance(replaces, list):
        return None, False, ["replace 必须是场景对象列表"]
    if not deletes and not replaces:
        return None, False, ["补丁里既没有 delete 也没有 replace"]

    current_by_id = {sc["id"]: sc for sc in current}
    problems: list[str] = []
    delete_ids: set[str] = set()
    for sid in deletes:
        if sid not in allowed:
            problems.append(f"delete 里的 {sid} 不是本轮失败场景")
        elif sid not in current_by_id:
            problems.append(f"delete 里的 {sid} 不在当前场景文件中")
        else:
            delete_ids.add(sid)

    replace_map: dict[str, dict] = {}
    for index, item in enumerate(replaces, 1):
        scenario, issues = _validate_scenario(item, f"补丁第 {index} 条")
        if issues:
            problems.extend(issues)
            continue
        sid = scenario["id"]
        if sid not in allowed:
            problems.append(f"replace 里的 {sid} 不是本轮失败场景")
        elif sid not in current_by_id:
            problems.append(f"replace 里的 {sid} 不在当前场景文件中")
        elif sid in delete_ids:
            problems.append(f"{sid} 同时出现在 delete 与 replace 里")
        elif sid in replace_map:
            problems.append(f"replace 里 id {sid} 重复")
        else:
            replace_map[sid] = scenario
    if problems:
        return None, False, problems

    merged: list[dict] = []
    for scenario in current:
        sid = scenario["id"]
        if sid in delete_ids:
            continue
        merged.append(replace_map.get(sid, scenario))
    changed = bool(delete_ids or replace_map)
    return merged, changed, []


def test_cases_check(value: WorkflowValue) -> WorkflowValue:
    """场景修复段的审计：测试修正不许改代码，只能通过补丁文件改本轮失败场景。"""
    state = dict(value.data or {})
    run_dir = Path(state["run_dir"]).resolve()
    repo = run_dir / "repo"
    tests = run_dir / "tests"
    audit = run_dir / "impl" / "audit"
    notes = list(state.get("test_notes") or [])
    before = dict(state.get("test_audit_tests") or {})
    scenario_path = tests / "scenarios.yaml"

    if state.get("fix_cases"):
        if _file_hashes(repo) != (state.get("test_audit_repo") or {}):
            _restore(audit / "repo", repo)
            notes.append("测试修正改动了 repo/，已恢复代码。")

        patch_path = Path(state.get("test_case_patch") or (audit / "fix-cases.yaml"))
        direct_changed = _file_hashes(tests) != before
        if patch_path.is_file():
            if direct_changed:
                _restore(audit / "tests", tests)
                notes.append("测试修正直接改了 tests/，已恢复；只采用补丁文件。")
            current, cur_problems = _load_scenarios_file(scenario_path)
            allowed = set(state.get("test_failed_tests") or [])
            if cur_problems:
                notes.append("当前场景文件不合法，补丁未应用：" + "；".join(cur_problems[:3]))
            else:
                merged, changed, problems = _apply_case_patch(current, patch_path, allowed)
                if problems:
                    notes.append("场景补丁未采用：" + "；".join(problems[:6]))
                elif changed and merged is not None:
                    _write_scenarios(scenario_path, merged)
                    _write_scenarios(run_dir / "impl" / "test-best" / "scenarios.yaml", merged)
                    state["test_generated"] = merged
                    notes.append(f"已应用场景补丁：{len(current)} → {len(merged)} 条。")
        elif direct_changed:
            # 兼容旧习惯：智能体没写补丁、直接改了 scenarios.yaml；合法就采用，不合法就回滚。
            scenarios, problems = _load_scenarios_file(scenario_path)
            if problems:
                _restore(audit / "tests", tests)
                notes.append("修正后的场景文件不合法，已恢复上一版。")
            else:
                _write_scenarios(run_dir / "impl" / "test-best" / "scenarios.yaml", scenarios)
                state["test_generated"] = scenarios
                notes.append("场景修正直接写入了 scenarios.yaml。")
        else:
            notes.append("测试修复没有写出补丁文件，场景保持原样。")

    # 本段结束后重新记哈希：实现修复段拿它核对 tests/ 没被改动。
    state["test_cases_changed"] = _file_hashes(tests) != before
    state["test_audit_repo"] = _file_hashes(repo)
    state["test_audit_tests"] = _file_hashes(tests)
    state["test_notes"] = notes
    return WorkflowValue(text="场景修正段结束。", data=state)


def _file_blocks(files: list[str], limit: int = INLINE_FILES_LIMIT) -> tuple[str, list[str]]:
    """把要改的文件内容拼成一段；放不下的文件列出来，留给修复者自己读。"""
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


def test_impl_brief(value: WorkflowValue) -> WorkflowValue:
    """实现修复段的指令：把该由代码承担的失败全部摆到修复者面前。"""
    state = dict(value.data or {})
    last = state.get("test_last") or {}
    verdicts = state.get("test_verdicts") or {}
    gen = last.get("generated_failures") or []
    acc = last.get("acceptance_failures") or []
    impl_failures = [failure for failure in gen if verdicts.get(failure["id"]) == "impl"]

    state["skip"] = not state.get("fix_impl")
    if state["skip"]:
        return WorkflowValue(text="本轮不修实现。", data=state)

    run_dir = Path(state["run_dir"]).resolve()
    repo = run_dir / "repo"
    tests = run_dir / "tests"
    audit = run_dir / "impl" / "audit"
    audit.mkdir(parents=True, exist_ok=True)
    # 场景修复段已经落盘，这里以它为准；实现修复不许再动 tests/。
    _snapshot(tests, audit / "tests")
    state["test_audit_tests"] = _file_hashes(tests)

    files, modules, frs = _failure_targets(state, acc + impl_failures)
    crash = _dispatch_problems(repo, state) if last.get("install_ok") else []
    # 全体验收失败/入口崩溃通常是入口或解析器的问题，而它们不归任何命令所有；
    # 不把这两个文件摆出来，修复者只会拿到业务模块，找不到根因。
    global_failure = (bool(crash) or not last.get("help_ok")
                      or (bool(acc) and int(last.get("acceptance_total") or 0) > 0
                          and int(last.get("acceptance_passed") or 0) == 0))
    if global_failure:
        dman = state.get("test_manifest") or _load_manifest(state)
        layout = state.get("impl_layout") or {}
        extra = [layout.get("entry_path"),
                 _parser_rel(dman, str(layout.get("entry_module") or ""))]
        for rel in extra:
            if not rel:
                continue
            path = str(repo / rel)
            if Path(path).is_file() and path not in files:
                files.append(path)
    parts = [
        FIX_IMPL_INSTRUCTIONS,
        f"上一轮：验收 {last.get('acceptance_passed')}/{last.get('acceptance_total')}，"
        f"生成场景 {last.get('generated_passed')}/{last.get('generated_total')}。",
        "验收场景的失败：\n" + _failure_block(acc),
        "被判为实现错误的生成场景：\n" + _failure_block(impl_failures),
        "这些失败场景的完整步骤（前面的步骤会改变状态，先按顺序看清再改代码）：\n"
        + _scenario_block(state, acc + impl_failures),
        "设计说明（数据布局与错误约定）：\n" + _readme(state)[:2500],
        "每条命令成功时的输出（逐字）：\n" + _output_block(state),
        "全局规则：\n" + _rules_block(state),
        "这些模块的规约原文（改之前先对照）：\n"
        + (_spec_slice(state, frs) if frs else "（按模块职责与设计说明）"),
    ]
    if modules:
        parts.append("涉及模块：" + "、".join(modules))
    if files:
        parts.append("这些代码文件（用完整路径读写，别改别的文件）：\n"
                     + "\n".join(f"- {path}" for path in files))
        blocks, skipped = _file_blocks(files)
        if blocks:
            parts.append("这些文件的当前内容（直接据此改，不要再去读）：\n" + blocks)
        if skipped:
            parts.append("这几个文件太长或读不到，确实需要时再用 read_file 看：\n"
                         + "\n".join(f"- {path}" for path in skipped))
    if not last.get("install_ok"):
        parts.append("安装失败：" + str(last.get("install_detail") or ""))
    elif crash:
        # 装得上不等于跑得起来：参数名对不上（cli 读 args.action、parser 给的是 sub）这类
        # 问题只在真跑一条命令时才炸，而且一炸就是全部场景，必须先摆到修复者面前。
        parts.append("入口真的跑起来时的崩溃（每个命令都会这样，先修这个再修业务规则）：\n"
                     + "\n".join(f"- {item}" for item in crash))
    if not last.get("help_ok"):
        parts.append("--help 检查失败：" + str(last.get("help_detail") or ""))
        diag = _entry_problems(repo, state)
        if diag:
            parts.append("入口诊断：\n" + "\n".join(f"- {item}" for item in diag))
        trace = _entry_traceback(repo, state)
        if trace:
            parts.append("运行入口 --help 时的报错：\n```\n" + trace + "\n```")
    if last.get("conformance_problems"):
        parts.append("设计一致性问题：\n"
                     + "\n".join(f"- {item}" for item in last["conformance_problems"]))
    return WorkflowValue(text="\n\n".join(parts), data=state)


def test_fix_check(value: WorkflowValue) -> WorkflowValue:
    """审计实现修复的范围：实现不能改 tests/；记录分派数、代价与这一轮有没有真的改动。"""
    state = dict(value.data or {})
    run_dir = Path(state["run_dir"]).resolve()
    repo = run_dir / "repo"
    tests = run_dir / "tests"
    audit = run_dir / "impl" / "audit"
    notes = list(state.get("test_notes") or [])

    if state.get("fix_impl") and _file_hashes(tests) != (state.get("test_audit_tests") or {}):
        _restore(audit / "tests", tests)
        notes.append("实现修复改动了 tests/，已恢复原场景文件。")

    changed = (_file_hashes(repo) != (state.get("test_audit_repo") or {})
               or _file_hashes(tests) != (state.get("test_audit_tests") or {})
               or bool(state.get("test_cases_changed")))
    state["test_changed_round"] = int(state.get("test_round") or 0) if changed else 0

    dispatch = dict(state.get("test_dispatch") or {})
    iterations = list(state.get("test_iterations") or [])
    if iterations:
        iterations[-1] = {**iterations[-1], "dispatch": dispatch}
        state["test_iterations"] = iterations
        _write_report(run_dir, iterations)

    started = float(state.get("test_fix_start") or 0)
    if started:
        observed = time.time() - started
        state["test_fix_cost"] = max(FIX_COST, min(900.0, observed * 1.2))
    state["test_notes"] = notes
    state["test_fix_done"] = True
    mode = "+".join(name for name, flag in
                    (("测试", state.get("fix_cases")), ("实现", state.get("fix_impl"))) if flag)
    return WorkflowValue(text=f"修复完成（{mode or '无'}）。", data=state)


# --------------------------------------------------------------------------- 节点：收尾


def test_finish(value: WorkflowValue) -> WorkflowValue:
    """按验收通过数恢复最好的仓库；保证场景文件合法且 report 至少一轮。"""
    state = dict(value.data or {})
    run_dir = Path(state["run_dir"]).resolve()
    repo = run_dir / "repo"
    tests = run_dir / "tests"
    best = run_dir / "impl" / "test-best"
    last = state.get("test_last") or {}

    last_score = [int(last.get("acceptance_passed") or 0),
                  int(last.get("generated_passed") or 0),
                  round(float(last.get("conformance") or 0.0), 3)]
    best_score = state.get("test_best_score")
    restored = "last"
    if (best / "repo").is_dir() and best_score and list(best_score) > last_score:
        _restore(best / "repo", repo)
        restored = "best"

    path = tests / "scenarios.yaml"
    scenarios, problems = _load_scenarios_file(path)
    if (problems or not path.is_file()) and (best / "scenarios.yaml").is_file():
        shutil.copy2(best / "scenarios.yaml", path)
        scenarios, problems = _load_scenarios_file(path)
        if not problems:
            restored += "+scenarios"
    if not path.is_file():
        _write_scenarios(path, [])

    # 审计副本只用于修复时的哈希比对，交上去只是把仓库重复好几份；
    # 虚拟环境建在仓库外，跑到收尾就没有用了，一并删掉（与 Lab 3 用完即删的思路一致）。
    shutil.rmtree(run_dir / "impl" / "audit", ignore_errors=True)
    shutil.rmtree(best, ignore_errors=True)
    venv = _VENVS.pop(str(run_dir), None)
    if venv is not None:
        shutil.rmtree(venv, ignore_errors=True)

    iterations = list(state.get("test_iterations") or [])
    if not iterations:
        iterations = [{"round": 1, "scenarios": 0, "passed": 0, "dispatch": {}}]
    _write_report(run_dir, iterations)
    state["test_iterations"] = iterations
    state["test_finish"] = {
        "restored": restored,
        "best_score": best_score,
        "last_score": last_score,
        "scenarios": len(scenarios),
    }
    text = (f"测试模块结束：场景 {len(scenarios)} 条；最后一轮 "
            f"{int(last.get('generated_passed') or 0)}/{int(last.get('generated_total') or 0)} 通过，"
            f"验收 {int(last.get('acceptance_passed') or 0)}/{int(last.get('acceptance_total') or 0)}；"
            f"版本恢复：{restored}。")
    return WorkflowValue(text=text, data=state)