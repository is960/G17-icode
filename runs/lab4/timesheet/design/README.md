# 设计说明（ts）

## 数据文件布局

数据存于 `data.json`（相对运行目录），由 store 的 load_db/save_db 读写，每次修改命令成功后 save_db 落盘。顶层结构（S-001~S-010）：

- `employees`：dict，工号 → `{"name": str, "rate": str}`；rate 存原始十进制字符串，计算时用 `decimal.Decimal`（R-007）。
- `projects`：dict，代码 → `{"name": str, "budget": int | None, "closed": bool}`（S-003/S-004）。
- `entries`：list，按编号顺序：`{"id": int, "employee": str, "project": str, "date": "YYYY-MM-DD", "start": "HH:MM", "end": "HH:MM", "note": str}`（S-006）；`next_id`：int，已删除编号不复用（FR-006）。

## 错误与退出码

三类异常均定义于 store：ValidationError（退出码 2，参数/格式错误，含 R-001~R-004、invalid rate/budget、invalid range）、NotFoundError（退出码 3，员工/项目/记录/文件不存在）、RuleError（退出码 4，业务规则：已存在、已关闭、项目关闭中、超 12 小时、重叠）。业务模块只负责在 R-009 规定顺序（参数格式 → 存在性 → 业务规则）下抛出第一个错误；cli.main 捕获这三类异常，将 `error: <说明>` 写入 stderr，stdout 保持为空（R-009），并返回对应退出码；argparse 用法错误返回 2；成功返回 0。import 中可跳过的行错误不抛异常：按 `line <行号>: <原因>` 直接写 stderr（FR-009），仅表头错误与文件不存在（FR-009）抛异常。

## 输出约定

- stdout 只放成功输出，每行一条；stderr 只放错误与导入告警（R-009）。
- 列分隔统一两个空格（R-010）；时长统一 `H:MM` 且 H 不补零（R-006）；金额两位小数（R-007）；空列表输出 `No employees`/`No projects`/`No entries`。
- 一切参与统计的时长先按 R-005 取整（round_duration）再格式化（fmt_duration）。
- 排序：员工/项目/summary 按代码升序；entries 按开始日期时刻升序、同刻按编号升序（FR-008/FR-010）；project report 按工时降序、同工时按工号升序（FR-014）。
- 范围 --from/--to 均含端点，省略为不限；--from 晚于 --to 抛 invalid range（R-009, FR-015）。
- 跨午夜记录在 entries 中结束时刻后加 `+1`（FR-008）；周从周一到周日（R-008）；加班百分比保留一位小数，超过 100% 行末追加警告标记（FR-014）。
