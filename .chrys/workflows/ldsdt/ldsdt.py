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
      ─► impl-verify                                                      安装、跑全部验收场景、留最好一版
      ─► impl-done

Lab 4 在实现之后接上测试模块（详见 testflow.py）：
    … ─► impl-done ─► test-setup
      ─► 8 路窄目标测试设计（边界值、错误优先级、状态序列、输出格式、功能交叉各拆窄目标），
         每波 4 路并行，每路独立校验重做
      ─► test-merge
      ─► loop(test-run ─► 机械分诊 ─► 歧义按同因分组交分诊智能体 ─► 每轮只派一个修复者 ─► fix-check
              ─► 覆盖补缺（可跳过）)
                                                                         最多 5 轮，验收优先保留最好版本
      ─► test-finish

时间策略：只有「失败有替代路径」的步骤才有超时，且只用在 Python 节点的子进程上（安装、单场景、
--help）与启动前的跳过闸门。智能体节点一律不设 timeout、不设节点级重试——节点失败会取消它所在的
循环并终止整轮，没有补偿分支；时间控制只在 Python 闸门里做（不够就置 skip 跳过这一步）。
网关卡住时由人手动重启整轮。框架内部的请求级重试照常生效。
"""

import json
import re
from pathlib import Path

from chrys.workflows import Retry, WorkflowBuilder, WorkflowValue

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
    IMPL_REPAIR_ROUNDS,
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
    impl_repair_brief,
    impl_repair_check,
    impl_verify,
    impl_finish,
)
from testflow import (
    MAX_FIX_ROUNDS,
    TEST_ATTEMPTS,
    TEST_METHODS,
    combine_parts,
    coverage_brief,
    coverage_merge,
    test_cases_check,
    test_fix_brief,
    test_fix_check,
    test_finish,
    test_impl_brief,
    test_merge,
    test_part_brief_at,
    test_part_check_at,
    test_part_wave_gate,
    test_run,
    test_setup,
    test_triage_brief,
    test_triage_check,
)

# 课程系统统一用 ldsdt-qwen；显式指定，避免跟随交互会话的默认模型。
MODEL = "ldsdt-qwen"

# 智能体节点一律不设 timeout、不设节点级重试：
#   · 框架内部已经对流停滞、断连、限流做请求级重试，重试会接着已有对话继续，不会重跑
#     已完成的工具调用。外面再叠一层节点级超时+重试，只会把「网关慢」变成「节点失败」。
#   · 节点失败会取消它所在的循环并终止整轮运行（DSL 没有「失败后继续」），所以即便
#     是选做步骤（分诊、修复者、覆盖补缺）也不能靠 timeout 兜底——一次 300 秒的超时
#     反而会把还剩半小时预算的运行提前判死（实测 library 的分诊在 5.0 分钟超时，整轮
#     以 node_failed 结束，后面的修复一轮都没跑到）。
#   · 时间控制只在 Python 节点的闸门里做：剩余时间不够就置 skip 跳过这一步。
# 网关卡住时由人手动重启整轮，不让设计为了迁就网关而变差。
NO_IDLE_TOOL_HINT = ("不要调用 sleep、load_skill、run_skill_script 等与当前任务无关的工具；"
                     "没有需要加载的技能，也不需要等待；完成当前任务后直接给出最终回复。")


def agent_node(builder, name: str, profile: str, *, suffix: str | None = None):
    hint = NO_IDLE_TOOL_HINT if not suffix else f"{NO_IDLE_TOOL_HINT}\n{suffix}"
    return builder.agent(name, model=MODEL, profile=profile, timeout=None,
                         retry=Retry(max_attempts=1), instructions_suffix=hint)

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


def _deadline_seconds(lab: int, run_dir: Path) -> int:
    """单次运行的总时间闸门。

    - 期末产物固定落在 final/run/：课程给 120 分钟（7200 秒），内部留 300 秒收尾给 6900；
    - Lab 4 给 90 分钟（5400 秒），内部留 100 秒给 5300；
    - Lab 1–3 给 45 分钟（2700 秒）。
    """
    resolved = run_dir.resolve()
    if resolved.name == "run" and resolved.parent.name == "final":
        return 6900
    return 5300 if lab >= 4 else 2700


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
        # 总时限只是「还开不开下一步」的闸门：Lab 4 要在 90 分钟里放下四个模块，
        # 期末要在 120 分钟里放下四个模块加最多五轮测试修复；智能体节点本身不设超时。
        state["deadline"] = _deadline_seconds(lab, run_dir)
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
    agent = agent_node(scope, "warmup", "ldsdt-warmup")
    check = scope.python("warmup-check", warmup_check, timeout=120)
    scope.edge(brief, agent)
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


def build_spec_plan(scope):
    """循环体：规则与切片两半并行做；哪一半不合格就只重跑那一半。"""
    start = scope.python("spec-plan-start", plan_start, timeout=60)
    rules_brief = scope.python("spec-rules-brief", plan_rules_brief, timeout=60)
    slices_brief = scope.python("spec-slices-brief", plan_slices_brief, timeout=60)
    rules_agent = agent_node(scope, "spec-plan-rules", "ldsdt-spec-planner")
    slices_agent = agent_node(scope, "spec-plan-slices", "ldsdt-spec-planner")
    check = scope.python("spec-plan-check", plan_check, timeout=120)
    for brief, agent in ((rules_brief, rules_agent), (slices_brief, slices_agent)):
        scope.edge(start, brief)
        scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([start, rules_agent, slices_agent], check, combine=combine_plan)
    return start, check


def build_spec_group(scope, index):
    """一路分组：只整理第 index 组小节；不合格就地重做这一组，与其他组互不影响。"""
    brief = scope.python(f"spec-group-brief-{index}", group_brief_at(index), timeout=60)
    agent = agent_node(scope, f"spec-writer-{index}", "ldsdt-spec-writer")
    check = scope.python(f"spec-group-check-{index}", group_check_at(index), timeout=120)
    scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


def build_design(scope):
    """循环体：模块与接口 → 追溯与计划；不合格就带着问题重做需要重做的那一步。"""
    arch = scope.python("design-arch-brief", arch_brief, timeout=60)
    architect = agent_node(scope, "design-architect", "ldsdt-design-architect")
    arch_check_node = scope.python("design-arch-check", arch_check, timeout=120)
    scope.edge(arch, architect, when=lambda v: not (v.data or {}).get("arch_skip"))
    scope.join([arch, architect], arch_check_node, combine=combine_reply)

    plan = scope.python("design-plan-brief", design_plan_brief, timeout=60)
    planner = agent_node(scope, "design-planner", "ldsdt-design-planner")
    plan_check_node = scope.python("design-plan-check", design_plan_check, timeout=120)
    scope.edge(arch_check_node, plan)
    scope.edge(plan, planner, when=lambda v: not (v.data or {}).get("plan_skip"))
    scope.join([plan, planner], plan_check_node, combine=combine_reply)
    return arch, plan_check_node


def build_impl_scaffold(scope):
    """循环体：脚手架智能体写 pyproject/README/包入口，安装探针校验。"""
    brief = scope.python("impl-scaffold-brief", impl_scaffold_brief, timeout=60)
    agent = agent_node(scope, "impl-scaffold", "ldsdt-impl-scaffold")
    check = scope.python("impl-scaffold-check", impl_scaffold_check, timeout=420)
    scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


def build_impl_entry(scope):
    """循环体（入口专轨）：只写入口模块；它单次最长，单独占一路，不拖住业务模块的批次。"""
    brief = scope.python("impl-entry-brief", impl_entry_brief, timeout=60)
    slot = scope.python("impl-entry-task-brief", make_task_brief(0), timeout=60)
    writer = agent_node(scope, "impl-writer-entry", "ldsdt-impl-writer")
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
        writer = agent_node(scope, f"impl-writer-{index}", "ldsdt-impl-writer")
        scope.edge(brief, slot)
        scope.edge(slot, writer, when=lambda v: not (v.data or {}).get("skip"))
        writers.append(writer)
    check = scope.python("impl-task-check", impl_task_check, timeout=420)
    scope.join([brief, *writers], check, combine=combine_batch)
    return brief, check


def build_impl_repair(scope):
    """循环体：自检后针对集成失败修代码，重新自检，最多两轮。"""
    brief = scope.python("impl-repair-brief", impl_repair_brief, timeout=60)
    agent = agent_node(scope, "impl-repair", "ldsdt-impl-integrator",
                       suffix="这次是集成自检失败后的修复：可以修改目标仓库里的任意文件，"
                              "不要改 run_dir/spec、design 或需求文档；改完由工作流重新跑验收。")
    check = scope.python("impl-repair-check", impl_repair_check, timeout=900)
    scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


def build_test_part(scope, index):
    """一路测试设计：写自己的场景文件；格式不合格就只重做这一路。"""
    brief = scope.python(f"test-part-brief-{index}", test_part_brief_at(index), timeout=60)
    agent = agent_node(scope, f"test-designer-{index}", "ldsdt-test-designer")
    check = scope.python(f"test-part-check-{index}", test_part_check_at(index), timeout=60)
    scope.edge(brief, agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([brief, agent], check, combine=combine_reply)
    return brief, check


def build_test_iter(scope):
    run = scope.python("test-run", test_run, timeout=900)
    triage_brief = scope.python("test-triage-brief", test_triage_brief, timeout=60)
    triage = agent_node(scope, "test-triage", "ldsdt-test-triage")
    triage_check = scope.python("test-triage-check", test_triage_check, timeout=60)
    fix_brief = scope.python("test-fix-brief", test_fix_brief, timeout=300)
    test_agent = agent_node(
        scope, "test-fixer-cases", "ldsdt-test-designer",
        suffix="这次不是新写场景文件，而是修正被判为测试写错的场景："
               "只写消息里给出的 fix-cases.yaml 补丁文件，不要改 tests/scenarios.yaml，也不要改代码。")
    cases_check = scope.python("test-cases-check", test_cases_check, timeout=180)
    impl_brief = scope.python("test-impl-brief", test_impl_brief, timeout=300)
    impl_agent = agent_node(scope, "test-fixer-impl", "ldsdt-impl-integrator")
    fix_check = scope.python("test-fix-check", test_fix_check, timeout=180)

    scope.chain(run, triage_brief)
    scope.edge(triage_brief, triage, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([triage_brief, triage], triage_check, combine=combine_reply)
    scope.chain(triage_check, fix_brief)
    # 同一轮里先修场景（只动 tests/）再修实现（只动 repo/），两段各自审计。
    scope.edge(fix_brief, test_agent, when=lambda v: bool((v.data or {}).get("fix_cases")))
    scope.join([fix_brief, test_agent], cases_check, combine=combine_reply)
    scope.chain(cases_check, impl_brief)
    scope.edge(impl_brief, impl_agent, when=lambda v: bool((v.data or {}).get("fix_impl")))
    scope.join([impl_brief, impl_agent], fix_check, combine=combine_reply)
    coverage_brief_node = scope.python("test-coverage-brief", coverage_brief, timeout=60)
    coverage_agent = agent_node(scope, "test-coverage", "ldsdt-test-designer")
    coverage_merge_node = scope.python("test-coverage-merge", coverage_merge, timeout=120)
    scope.chain(fix_check, coverage_brief_node)
    scope.edge(coverage_brief_node, coverage_agent, when=lambda v: not (v.data or {}).get("skip"))
    scope.join([coverage_brief_node, coverage_agent], coverage_merge_node, combine=combine_reply)
    return run, coverage_merge_node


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
impl_verify_node = wf.python("impl-verify", impl_verify, timeout=900)
impl_repair_loop = wf.loop("impl-repair-loop", body=build_impl_repair,
                           until=lambda v: bool((v.data or {}).get("impl_repair_done")),
                           max_iterations=IMPL_REPAIR_ROUNDS)
impl_done_node = wf.python("impl-done", impl_finish, timeout=300)
impl_lab3_done_node = wf.python("impl-lab3-done", finish, timeout=60)

test_setup_node = wf.python("test-setup", test_setup, timeout=180)
test_part_loops = [
    wf.loop(f"test-part-loop-{index}",
            body=lambda scope, index=index: build_test_part(scope, index),
            until=lambda v: bool((v.data or {}).get("test_part_done")),
            max_iterations=TEST_ATTEMPTS)
    for index in range(TEST_METHODS)
]
# 12 路窄目标分三波、每波 4 路并行：网关单请求有 600 秒时限，实测每路约 25 token/s，
# 一次回复连同推理超过约 1.4 万 token 就会超时（超时后框架整段重发，一次白等十分钟）。
# 所以把测试设计拆成 12 个窄目标、每路只写 4 条场景、只给与本路相关的规约条目，
# 单次回复远低于时限；每波 4 路用满 iCode 的并发上限。
TEST_WAVE = 4
test_merge_node = wf.python("test-merge", test_merge, timeout=120)
test_iter_loop = wf.loop("test-iter-loop", body=build_test_iter,
                         until=lambda v: bool((v.data or {}).get("test_done")),
                         max_iterations=MAX_FIX_ROUNDS + 1)
test_finish_node = wf.python("test-finish", test_finish, timeout=300)

wf.start(prepare_node)
wf.switch(prepare_node, [(lambda v: (v.data or {}).get("lab") >= 1, plan_loop)], default=warmup_loop)
for group_loop in group_loops:
    wf.edge(plan_loop, group_loop)
wf.join([plan_loop, *group_loops], groups_merge_node, combine=combine_groups)
wf.chain(groups_merge_node, finalize_node)
wf.switch(finalize_node, [(lambda v: (v.data or {}).get("lab") >= 2, design_loop)], default=spec_done_node)
# Lab 4 按「需求 → 设计 → 实现 → 测试」的顺序推进：先把 40 分的验收产物做出来，
# 再做场景设计与迭代。每写完一路场景都会立刻落盘，后续智能体卡住也不丢已经生成的场景。
wf.switch(design_loop, [(lambda v: (v.data or {}).get("lab") >= 3, impl_setup_node)],
          default=design_done_node)
wf.chain(impl_setup_node, impl_scaffold_loop, impl_stub_node, impl_task_loop)
wf.edge(impl_stub_node, impl_entry_loop)
wf.join([impl_stub_node, impl_task_loop, impl_entry_loop], impl_verify_node, combine=combine_tracks)
wf.chain(impl_verify_node, impl_repair_loop, impl_done_node)
wf.switch(impl_done_node, [(lambda v: (v.data or {}).get("lab") >= 4, test_setup_node)],
          default=impl_lab3_done_node)
test_waves = [test_part_loops[i:i + TEST_WAVE] for i in range(0, TEST_METHODS, TEST_WAVE)]
for part_loop in test_waves[0]:
    wf.edge(test_setup_node, part_loop)
for wave_index, wave in enumerate(test_waves[1:], start=1):
    gate = wf.python(f"test-part-wave-{wave_index}", test_part_wave_gate, timeout=60)
    wf.join(test_waves[wave_index - 1], gate, combine=combine_parts)
    for part_loop in wave:
        wf.edge(gate, part_loop)
wf.join(test_waves[-1], test_merge_node, combine=combine_parts)
wf.chain(test_merge_node, test_iter_loop)
wf.chain(test_iter_loop, test_finish_node)
wf.chain(warmup_loop, finish_node)
wf.output(finish_node)
wf.output(spec_done_node)
wf.output(design_done_node)
wf.output(impl_lab3_done_node)
wf.output(test_finish_node)
workflow = wf.build()