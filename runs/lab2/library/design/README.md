# 设计说明（lib）

## 数据文件布局
全部状态保存在工作目录下的单个 JSON 文件 `library.json`：`store.load_db` 在文件不存在时创建并返回空库，`store.save_db` 在每条修改命令成功后整体写回。顶层字段：
- `readers`：dict，键为证号（R-002），值为 `{"name": str, "type": "student|staff", "status": "active|suspended"}`；
- `books`：dict，键为书号，值为 `{"title": str, "author": str, "copies": int}`，作者省略时存空串，显示时按 R-003 作 `-`；
- `loans`：list，按借出先后排列，元素 `{"reader", "book", "borrowed", "due", "renewals": int, "status": "active|returned"}`；已归还记录保留，供 FR-025 统计历史借出次数（续借不计新借出）；
- `holds`：list，即预约队列本身，元素 `{"reader", "book", "status": "waiting|ready"}`，位置即下标+1（FR-016）；
- `fines`：list，按产生顺序排列，元素 `{"reader", "book", "returned", "amount", "paid"}`；金额一律存两位小数字符串，运算用 `Decimal`，避免浮点误差（R-004）。
跨模块派生量直接读库计算，不额外持久化：可借副本按 R-009 由 `catalog.available_copies` 得出；未缴总额由 `fines.unpaid_total` 得出。

## 错误与退出码
所有错误以 `store.AppError` 抛出（携带面向用户的说明文本与退出码），沿调用链向上传播，由 `cli.main` 统一捕获：向 stderr 输出一行 `error: <说明>`（stdout 保持为空，R-005），返回对应退出码作为进程退出码。映射：
- 0：成功；
- 2：参数错误——日期/证号书号/文本/金额/limit 解析失败及副本数越界，由 `store` 的解析函数与 `cli` 抛；`error: bad header`、导入文件不存在以外的格式问题同码（FR-021/FR-022）；
- 3：不存在——读者/书由 readers、catalog 抛，文件不存在（`error: file not found: <文件>`）由 import_export 抛；
- 4：业务规则——由各业务模块按 FR 列出顺序检查、按 R-006 只抛第一个错误。

## 输出约定
成功输出到 stdout（多行以换行分隔、结尾一个换行），错误与导入告警到 stderr（`line <行号>: <原因>`，FR-021）。列表列间两个空格（R-011）；空列表输出各 FR 规定的提示语（`No readers`/`No books`/`No loans`/`No overdue loans`/`No holds`/`No fines`）。日期格式 `YYYY-MM-DD`（R-001）；金额输出恒两位小数、四舍五入到分（R-004），罚款上限 20.00、日费率与借期按 R-007。数量为 1 用单形（`1 copy`、`1 day`），否则复数（R-011；FR-005/FR-012/FR-015/FR-023）。排序：读者、书目按编号升序（FR-004/FR-009/FR-010）；借阅按应还日期升序、同按书号升序（FR-014）；逾期按天数降序、再按证号、书号升序（FR-015）；罚款按产生顺序（FR-019）；预约按队列顺序（FR-018）；top 按次数降序、次数相同按书号升序、同次数同名次且后续名次跳号（FR-025）；导出行按证号、书号升序（FR-023）。R-010 的 `Held for <证号>` 行附在对应命令输出末尾，每保留一个副本一行。
