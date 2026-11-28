#!/usr/bin/env python3
"""检查一次运行的 spec/ 是否符合 spec/FORMAT.md。

用法：
    python validators/spec.py <运行目录>/spec

退出码 0 表示通过，1 表示有问题（问题逐条打印到 stderr），2 表示用法错误。
检查逻辑与工作流里的校验节点共用 .chrys/workflows/ldsdt/specformat.py，
只用 Python 标准库与 PyYAML，不导入课程工具包。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".chrys" / "workflows" / "ldsdt"))

from specformat import check_spec_dir  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("用法：python validators/spec.py <运行目录>/spec", file=sys.stderr)
        return 2
    problems = check_spec_dir(Path(argv[1]))
    if not problems:
        print("spec 格式检查通过")
        return 0
    for problem in problems:
        print(f"- {problem}", file=sys.stderr)
    print(f"共 {len(problems)} 个问题", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))