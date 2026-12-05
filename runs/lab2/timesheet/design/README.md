# ts 设计说明

## 数据文件布局
数据集中在工作目录的 `data.json`（UTF-8），仅由 `store` 读写（S-001~S-010），业务模块只改内存中的 db dict；写回时按本布局序列化。顶层结构：
- `employees`：对象，键为工号（R-003），值 `{"name": str, "rate": str}`；rate 以字符串保存，计算时转 `Decimal`，保证十进制精确与两位小数（R-007）。
- `projects`：对象，键为项目代码，值 `{"name": str, "budget": int | null, "closed": bool}`；budget 为整数小时，未提供记 null（S-003）；close 只翻转 closed，已有工时照常参与统计（S-004）。
- `entries`：数组，按 id 顺序，每项 `{"id": int, "employee": str, "project": str, "date": "YYYY-MM-DD", "start": "HH:MM", "end": "HH:MM", "note": str}`；date 为开始日期（R-004）；跨午夜记录原样保存较早的结束时刻，时长计算时才视为次日（R-004）。
- `next_id`：int，下一个编号；id 从 1 递增，删除后不复用（S-006）。
数据文件不存在视为空库；`import` 的目标文件不存在报 file not found，退出码 3。

## 错误与退出码映射
退出码（R-009、NFR-002）：0 成功（含 --help，NFR-001）；2 参数错误；3 不存在；4 业务规则。`errors` 中三个异常各带 code 与 message（不含 `error: ` 前缀）：`FormatError`→2、`NotFoundError`→3、`RuleError`→4。抛出点：`format` 抛 FormatError（R-001~R-003、R-007，含 invalid rate、invalid budget、empty name）；`store` 抛 NotFoundError（文件缺失）；业务模块抛 NotFoundError（员工/项目/编号不存在，S-006~S-008）与 RuleError（已存在、已关闭、closed 记录、超 12 小时、重叠，S-001~S-006）。检查顺序固定为 R-009：先 format 校验参数，再查存在性，最后按各 FR 顺序查业务规则，只报第一个（S-006）。`cli` 统一捕获 `TsError`，向 stderr 打印 `error: <msg>` 并返回对应退出码，出错时 stdout 不输出任何内容。import 的坏行不走异常：跳过并在 stderr 提示，坏 header 则整体报 bad header（退出码 2，S-009）；summary 的 invalid range 为 FormatError（S-015）。

## 输出约定
- stdout 只承载业务输出与成功提示；stderr 只承载错误信息与 import 跳过提示（R-009、S-009）。
- 列表行各列间用两个空格分隔（R-010，S-002/S-005/S-008）；集合为空时单行输出 `No employees` / `No projects` / `No entries`（S-002/S-005/S-015）。
- 时长一律 `<小时>:<两位分钟>`，小时不补零，基于 R-005 的 15 分钟取整后分钟数（R-006）；金额保留两位小数（R-007）。
- 日期 `YYYY-MM-DD`、时刻 `HH:MM`（R-001、R-002）；跨午夜记录在 entries 行结束时刻后加 `+1`（S-008）；周为 Mon~Sun（R-008、S-011）。
- 排序：employee list 按工号升序、project list 按代码升序（S-002/S-005）；entries 按开始日期时刻升序、相同按编号升序（S-008）；project report 按工时降序、相同按工号升序（S-014）；summary 按项目代码升序（S-015）。
- 预算行百分比保留一位小数，超 100% 时行末加两个空格和 `OVER`（S-014）。

## 分层约定
`cli` 负责把 argv 解析为类型化参数（含 R-011 的十进制整数）、调用业务模块并把 `list[str]` 结果逐行打印到 stdout；业务模块不做 I/O（`entries` 的 CSV 读写与 `store` 的文件读写除外）；所有跨切片校验（员工/项目存在性）由 `employee_project` 与 `entries` 内部完成，`stats` 通过 `entries` 复用范围筛选逻辑。
