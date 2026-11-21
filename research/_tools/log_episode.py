#!/usr/bin/env python3
"""当场追加一条观察记录到 <仓库>/research/observation_log.csv。

放在 <仓库>/research/_tools/ 下，默认写入上一级的 research/ 目录。

用法：
    python research/_tools/log_episode.py \
        --who B --tool icode --subtask lab1 \
        --goal "让 spec/index.json 通过 ldsdt grade 的合法性检查" \
        --delegation plan_first --verification grade \
        --outcome success --problems P12 --recovery "FR 编号提取改由 Python 节点做" \
        --frustration 3 --start "2026-11-27 15:10"

组号自动从仓库目录名推断（G17-icode → G17），也可用 --group 覆盖。

设计要点：
- 片段编号自动递增，格式 <组号>-E<三位序号>
- end 默认取当前时间，自动算时长
- 时长不在 5–40 分钟区间会提示（多半是片段切错了或事后补记）
- 沿用现有 CSV 的编码（有 BOM 用 BOM，无 BOM 不加），不破坏 Excel 打开
"""

import argparse
import csv
import os
import re
import sys
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

TOOLS = os.path.dirname(os.path.abspath(__file__))
RESEARCH = os.path.dirname(TOOLS)
REPO = os.path.dirname(RESEARCH)
LOG = os.path.join(RESEARCH, "observation_log.csv")

FIELDS = [
    "episode_id", "who", "tool", "subtask", "start", "end", "goal",
    "delegation", "verification", "interventions", "outcome",
    "problems", "recovery", "frustration", "quote",
]

DELEGATION = ["whole", "plan_first", "stepwise", "explain_only", "manual"]
VERIFICATION = ["read_diff", "run", "grade", "manual_test", "ask_ai", "none"]
OUTCOME = ["success", "partial", "fail", "abandon"]
FMT = "%Y-%m-%d %H:%M"


def die(msg):
    print("错误: " + msg, file=sys.stderr)
    sys.exit(1)


def detect_group(override=None):
    if override:
        return override.strip()
    m = re.match(r"^([Gg]\d+)", os.path.basename(REPO))
    if m:
        return m.group(1).upper()
    die("无法从仓库目录名推断组号（当前为 %s），请用 --group 指定，如 --group G17"
        % os.path.basename(REPO))


def file_encoding(path):
    """沿用文件现有编码：开头有 BOM 就带 BOM 写，否则用纯 UTF-8。"""
    with open(path, "rb") as f:
        return "utf-8-sig" if f.read(3) == b"\xef\xbb\xbf" else "utf-8"


def ensure_log():
    if os.path.exists(LOG):
        return
    os.makedirs(RESEARCH, exist_ok=True)
    with open(LOG, "w", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow(FIELDS)
    print("已新建 " + LOG)


def next_episode_id(group):
    if not os.path.exists(LOG):
        return 1
    pat = re.compile(r"^" + re.escape(group) + r"-E(\d{3})$")
    maxn = 0
    with open(LOG, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            m = pat.match((row.get("episode_id") or "").strip())
            if m:
                maxn = max(maxn, int(m.group(1)))
    return maxn + 1


def parse_time(s):
    for fmt in (FMT, "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    die("时间格式应为 YYYY-MM-DD HH:MM，收到: " + s)


def main():
    p = argparse.ArgumentParser(description="追加一条观察记录")
    p.add_argument("--group", help="组号，默认从仓库目录名推断")
    p.add_argument("--who", choices=["A", "B"])
    p.add_argument("--tool", choices=["aiwork", "icode"])
    p.add_argument("--subtask")
    p.add_argument("--goal", help="一句话、可判断成败的具体目标")
    p.add_argument("--delegation", choices=DELEGATION, help="交给 AI 的方式")
    p.add_argument("--verification", choices=VERIFICATION, help="怎么验证的")
    p.add_argument("--interventions", default="",
                   help="类型=次数，分号分隔，如 interrupt=2;rollback=1")
    p.add_argument("--outcome", choices=OUTCOME)
    p.add_argument("--problems", default="", help="P 编码，逗号分隔，如 P12,P13")
    p.add_argument("--recovery", default="", help="只写做了什么，不写评价")
    p.add_argument("--frustration", type=int, choices=range(0, 6))
    p.add_argument("--quote", default="")
    p.add_argument("--start", help="片段开始时间 YYYY-MM-DD HH:MM")
    p.add_argument("--end", help="片段结束时间。不给则取当前时间；补记历史片段时才给")
    args = p.parse_args()

    missing = [k for k in ("who", "tool", "subtask", "goal", "delegation",
                           "verification", "outcome", "frustration", "start")
               if getattr(args, k) is None]
    if missing:
        die("缺少必填参数: " + ", ".join("--" + m for m in missing))

    group = detect_group(args.group)
    ensure_log()
    enc = file_encoding(LOG)

    if args.problems:
        bad = [c for c in args.problems.replace("，", ",").split(",")
               if c.strip() and not re.fullmatch(r"P\d{1,2}", c.strip())]
        if bad:
            die("问题编码应形如 P1 / P12，收到: " + ",".join(bad))

    start = parse_time(args.start)
    backfill = args.end is not None
    end = parse_time(args.end) if backfill else datetime.now().replace(second=0, microsecond=0)
    if end < start:
        die("end 早于 start，检查是否写错")
    if end > datetime.now():
        die("end 晚于当前时间，检查是否写错")

    eid = "%s-E%03d" % (group, next_episode_id(group))
    minutes = int((end - start).total_seconds() // 60)

    row = {
        "episode_id": eid,
        "who": args.who,
        "tool": args.tool,
        "subtask": args.subtask,
        "start": start.strftime(FMT),
        "end": end.strftime(FMT),
        "goal": args.goal,
        "delegation": args.delegation,
        "verification": args.verification,
        "interventions": args.interventions,
        "outcome": args.outcome,
        "problems": args.problems.replace("，", ","),
        "recovery": args.recovery,
        "frustration": args.frustration,
        "quote": args.quote,
    }

    with open(LOG, "a", encoding=enc, newline="") as f:
        csv.DictWriter(f, fieldnames=FIELDS).writerow(row)

    print("已记录 %s（%s → %s，%d 分钟）" % (eid, row["start"], row["end"], minutes))
    print("写入: " + LOG)
    if backfill:
        print("补记模式：请确认时间取自日志而不是凭记忆，并在 recovery 里注明来源。")

    if minutes < 5:
        print("提示: 不足 5 分钟。片段是 5–40 分钟，太短可以并入下一段。")
    elif minutes > 40:
        print("提示: 超过 40 分钟。目标中途变过吗？变了应另起一行。")
    if args.who == "A" and args.tool != "aiwork":
        print("提示: A 用 AiWork，tool 应为 aiwork。")
    if args.who == "B" and args.tool != "icode":
        print("提示: B 用 iCode，tool 应为 icode。")


if __name__ == "__main__":
    main()
