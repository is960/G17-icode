# 设计说明

## 数据文件布局

数据库为当前目录下 `data.json`，顶层 dict 含四个键（S-002、S-008、S-019）：

- `readers`：list，每项 `{"id": str, "name": str, "type": "student"|"staff", "status": "active"|"suspended"}`。
- `books`：list，每项 `{"id": str, "title": str, "author": str（可空）, "copies": int, "loans": int, "holds": list}`；`holds` 每项 `{"id": str（读者证号）, "status": "waiting"|"ready"}`，按队列顺序存放（S-006、S-018）。可借数不存储，按 R-009 现算。
- `loans`：list，每项 `{"reader": str, "book": str, "borrowed": "YYYY-MM-DD", "due": "YYYY-MM-DD", "renewals": int}`（S-014、S-023）。
- `fines`：list，每项 `{"reader": str, "book": str, "date": "YYYY-MM-DD", "amount": str, "paid": str}`；金额以十进制字符串存储，避免浮点误差（R-004）。

`cli.main` 负责 `store.load` / `store.save`；改动型命令成功后保存。

## 错误与退出码映射

所有错误在业务模块中抛 `store.LibError`（带 `code` 属性与消息体），`cli` 捕获后把消息写 stderr 并返回退出码（R-005）：

| 退出码 | 含义 | 来源 |
| --- | --- | --- |
| 0 | 成功 | 全部 |
| 2 | 参数错误：非法日期/编号/金额/文本、非法表头、非法 limit、argparse 用法错误 | `store` 校验函数、`import_export`、`parser` |
| 3 | 读者/书/文件不存在 | 各业务模块存在性检查 |
| 4 | 违反业务规则（S-011 等所列） | 各业务模块 |

检查顺序按 R-006：参数格式 → 读者存在 → 书存在 → FR 列出的业务规则顺序；只报第一个错。错误时 stdout 不输出任何内容。

## 输出约定

- stdout 只放结果行（业务模块返回 `list[str]`，`cli` 逐行打印）；stderr 只放 `error: <说明>`（R-005）。导入跳过行写 stderr（S-021）。
- 列表列间用两个空格分隔；空列表输出各 FR 规定的提示语，如 `No readers`、`No loans`（R-011）。
- 单复数：1 时用 `1 copy`/`1 day`/`1 loan`，否则复数（R-011，S-005、S-012、S-023）。
- 金额一律两位小数（R-004，S-002、S-019、S-024）；日期一律 `YYYY-MM-DD`（R-001）。
- 排序：reader/book 列表按编号升序（S-004、S-009）；loans 按应还日期升序再书号升序（S-014）；overdue 按逾期天数降序再证号、书号升序（S-015）；top 按次数降序再书号升序，名次并列跳号（S-025）；导出按证号、书号升序（S-023）。
- 作者省略显示为 `-`（R-003）；`Held for <证号>` 行在总数行之后（R-010，S-006）。
- 整数参数按十进制解析、允许前导零（R-012，S-005）。
