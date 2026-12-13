# 设计说明

## 数据文件布局
仓库根目录单一 JSON 文件 `library.json`，由 `store.load`/`store.save` 读写；不存在时 `load` 返回空库。顶层 dict 含五个键：
- `readers`：list，每项 `{id: str, name: str, type: "student"|"staff", status: "active"|"suspended"}`（S-001、S-003）。
- `books`：list，每项 `{id: str, title: str, author: str, copies: int}`；`author` 空串表示省略，显示为 `-`（R-003，S-005）。
- `loans`：list，每项 `{reader: str, book: str, borrowed: str, due: str, renewals: int}`；日期为 `YYYY-MM-DD` 字符串（R-001、R-008）；归还不删除，`top` 按每笔借阅的 `borrowed` 计历史借出（S-025）。
- `holds`：dict，键为书号，值为 `[{reader: str, state: "ready"|"waiting"}]`，按队列顺序保存，位置 N 从 1 起（R-010、S-016）。
- `fines`：dict，键为读者号，值为 `[{due: str, amount: Decimal, paid: Decimal}]`，按产生顺序（S-019）。
金额一律 `decimal.Decimal`，舍入到分（R-004）。

## 错误与退出码映射
业务模块抛出三类异常，由 `cli.main` 捕获，向 stderr 打印 `error: <说明>`（stdout 为空）并返回退出码（R-005）：
- 0：成功；2：`errors.UsageError`，由 `errors` 的校验函数抛出（R-001 日期、R-002 编号、R-003 姓名/书名、R-004 金额）或 argparse 用法错误（S-005、S-022、S-025 的格式类错误）；3：`errors.NotFoundError`，由 `readers.get_reader`、`catalog.get_book` 及 `importexport` 读文件时抛出（S-002、S-006、S-021）；4：`errors.BusinessError`，按各 FR 列出顺序检查并只报告第一个（R-006）。
校验函数统一在业务检查之前调用，保证参数错误优先（R-006）。

## 输出约定
- stdout 只输出正常结果；错误与导入跳过消息 `line <行号>: <原因>` 一律 stderr（R-005、S-021、S-022）。
- 列表每行一条，列间两个空格（R-011）；空列表输出对应 FR 的提示语，如 `No readers`（S-004、R-011）。
- 单复数：1 时用 `1 copy`、`1 day`，否则 `copies`、`days`（R-011）；每保留一个副本输出 `Held for <证号>`（R-010）。
- 金额一律两位小数（R-004）；日期一律 `YYYY-MM-DD`（R-001）。
- 排序：读者/书目列表按编号升序（S-004、S-009）；`loans` 按应还日期再书号升序（S-014）；`overdue` 逾期天数降序（S-015）；`top` 次数降序、并列名次相同后跳过（S-025）。
