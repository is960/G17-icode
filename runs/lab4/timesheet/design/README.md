# ts 设计说明

## 数据文件布局
单个 JSON 文件 `ts_data.json`（当前目录下），由 `store.load`/`store.save` 统一读写，空库结构：
- `employees`：dict，键为工号（R-003），值 `{"name": str, "rate": str}`；rate 存字符串（最多两位小数），供 Decimal 精确运算（R-007）。
- `projects`：dict，键为项目代码（R-003），值 `{"name": str, "budget": int | null, "closed": bool}`；budget 为正整数小时（S-003）。
- `entries`：list，元素 `{"id": int, "employee": str, "project": str, "date": str, "start": str, "end": str, "note": str}`；id 从 1 递增、删除后不复用（S-006）；date 为开始日期 `YYYY-MM-DD`（R-004）。
- `next_id`：int，下一条记录编号（store.next_id 取用后自增）。
任何修改命令成功后由 cli 调用 save 持久化。

## 错误与退出码映射
异常全部定义在 `errors`，均为 `TsError` 子类并带 `exit_code` 属性：`ValidationError`→2（参数/用法错误，R-009）、`NotFoundError`→3（员工/项目/记录/文件不存在）、`BusinessError`→4（业务规则违反：重复登记、项目已关闭、时长超 12 小时、时间重叠等）。
`errors` 的校验函数（parse_date、parse_time、check_id、check_project_code）直接抛 ValidationError，信息保留原值（R-001/R-002/R-003）。各业务模块按 R-009 顺序检查：先按参数出现顺序校验格式，再查存在性，最后按 FR 列出顺序查业务规则，只抛第一个。`cli.main` 捕获 `TsError`，向 stderr 输出 `error: <说明>`（stdout 无输出，R-009）并返回 `exit_code`；argparse 用法错误返回 2。导入的行级错误由 `records.import_csv` 自行写 stderr（格式 `line <n>: ...`），不抛异常（S-009）。

## 输出约定
- 业务接口返回 `list[str]`（单行也用列表）或确认行文本，`cli` 逐行打印到 stdout；空结果输出固定行 `No employees`/`No projects`/`No entries`（S-002/S-005/S-008）。
- 列表列间用两个空格分隔（R-010）；数量 1 用单数（`1 entry`），否则复数（R-010）。
- 时长显示 `<小时>:<两位分钟>`，小时不补零（R-006），统一走 `store.fmt_hours`；凡参与统计的时长先经 `store.round_minutes` 按 15 分钟取整（R-005）。
- 金额两位小数（R-007）；预算百分比一位小数、超 100% 行末追加 `  OVER`（S-014）。
- 排序：员工按工号升序（S-002）、项目按代码升序（S-005/S-015）、记录按开始日期时刻升序、相同时按编号升序（S-008/S-010）、project report 按工时降序、工时相同按工号升序（S-014）。
- 跨午夜记录在 entries 输出的结束时刻后加 `+1`（S-008）；week 固定输出 Mon~Sun 七天加 Total 与 Overtime（S-011）。
