# 设计说明

## 数据文件布局

单一 JSON 文件 `ts_data.json`（由环境变量或固定名给出，由 `store.load/save` 负责，进程结束前写回）：

- `"employees"`: `工号(str, E+3 位数字, R-003) -> {"name": str, "rate": str}`；`rate` 以字符串存原始两位小数文本，计算时用 `Decimal`（R-007）。
- `"projects"`: `代码(str, 3–6 位大写字母) -> {"name": str, "status": "open"|"closed", "budget": int|null}`。
- `"entries"`: 数组，按创建顺序即编号（下标+1，删除不复用，FR-006）：`{"employee": str, "project": str, "date": str(YYYY-MM-DD, R-001), "start": str(HH:MM, R-002), "end": str, "note": str|null, "minutes": int}`。`minutes` 存按 R-005 取整后的分钟数，是唯一的时长事实来源。

## 错误与退出码映射

所有错误统一抛 `store.AppError`，属性 `message`（已含 `error: ` 前缀的说明文本）与 `exit_code`：参数错误=2，不存在（员工/项目/记录/文件，R-009）=3，业务冲突=4。业务模块（employees/hours/stats）负责校验与抛错；顺序按 R-009：先参数格式（R-001~R-004、rate/budget/id），再存在性（用 `get_employee/get_project` 抛 3），最后各 FR 内列出的业务规则，只报第一个。`cli.main` 捕获 `AppError` 写入 stderr 并返回 `exit_code`；argparse 用法错误由 `parser` 产生的 SystemExit(2) 透传；成功返回 0。成功时 stdout 无错误内容，错误时 stdout 为空（R-009）。

## 输出约定

- stdout 只写成功输出，每行一个业务模块返回 `list[str]` 中的一行，`cli` 逐行 `print`；空列表且规约要求空行（如 `No employees`，FR-002/005）或要求 `No entries`（FR-008）时由对应函数返回该行文本。
- 列分隔一律两个空格（R-010）；计数字样按 1 用单数、否则复数（R-010）。
- 时长统一由 `store.format_duration` 输出 `<小时>:<两位分钟>`，小时不补零（R-006）；空日显示 `0:00`（FR-011）。
- 金额保留两位小数，`Decimal` 四舍五入（R-007）；预算百分比保留一位小数（FR-014）。
- 排序：员工/项目按代码升序（FR-002/005/015）；entries 按开始日期时刻升序、再编号升序，跨午夜结束时刻加 `+1`（FR-008）；project report 按工时降序、同工号升序（FR-014）；week 按 Mon–Sun（R-008）。
- 整数参数允许前导零，按十进制解析（R-011）；CSV 导入表头必须恰好为 `employee,project,date,start,end,note`（FR-009），导出表头为 `id,employee,project,date,start,end,minutes`（FR-010）。
