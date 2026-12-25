# 设计说明（memo）

## 数据文件布局
默认数据文件为运行目录下 `data.json`，不存在时由 `store.load` 创建为空骨架（R-007）。顶层三个键：
- `decks`：list，元素 `{id: str, name: str, new_limit: int, review_limit: int}`；
- `cards`：list，元素 `{id: int, deck: str, front: str, back: str, box: int(0-5), reps: int, lapses: int, due_date: "YYYY-MM-DD"|null, suspended: bool}`；
- `logs`：list，元素 `{id: int, deck: str, card: int, date: "YYYY-MM-DD", grade: str, box_before: int, box_after: int}`。
卡片编号、日志序号均全局从 1 递增，只有成功命令占用（R-007）；name/front/back 存去掉首尾空白的文本（R-009）。读写一律 UTF-8（R-001）。`cli` 负责 load，成功修改后 save；失败命令不落盘（R-010）。

## 错误与退出码
0 成功；2 参数格式/空文本/范围/用法错误；3 牌组或卡片不存在；4 业务规则违反（R-006）。`pkg/errors` 的 `MemoError(message, code)` 及子类 `ValidationError`(2)、`NotFoundError`(3)、`BusinessError`(4) 承载错误。业务模块按 R-006 顺序校验并抛出（单值格式与空文本 → 牌组/卡片存在 → 业务规则，只报第一个错误，如 FR-001 先 R-001 再查重复）。`cli.main` 捕获 `MemoError`，向 stderr 输出恰好一行 `error: <说明>`（此时 stdout 为空）并返回 `code`。命令行用法错误由 `parser` 生成的解析器报出，同样 stderr 以 `error: ` 开头、退出码 2（R-006）。

## 输出约定
数据行只写 stdout，列间两个空格，行尾无多余空格，无表头无颜色（R-005）。卡片编号写作 `#<n>` 不带前导零；日期 `YYYY-MM-DD`；无到期日显示 `-`（R-001/R-009）。状态标签优先级 `suspended` > `new`(box=0) > `learning`(R-009)。百分比精确十进制四舍五入一位小数，格式 `<数值>%`（R-005）。仅 `due` 汇总行区分单复数：1 为 `1 card`，否则 `<n> cards`（R-004/R-005）。排序：deck list 按牌组标识升序（FR-002）；card list、history 按编号升序（FR-005/FR-010）；review/due 先 due_date 升序再编号升序（R-004）；forecast 按日期升序（FR-013）。review 输出 `Review <n>` 组与 `New <m>` 组，两组均为 0 时只输出 `No cards to review`（R-004）；其余空数据提示按各 FR 原样输出。
