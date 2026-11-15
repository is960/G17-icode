# /// script
# requires-python = ">=3.12,<3.13"
# [tool.chrys]
# python = "../../../.venv"
# ///
"""LDSDT 学生系统入口：需求文档 → 各模块产物。当前实现 Lab 0（warmup/fr-list.json）。

评测工具这样启动本工作流：
    icode-zju workflow run ldsdt --trust --json --timeout <秒> \
        --input '{"requirement": "<需求文档绝对路径>", "run_dir": "<本次运行目录绝对路径>", "lab": <N>}'

固定契约（不要改）：
  - 工作流 ID 为 ldsdt（即本文件夹名），模块顶层必须有 `workflow = wf.build()`；
  - 起点节点接收上面的 JSON 文本；
  - 各 Lab 要求的产物写在 run_dir 下（Lab 0 是 warmup/fr-list.json，见课程网站）；
  - 不得导入或调用课程工具包 ldsdt_kit（包括运行 `ldsdt` 命令），评测运行时导入会直接失败。

Lab 0 的链路：
    prepare ─► loop(warmup-brief ─► warmup(智能体) ─► warmup-check) ─► finish
  智能体只回复 JSON 文本；warmup-check 解析、校验（编号不多不少）并写盘，不合格则把问题
  作为反馈交给下一轮重做。
"""

import json
import re
from pathlib import Path

import yaml
from chrys.workflows import Retry, WorkflowBuilder, WorkflowValue

wf = WorkflowBuilder("LDSDT system", description="需求文档 → 各模块产物")

FR_RE = re.compile(r"\*\*(FR-\d{3})\*\*")
FR_ID_RE = re.compile(r"FR[-\s]?(\d{1,3})", re.I)


def parse_requirement(text: str) -> tuple[str, list[str]]:
    """需求文档 → (YAML 头部的 id, 「功能需求」一节里的 FR 编号)。"""
    text = text.lstrip("\ufeff")
    meta: dict = {}
    body = text
    m = re.match(r"^---[ \t]*\n(.*?)\n---[ \t]*\n", text, re.S)
    if m:
        try:
            loaded = yaml.safe_load(m.group(1))
        except yaml.YAMLError:
            loaded = None
        meta = loaded if isinstance(loaded, dict) else {}
        body = text[m.end():]
    section = re.search(r"^#[ \t]*功能需求[ \t]*$(.*?)(?=^#[ \t]|\Z)", body, re.M | re.S)
    ids: list[str] = []
    for fr in FR_RE.findall(section.group(1) if section else body):
        if fr not in ids:
            ids.append(fr)
    return str(meta.get("id") or "").strip(), ids


def prepare(value: WorkflowValue) -> WorkflowValue:
    """解析评测输入，建立输出目录，解析需求文档，把需求交给下一个节点。"""
    args = json.loads(value.text)
    run_dir = Path(args["run_dir"])
    (run_dir / "warmup").mkdir(parents=True, exist_ok=True)
    requirement = Path(args["requirement"]).read_text(encoding="utf-8")
    requirement_id, expected = parse_requirement(requirement)
    state = {
        "run_dir": str(run_dir),
        "lab": args.get("lab", 0),
        "requirement": requirement,
        "requirement_id": requirement_id,
        "expected": expected,
        "feedback": "",
        "attempt": 0,
        "best_score": -1.0,
    }
    return WorkflowValue(text=requirement, data=state)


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


def combine_warmup(sources) -> WorkflowValue:
    """汇合「送给智能体的消息」与「智能体的回复」：恢复状态，text 用回复。"""
    state = dict(sources[0].value.data or {})
    return WorkflowValue(text=sources[1].value.text or "", data=state)


def extract_json(raw: str) -> dict | None:
    """从回复里找出第一个能解析的 JSON 对象（容忍 ```json 代码块等包装）。"""
    start = raw.find("{")
    while start >= 0:
        try:
            obj = json.JSONDecoder().raw_decode(raw[start:])[0]
        except ValueError:
            start = raw.find("{", start + 1)
            continue
        if isinstance(obj, dict):
            return obj
        start = raw.find("{", start + 1)
    return None


def normalize_fr_id(value) -> str | None:
    """FR-1 / fr-001 / FR 001 → FR-001；认不出返回 None。"""
    m = FR_ID_RE.search(str(value or ""))
    return f"FR-{int(m.group(1)):03d}" if m else None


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


def build_warmup(scope):
    """循环体：生成提示 → 智能体列 FR → 校验并写盘。"""
    brief = scope.python("warmup-brief", warmup_brief, timeout=60)
    agent = scope.agent("warmup", profile="ldsdt-warmup", timeout=240,
                        retry=Retry(max_attempts=2, backoff=3))
    check = scope.python("warmup-check", warmup_check, timeout=120)
    scope.edge(brief, agent)
    scope.join([brief, agent], check, combine=combine_warmup)
    return brief, check


prepare_node = wf.python("prepare", prepare)
warmup_loop = wf.loop("warmup-loop", body=build_warmup,
                      until=lambda v: bool((v.data or {}).get("ok")), max_iterations=2)
finish_node = wf.python("finish", finish)

wf.start(prepare_node)
wf.chain(prepare_node, warmup_loop, finish_node)
wf.output(finish_node)
workflow = wf.build()
