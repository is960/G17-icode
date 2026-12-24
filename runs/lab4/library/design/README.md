# 设计说明

## 数据文件布局
数据文件为当前工作目录下的 `lib.json`，不存在时按空馆处理；每次命令成功后由 `cli` 调 `store.save` 写回。顶层 dict 三个键：
- `readers`：`dict[str, dict]`，值为 `name`(str)、`type`(`student`/`staff`)、`status`(`active`/`suspended`)、`fines`(罚款记录列表，按产生顺序，每条含 `returned`、`book`、`amount`(两位小数字符串)、`paid`(bool))。依据 FR-001、FR-019、R-003。
- `books`：`dict[str, dict]`，值为 `title`、`author`(空字符串表示省略，显示为 `-`)、`copies`(int 副本总数)、`borrows`(int 历史借出次数，续借不计)、`holds`(预约队列，按位置有序，每条含 `reader`、`status`(`waiting`/`ready`))。依据 FR-005、FR-016、FR-025、R-010。
- `loans`：借阅列表，每条含 `reader`、`book`、`borrowed`、`due`、`renewals`，日期均为 `YYYY-MM-DD` 字符串。依据 FR-011、FR-023、R-001。

## 错误与退出码
所有错误以异常上抛，由 `cli.main` 统一捕获：`errors.UsageError`→退出码 2，`errors.NotFoundError`→3，`errors.BusinessError`→4（R-005）。`store` 的 `parse_date`/`parse_id`/`parse_amount`/`clean_text` 抛 `UsageError`（对应 R-001~R-004）；「读者/书不存在」与导入文件不存在（FR-021）抛 `NotFoundError`；各 FR 业务规则抛 `BusinessError`。多条错误按 R-006 只报第一个：cli 先按参数顺序做格式校验，再调业务函数。argparse 用法错误退出 2。错误文本以 `error: <说明>` 写入 stderr，出错时 stdout 无任何输出（R-005）。

## 输出约定
成功命令的全部输出走 stdout，业务函数返回 `list[str]`，`cli` 逐行打印；多行按返回顺序（如 FR-012 的逾期行、R-010 的 `Held for <证号>` 行在结果行之后）。列表列间用两个空格分隔（R-011）；空列表输出对应 FR 的提示语（`No readers`/`No books`/`No loans` 等）。数量为 1 用单数 `1 copy`、`1 day`，否则复数（R-011）。金额一律两位小数（R-004），计算用 Decimal 四舍五入到分。日期一律 `YYYY-MM-DD`。排序：读者、书籍、检索均按编号升序（FR-004/009/010）；loans 按应还日期再书号升序（FR-014）；overdue 按逾期天数降序再证号、书号升序（FR-015）；罚款按产生顺序（FR-019）；top 按次数降序、同次书号升序，同次共用名次且下一名次跳过（FR-025）。导入跳过的行提示 `line <物理行号>: <原因>` 输出到 stderr（FR-021/FR-022）。
