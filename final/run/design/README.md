# 设计说明（memo / flash-cards）

## 数据文件布局
单一 JSON 文件 `memo.json` 位于当前工作目录，首写时自动创建；顶层结构：
- `decks`：列表，每项 `{id: str, name: str, new_limit: int, review_limit: int}`；`id` 即牌组标识（S-001），名称存储前已去首尾空白（R-009）。
- `cards`：列表，每项 `{id: int, deck: str, front: str, back: str, box: int, reps: int, lapses: int, due_date: str | null, suspended: bool}`；`id` 全局递增、仅成功 `card add` 分配（R-007）；新卡 `due_date` 为 null（R-002、R-004）。
- `logs`：列表，每项 `{seq: int, deck: str, card: int, date: str, grade: str, box_before: int, box_after: int}`；`seq` 全局递增，仅成功 `grade` 追加（R-007、R-011）。
不存储任何派生计数，每日额度由当日日志推导（R-003）。

## 错误与退出码
errors 模块定义三个异常：ParamError→2、NotFoundError→3、BusinessError→4。`validate(value, kind)` 集中完成 R-001 的单值格式与空文本校验并返回规范化值（日期 ISO、编号去前导零、文本 strip），不通过即抛 ParamError；业务模块按 R-006 的检查顺序抛出对应异常（不存在→3，同名牌组、暂停/未暂停、非到期、不在队列等→4）。cli 统一捕获：向 stderr 打印恰好一行 `error: <说明>`，此时 stdout 为空（R-006）；argparse 用法错误映射为退出码 2。失败不改数据（R-010）：一律先在内存 dict 上计算，成功后才调用 `save` 写盘。

## 输出约定
业务函数统一返回 `list[str]`，cli 逐行打印到 stdout，不追加额外内容。列间两个空格、无表头无颜色、行尾无空格（R-005）。日期一律 `YYYY-MM-DD`（R-008）；卡片编号写作 `#n` 且无前导零（R-001）。百分比用精确十进制四舍五入到一位小数，格式 `<值>%`（R-005、R-011）。仅 `due` 汇总行用单复数：`1 card` / `<n> cards`（R-005）。排序：牌组按标识升序（S-002），卡片按编号升序（S-005），复习/到期队列按 due_date 升序再编号升序（R-004），history 按日志序号升序（S-010）。
