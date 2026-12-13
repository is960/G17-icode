# /// script
# requires-python = ">=3.12,<3.13"
# [tool.chrys]
# python = "../../../.venv"
# ///
"""LDSDT 学生系统入口：需求文档 → 各模块产物。当前实现 Lab 0–Lab 3。

评测工具这样启动本工作流：
    icode-zju workflow run ldsdt --trust --json --timeout <秒> \
        --input '{"requirement": "<需求文档绝对路径>", "run_dir": "<本次运行目录绝对路径>", "lab": <N>}'

固定契约（不要改）：
  - 工作流 ID 为 ldsdt（即本文件夹名），模块顶层必须有 `workflow = wf.build()`；
  - 起点节点接收上面的 JSON 文本；
  - 各 Lab 要求的产物写在 run_dir 下（Lab 0 是 warmup/fr-list.json，Lab 1 是 spec/，
    Lab 2 是 design/，Lab 3 是 repo/）；
  - 不得导入或调用课程工具包 ldsdt_kit（包括运行 `ldsdt` 命令），评测运行时导入会直接失败。

Lab 0 的链路：
    prepare ─► loop(warmup-brief ─► warmup(智能体) ─► warmup-check) ─► finish

Lab 1 的链路：
    prepare ─► loop(spec-plan-brief ─► spec-planner ─► spec-plan-check)   规则表与切片
            ─► spec-group-loop-{0,1,2} 三路并行，各整理自己那一组 FR
            ─► spec-groups-merge                                         把三路条目合成一份
            ─► spec-finalize                                              派生索引与接口目录

Lab 2 在 Lab 1 之后接上设计模块：
    … ─► spec-finalize ─► loop(design-arch-brief ─► design-architect ─► design-arch-check
                              ─► design-plan-brief ─► design-planner ─► design-plan-check)
                       ─► design-done

Lab 3 在 Lab 2 之后接上实现模块（详见 implflow.py）：
    … ─► design-loop ─► impl-setup
      ─► loop(scaffold-brief ─► impl-scaffold ─► scaffold-check)          写打包文件与 ldsdt-run.json
      ─► impl-stubs                                                      按 manifest 生成只有签名的存根
      ─► loop(batch-brief ─► {task-brief-0..2 ─► impl-writer-0..2} ─► join ─► task-check)
                                                                         一批 3 个模块，入口排最前
      ─► loop(verify-brief ─► impl-fixer ─► verify-check)                安装、跑场景、按失败项修复
      ─► impl-done

时间策略：只有「失败有替代路径」的步骤才有超时（Python 装跑检查的子进程、以及启动前的跳过
闸门）；智能体节点一律不设 timeout、不设节点级重试——节点失败就是整次运行失败，没有补偿分支。
"""

import json
import re
from pathlib import Path

from chrys.workflows import WorkflowBuilder, WorkflowValue

from specformat import extract_json, normalize_fr_id
from specflow import (
    group_brief_at,
    group_check_at,
    lab1_prepare,
    plan_start,
    plan_rules_brief,
    plan_slices_brief,
    combine_plan,
    plan_check,
    spec_finalize,
    split_head,
)
from designflow import arch_brief, arch_check, plan_brief as design_plan_brief, plan_check as design_plan_check
from implflow import (
    BATCH_SIZE,
    TASK_TRIES,
    combine_batch,
    combine_entry,
    combine_tracks,
    impl_setup,
    impl_scaffold_brief,
    impl_scaffold_check,
    impl_stubs,
    impl_batch_brief,
    impl_entry_brief,
    impl_entry_check,
    make_task_brief,
    impl_task_check,
    impl_verify_brief,
    impl_verify_check,
    impl_finish,
)

# 课程系统统一用 ldsdt-qwen；显式指定，避免跟随交互会话的默认模型。
MODEL = "ldsdt-qwen"

# 需求分析的分组并行度：iCode 单次运行最多 4 个并发智能体，留一个余量。
SPEC_BRANCHES = 3
# 每组最多重做几次（含第一次）：与 specflow.MAX_ATTEMPTS 一致。
SPEC_ATTEMPTS = 2

wf = WorkflowBuilder("LDSDT system", description="需求文档 → 各模块产物")

FR_RE = re.compile(r"\*\*(FR-\d{3})\*\*")


def parse_requirement(text: str) -> tuple[dict, list[str]]:
    """需求文档 → (YAML 头部的字典, 「功能需求」一节里的 FR 编号)。"""
    meta, body = split_head(text)
    section = re.search(r"^#[ \t]*功能需求[ \t]*$(.*?)(?=^#[ \t]|\Z)", body, re.M | re.S)
    ids: list[str] = []
    for fr in FR_RE.findall(section.group(1) if section else body):
        if fr not in ids:
            ids.append(fr)
    return meta, ids


def prepare(value: WorkflowValue) -> WorkflowValue:
    """解析评测输入，建立输出目录，解析需求文档，把需求交给下一个节点。"""
    args = json.loads(value.text)
    run_dir = Path(args["run_dir"])
    run_dir.mkdir(parents=True, exist_ok=True)
    requirement = Path(args["requirement"]).read_text(encoding="utf-8")
    meta, expected = parse_requirement(requirement)
    lab = int(args.get("lab") or 0)
    interface = meta.get("interface") if isinstance(meta.get("interface"), dict) else {}
    state = {
        "run_dir": str(run_dir),
        "lab": lab,
        "requirement": requirement,
        "requirement_id": str(meta.get("id") or "").strip(),
        "command_name": str(interface.get("command_name") or "").strip(),
        "expected": expected,
        "feedback": "",
        "attempt": 0,
        "best_score": -1.0,
    }
    if lab >= 1:
        state.update(lab1_prepare(requirement))
        state["expected"] = state["frs"]
        # 单次运行的上限：Lab 1 用 15 分钟，Lab 2 起 25 分钟；Lab 3 要同时走设计、
        # 实现与自检，需求也比前两轮大，需求分析留到 1000 秒。
        state["gate_seconds"] = 1000 if lab >= 3 else (720 if lab >= 2 else 660)
    if lab == 0:
        (run_dir / "warmup").mkdir(parents=True, exist_ok=True)
    return WorkflowValue(text=requirement, data=state)


# --------------------------------------------------------------------------- Lab 0


BRIEF = """请阅读下面的需求文档，列出其中全部功能需求（编号以 FR- 开头的条目）。

只回复一个 JSON 对象，不要代码块、不要前言、不要解释：
{"requirement_id": "<文档开头 YAML 头部的 id>", "frs": [{"id": "FR-001", "summary": "一句话概括"}]}

要求：frs 恰好包含文档里的全部 FR 编号，不多不少；每条 summary 用一句中文概括，不能为空。"""


def warmup_brief(value: WorkflowValue) -> WorkflowValue:
    """把需求文档（和上一轮的整改意见）拼成交给智能体的消息。"""
    state = dict(value.data or {})
    state["attempt"] = int(state.get("attempt") or 0) + 1
    parts = [BRIEF]
    if state.get("feedback"):
        parts.append("上一轮的结果不合格，问题如下，请修正后重新输出完整的全部条目：\n" + str(state["feedback"]))
    parts.append("===== 需求文档开始 =====\n" + str(state.get("requirement") or "") + "\n===== 需求文档结束 =====")
    return WorkflowValue(text="\n\n".join(parts), data=state)


def combine_reply(sources) -> WorkflowValue:
    """汇合「送给智能体的消息」与「智能体的回复」：恢复状态，text 用回复。

    智能体节点被条件连线跳过时只剩一个来源，此时把回复当作空文本。
    """
    state = dict(sources[0].value.data or {})
    reply = sources[1].value.text if len(sources) > 1 else ""
    return WorkflowValue(text=reply or "", data=state)


def combine_groups(sources) -> WorkflowValue:
    """把几路并行分组的状态合成一份：条目取并集，被闸门跳过的组也合并。"""
    base = dict(sources[0].value.data or {})
    entries: dict[str, dict] = {}
    skipped: list[list[int]] = []
    gate = False
    for source in sources:
        data = dict(source.value.data or {})
        entries.update(data.get("entries") or {})
        for group in data.get("skipped_groups") or []:
            if list(group) not in skipped:
                skipped.append(list(group))
        gate = gate or bool(data.get("group_gate_hit"))
    base.update(entries=entries, skipped_groups=skipped, group_gate_hit=gate)
    return WorkflowValue(text="", data=base)


def spec_groups_merge(value: WorkflowValue) -> WorkflowValue:
    """合并后的状态交给 spec-finalize。"""
    return WorkflowValue(text=value.text, data=value.data)


def score_frs(rows: list[dict], expected: list[str]) -> float:
    """按编号覆盖率 × summary 非空比例估计质量，用于在多轮结果间保留更好的一份。"""
    if not rows:
        return 0.0
    want, got = set(expected), {r["id"] for r in rows}
    jaccard = len(want & got) / len(want | got) if (want | got) else 0.0
    filled = sum(1 for r in rows if r["summary"].strip())
    return jaccard * filled / len(rows)


def warmup_check(value: WorkflowValue) -> WorkflowValue:
    """解析智能体的 JSON、校验 FR 编号不多不少、把结果写进 <run_dir>/warmup/fr-list.json。"""
    state = dict(value.data or {})
    expected: list[str] = list(state.get("expected") or [])
    reply = value.text or ""
    problems: list[str] = []
    rows: list[dict] = []
    seen: set[str] = set()

    data = extract_json(reply)
    if not isinstance(data, dict) or not isinstance(data.get("frs"), list):
        problems.append("回复里没有找到含 frs 数组的 JSON 对象")
    else:
        for item in data["frs"]:
            if not isinstance(item, dict):
                problems.append(f"frs 里有不是对象的条目：{item!r}")
                continue
            fr_id = normalize_fr_id(item.get("id"))
            if fr_id is None:
                problems.append(f"无法识别的编号：{item.get('id')!r}")
                continue
            if fr_id in seen:
                problems.append(f"{fr_id} 重复出现")
                continue
            seen.add(fr_id)
            summary = " ".join(str(item.get("summary") or "").split())
            if not summary:
                problems.append(f"{fr_id} 的 summary 为空")
            rows.append({"id": fr_id, "summary": summary})

    missing = [fr for fr in expected if fr not in seen]
    extra = sorted(fr for fr in seen if fr not in expected)
    if missing:
        problems.append("缺少这些功能需求：" + "、".join(missing))
    if extra:
        problems.append("这些编号不属于文档的功能需求，应删除：" + "、".join(extra))
    if not expected:
        problems.append("没能从需求文档中解析出功能需求（文档缺少「功能需求」一节？）")

    rows.sort(key=lambda r: r["id"])
    fr_list = {"requirement_id": state.get("requirement_id", ""), "frs": rows}
    target = Path(state["run_dir"]) / "warmup" / "fr-list.json"
    score = score_frs(rows, expected)
    previous = float(state.get("best_score", -1.0))
    if score >= previous:  # 多轮重做时，只让更好的结果落盘
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(fr_list, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    ok = not problems
    if ok:
        text = f"fr-list.json 已写入，共 {len(rows)} 条功能需求。"
    else:
        text = "第 %d 轮不合格：%s" % (state.get("attempt") or 0, "；".join(problems))
    return WorkflowValue(text=text, data={**state, "ok": ok, "feedback": "\n".join(problems),
                                          "best_score": max(previous, score)})


def finish(value: WorkflowValue) -> WorkflowValue:
    """收尾。"""
    return WorkflowValue(text=value.text, data=value.data)


# --------------------------------------------------------------------------- 图


def build_warmup(scope):
    """循环体：生成提示 → 智能体列 FR → 校验并写盘。"""
    brief = scope.python("warmup-brief", warmup_brief, timeout=60)
    agent = scope.agent("warmup", model=MODEL, profile="ldsdt-warmup")
    check = scope.python("warmup-check", warmup_check, timeout=120)
    scope.edge(brief, agent)
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


def build_spec_plan(scope):
    """循环体：规则与切片两半并行做；哪一半不合格就只重跑那一半。"""
    start = scope.python("spec-plan-start", plan_start, timeout=60)
    rules_brief = scope.python("spec-rules-brief", plan_rules_brief, timeout=60)
    slices_brief = scope.python("spec-slices-brief", plan_slices_brief, timeout=60)
    rules_agent = scope.agent("spec-plan-rules", model=MODEL, profile="ldsdt-spec-planner")
    slices_agent = scope.agent("spec-plan-slices", model=MODEL, profile="ldsdt-spec-planner")
    check = scope.python("spec-plan-check", plan_check, timeout=120)
    for brief, agent in ((rules_brief, rules_agent), (slices_brief, slices_agent)):
        scope.edge(start, brief)
        scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([start, rules_agent, slices_agent], check, combine=combine_plan)
    return start, check


def build_spec_group(scope, index):
    """一路分组：只整理第 index 组小节；不合格就地重做这一组，与其他组互不影响。"""
    brief = scope.python(f"spec-group-brief-{index}", group_brief_at(index), timeout=60)
    agent = scope.agent(f"spec-writer-{index}", model=MODEL, profile="ldsdt-spec-writer")
    check = scope.python(f"spec-group-check-{index}", group_check_at(index), timeout=120)
    scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


def build_design(scope):
    """循环体：模块与接口 → 追溯与计划；不合格就带着问题重做需要重做的那一步。"""
    arch = scope.python("design-arch-brief", arch_brief, timeout=60)
    architect = scope.agent("design-architect", model=MODEL, profile="ldsdt-design-architect")
    arch_check_node = scope.python("design-arch-check", arch_check, timeout=120)
    scope.edge(arch, architect, when=lambda v: not (v.data or {}).get("arch_skip"))
    scope.join([arch, architect], arch_check_node, combine=combine_reply)

    plan = scope.python("design-plan-brief", design_plan_brief, timeout=60)
    planner = scope.agent("design-planner", model=MODEL, profile="ldsdt-design-planner")
    plan_check_node = scope.python("design-plan-check", design_plan_check, timeout=120)
    scope.edge(arch_check_node, plan)
    scope.edge(plan, planner, when=lambda v: not (v.data or {}).get("plan_skip"))
    scope.join([plan, planner], plan_check_node, combine=combine_reply)
    return arch, plan_check_node


def build_impl_scaffold(scope):
    """循环体：脚手架智能体写 pyproject/README/包入口，安装探针校验。"""
    brief = scope.python("impl-scaffold-brief", impl_scaffold_brief, timeout=60)
    agent = scope.agent("impl-scaffold", model=MODEL, profile="ldsdt-impl-scaffold")
    check = scope.python("impl-scaffold-check", impl_scaffold_check, timeout=420)
    scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


def build_impl_entry(scope):
    """循环体（入口专轨）：只写入口模块；它单次最长，单独占一路，不拖住业务模块的批次。"""
    brief = scope.python("impl-entry-brief", impl_entry_brief, timeout=60)
    slot = scope.python("impl-entry-task-brief", make_task_brief(0), timeout=60)
    writer = scope.agent("impl-writer-entry", model=MODEL, profile="ldsdt-impl-writer")
    check = scope.python("impl-entry-check", impl_entry_check, timeout=420)
    scope.edge(brief, slot)
    scope.edge(slot, writer, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([brief, writer], check, combine=combine_entry)
    return brief, check


def build_impl_tasks(scope):
    """循环体：一批同时填 BATCH_SIZE 个业务模块；不合格的模块留在队列里下一批重做。"""
    brief = scope.python("impl-batch-brief", impl_batch_brief, timeout=60)
    writers = []
    for index in range(BATCH_SIZE):
        slot = scope.python(f"impl-task-brief-{index}", make_task_brief(index), timeout=60)
        writer = scope.agent(f"impl-writer-{index}", model=MODEL, profile="ldsdt-impl-writer")
        scope.edge(brief, slot)
        scope.edge(slot, writer, when=lambda v: not (v.data or {}).get("skip"))
        writers.append(writer)
    check = scope.python("impl-task-check", impl_task_check, timeout=420)
    scope.join([brief, *writers], check, combine=combine_batch)
    return brief, check


def build_impl_verify(scope):
    """循环体：安装 → 跑验收场景 → 只把失败项反馈给智能体；最多两轮修复。"""
    brief = scope.python("impl-verify-brief", impl_verify_brief, timeout=60)
    agent = scope.agent("impl-fixer", model=MODEL, profile="ldsdt-impl-integrator")
    check = scope.python("impl-verify-check", impl_verify_check, timeout=900)
    scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


prepare_node = wf.python("prepare", prepare)
warmup_loop = wf.loop("warmup-loop", body=build_warmup,
                      until=lambda v: bool((v.data or {}).get("ok")), max_iterations=2)
finish_node = wf.python("finish", finish)
spec_done_node = wf.python("spec-done", finish)
design_done_node = wf.python("design-done", finish)

plan_loop = wf.loop("spec-plan-loop", body=build_spec_plan,
                    until=lambda v: bool((v.data or {}).get("ok")), max_iterations=3)
group_loops = [
    wf.loop(f"spec-group-loop-{index}", body=lambda scope, index=index: build_spec_group(scope, index),
            until=lambda v: bool((v.data or {}).get("done")), max_iterations=SPEC_ATTEMPTS)
    for index in range(SPEC_BRANCHES)
]
groups_merge_node = wf.python("spec-groups-merge", spec_groups_merge, timeout=60)
finalize_node = wf.python("spec-finalize", spec_finalize, timeout=180)
design_loop = wf.loop("design-loop", body=build_design,
                      until=lambda v: bool((v.data or {}).get("design_done")), max_iterations=2)
impl_setup_node = wf.python("impl-setup", impl_setup, timeout=180)
impl_scaffold_loop = wf.loop("impl-scaffold-loop", body=build_impl_scaffold,
                             until=lambda v: bool((v.data or {}).get("scaffold_done")), max_iterations=2)
impl_stub_node = wf.python("impl-stubs", impl_stubs, timeout=120)
impl_task_loop = wf.loop("impl-task-loop", body=build_impl_tasks,
                         until=lambda v: bool((v.data or {}).get("impl_done")), max_iterations=10)
impl_entry_loop = wf.loop("impl-entry-loop", body=build_impl_entry,
                          until=lambda v: bool((v.data or {}).get("impl_entry_done")), max_iterations=TASK_TRIES)
impl_verify_loop = wf.loop("impl-verify-loop", body=build_impl_verify,
                           until=lambda v: bool((v.data or {}).get("impl_verify_done")), max_iterations=4)
impl_done_node = wf.python("impl-done", impl_finish, timeout=300)

wf.start(prepare_node)
wf.switch(prepare_node, [(lambda v: (v.data or {}).get("lab") >= 1, plan_loop)], default=warmup_loop)
for group_loop in group_loops:
    wf.edge(plan_loop, group_loop)
wf.join([plan_loop, *group_loops], groups_merge_node, combine=combine_groups)
wf.chain(groups_merge_node, finalize_node)
wf.switch(finalize_node, [(lambda v: (v.data or {}).get("lab") >= 2, design_loop)], default=spec_done_node)
wf.switch(design_loop, [(lambda v: (v.data or {}).get("lab") >= 3, impl_setup_node)], default=design_done_node)
wf.chain(impl_setup_node, impl_scaffold_loop, impl_stub_node, impl_task_loop)
wf.edge(impl_stub_node, impl_entry_loop)
wf.join([impl_stub_node, impl_task_loop, impl_entry_loop], impl_verify_loop, combine=combine_tracks)
wf.chain(impl_verify_loop, impl_done_node)
wf.chain(warmup_loop, finish_node)
wf.output(finish_node)
wf.output(spec_done_node)
wf.output(design_done_node)
wf.output(impl_done_node)
workflow = wf.build()