---
id: flash-cards
title: 间隔重复闪卡复习
version: 1
environment:
  python: '3.12'
  allowed_dependencies: ['标准库']
interface:
  type: cli
  command_name: memo
  data_dir: .memo
---

# 背景

自学者需要一个离线的命令行闪卡工具，用来管理牌组与卡片，并按间隔重复的方式安排复习。工具记录每张卡片的盒子、到期日、复习次数和遗忘次数，按牌组每日限额给出复习队列，按评分调整后续复习间隔，自动暂停反复遗忘的卡片，并提供历史记录、到期列表、统计与未来到期预测。

所有数据保存在当前工作目录下的 `.memo/` 目录中，目录或文件不存在时视为没有任何数据。日期一律通过命令参数传入，工具不读取运行环境的时钟。

# 规则

- **R-001** 牌组标识必须匹配 `^[a-z][a-z0-9-]{1,15}$`（长度 2 到 16），否则报错 `error: invalid deck <原值>`（退出码 2）。日期必须是公历中真实存在的 `YYYY-MM-DD`，否则报错 `error: invalid date <原值>`（退出码 2）。卡片编号按十进制解析为正整数（允许前导零，例如 `01` 等同于 `1`），否则报错 `error: invalid card <原值>`（退出码 2）；输出与错误信息中的卡片编号写作 `#<编号>` 且不带前导零。评分只能是 `again`、`good`、`easy` 之一，否则报错 `error: invalid grade <原值>`（退出码 2）。限额与天数参数必须是十进制非负整数且在 0 到 999 之间（允许前导零，如 `007` 等同于 `7`），否则限额报错 `error: invalid limit <原值>`、天数报错 `error: invalid days <原值>`（退出码均为 2）。牌组名称、卡片正面与背面去掉首尾空白后必须非空，否则报错 `error: empty text`（退出码 2）。所有输入与输出均使用 UTF-8 编码。
- **R-002** 每张卡片有一个学习盒子 `box`：`0` 表示新卡，`1` 到 `5` 表示学习卡。新卡没有到期日（列表显示 `-`），首次评分后成为学习卡。盒子 1 到 5 对应的间隔天数依次为 1、2、4、7、15。成功评分时：`again` 把盒子设为 1 并让 `lapses` 加 1；`good` 把盒子设为 `min(原盒子 + 1, 5)`；`easy` 把盒子设为 `min(原盒子 + 2, 5)`（原盒子为 0 的新卡按 0 计算）；三种评分都让 `reps` 加 1，并令 `due_date = 评分日期 + 间隔[新盒子]`（按公历自然日相加）。若某次评分后 `lapses` 达到 4，该卡片立即被暂停（原因 leech），此后不进入复习队列、不出现在 `due` 与 `forecast` 中，直到被 `card resume` 恢复。`card resume` 清除暂停标记、把盒子设为 1、把 `lapses` 设为 0、把 `due_date` 设为该命令传入的日期，`reps` 保持不变。`card suspend` 只设置暂停标记，不改变其他状态。
- **R-003** 每个牌组有每日限额 `new_limit`（新卡首次评分的次数）与 `review_limit`（学习卡评分的次数）。限额只统计同一牌组、同一评分日期内成功评分产生的评分日志：评分前 `box` 为 0 的日志计入新卡次数，评分前 `box` 大于等于 1 的日志计入复习次数。某日某牌组的剩余额度等于 `max(0, 当前限额 − 当日对应类型的日志条数)`；`deck set` 修改限额后立即按新限额计算，当日已有日志照常计数。每日计数只由当日日志推导，不跨日累加，也不保存其他计数。
- **R-004** 在指定日期下，牌组 `review` 队列的两组候选与排序为：复习候选是 `box >= 1`、未暂停且 `due_date <= 日期` 的卡片，按 `due_date` 升序、相同时按卡片编号升序，取前「剩余 review_limit」张；新卡候选是 `box == 0` 且未暂停的卡片，按卡片编号升序，取前「剩余 new_limit」张。`review` 先输出 `Review <n>` 行与该组选中的卡片行，再输出 `New <m>` 行与该组选中的卡片行，其中 `<n>`、`<m>` 是实际选中的张数，即使为 0 也输出该组标题行；两组合计为 0 时只输出一行 `No cards to review`。每张选中的卡片行是 `#<编号>  <正面>`。`grade` 只能给按同一规则算出的当前队列中的卡片评分。`due` 列出全部 `box >= 1`、未暂停且 `due_date <= 日期` 的卡片，不受每日限额影响，按 `due_date` 升序、编号升序。`forecast` 只统计 `box >= 1`、未暂停且 `due_date` 落在闭区间 `[日期, 日期 + 天数]` 内的卡片。
- **R-005** 每行内各列用两个空格分隔，行尾不留多余空格，不输出表头、颜色或进度条。百分比保留一位小数，采用四舍五入（小数点后第二位大于等于 5 时进位，使用精确十进制计算），格式为 `<数值>%`。仅 `due` 的汇总行使用单复数：数量为 1 时写作 `1 card`，否则写作 `<n> cards`。空数据提示逐条见各功能需求；除此之外不输出额外内容。
- **R-006** 错误输出到 stderr，恰好一行 `error: <说明>`，此时 stdout 必须为空。退出码：0 表示成功，2 表示参数格式、空文本、范围或命令行用法错误，3 表示牌组或卡片不存在，4 表示违反业务规则。检查顺序统一为：① 命令行用法（缺少必填参数或选项、未知选项或子命令、多余参数）以及参数单值格式与空文本，按命令模板中参数与选项出现的顺序；② 牌组、卡片是否存在；③ 其余业务规则，按对应功能需求中列出的顺序。一条命令只报告第一个错误。用法错误的说明文字不作规定，但必须输出到 stderr 且以 `error: ` 开头，退出码为 2。不存在错误统一为 `error: deck <牌组> not found` 与 `error: card #<编号> not found`（退出码 3）。其他错误的原文与退出码见各功能需求。
- **R-007** 卡片编号从 1 开始全局递增，只由成功的 `card add` 分配，失败的命令不占用编号。评分日志序号从 1 开始全局递增，只由成功的 `grade` 追加，失败的命令不占用序号。每条评分日志记录牌组、卡片编号、评分日期、评分结果、评分前 `box` 与评分后 `box`；`history` 与 `stats` 只依据日志计算。
- **R-008** 日期按 `YYYY-MM-DD` 解析为公历日期，日期加减按自然日计算，正确处理月末、年末与闰年。日期范围均为闭区间：`history` 与 `stats` 的 `--from`、`--to` 含两端，`history` 省略某一端表示该端不限；若两端同时给出且 `--from` 晚于 `--to`，在通过格式与存在性检查后报错 `error: invalid range`（退出码 2）。所有日期相关命令必须通过 `--date`、`--from`、`--to` 显式传入日期；命令不读取运行环境的时钟，也不要求传入日期按时间先后排列。
- **R-009** 每张卡片属于且只属于创建时指定的牌组；没有删除卡片或移动卡片的命令。`card list` 列出该牌组的全部卡片（含暂停的），状态标签优先判定为 `suspended`，否则 `box == 0` 为 `new`、`box >= 1` 为 `learning`。`deck list` 的卡片总数统计该牌组的全部卡片（含暂停的）。牌组名称、卡片正面与背面在存储与输出中都是去掉首尾空白后的文本，内部空白保持不变。
- **R-010** 任何失败的命令都不改变数据、不写评分日志；`review`、`due`、`forecast`、`history`、`stats`、`deck list`、`card list` 都不改变数据。
- **R-011** 只有成功的 `grade` 产生评分日志；对从未评过分的卡片，日志中的评分前 `box` 记为 0。`card suspend` 与 `card resume` 不产生日志，也不占每日额度。`stats` 中：`Reviews` 是区间内该牌组的日志总数；`New` 是其中评分前 `box` 为 0 的条数；`Retention` 是 `(good + easy) / Reviews × 100` 保留一位小数（四舍五入），`again` 不计入保留；`Lapses` 是评分为 `again` 的条数。区间内没有日志时 `stats` 只输出 `No reviews`。

# 功能需求

## 牌组与卡片

- **FR-001** `memo deck add <牌组> <名称> --new <新卡限额> --review <复习限额>` 新建牌组，两个限额选项必填。参数按 R-001 校验；校验通过后若牌组已存在，报错 `error: deck <牌组> already exists`（退出码 4）。成功时输出 `Deck <牌组> added`，退出码 0。
- **FR-002** `memo deck list` 按牌组标识升序列出全部牌组，每行 `<牌组>  <名称>  <新卡限额>  <复习限额>  <卡片总数>`；没有牌组时只输出 `No decks`。
- **FR-003** `memo deck set <牌组> --new <新卡限额> --review <复习限额>` 同时修改两个限额，两个限额选项必填。参数按 R-001 校验；牌组不存在时报 `error: deck <牌组> not found`（退出码 3）。成功时输出 `Deck <牌组> updated`；新限额立即影响当日剩余额度（R-003）。
- **FR-004** `memo card add <牌组> <正面> <背面>` 向牌组新增卡片。参数按 R-001 校验（牌组格式、正面与背面非空）；牌组不存在时报 `error: deck <牌组> not found`（退出码 3）。成功时分配下一个卡片编号并输出 `Added card #<编号>`；新卡片的盒子为 0（状态 `new`），`reps` 与 `lapses` 为 0，没有到期日。
- **FR-005** `memo card list <牌组>` 按卡片编号升序列出该牌组全部卡片，每行 `#<编号>  <状态>  box <盒子>  due <到期日或->  reps <reps>  lapses <lapses>`，状态与 `-` 的规则见 R-009；没有卡片时只输出 `No cards`。牌组不存在时报 `error: deck <牌组> not found`（退出码 3）。

## 复习调度

- **FR-006** `memo review <牌组> --date <日期>` 输出该牌组在指定日期的复习队列，队列规则与输出格式见 R-003、R-004；不改变任何数据。牌组不存在时报 `error: deck <牌组> not found`（退出码 3）；队列为空时只输出 `No cards to review`。
- **FR-007** `memo grade <编号> <评分> --date <日期>` 对当前队列中的卡片评分并追加评分日志。参数按 R-001 校验（顺序为卡片编号、评分、日期）；之后依次检查：卡片不存在时报 `error: card #<编号> not found`（退出码 3）；卡片已暂停时报 `error: card #<编号> is suspended`（退出码 4）；卡片是学习卡（`box >= 1`）且 `due_date` 晚于 `<日期>` 时报 `error: card #<编号> is not due`（退出码 4）；卡片不在按 R-003、R-004 算出的当前队列中（包括新卡或学习卡因当日限额已满而未被选中）时报 `error: card #<编号> is not in today's queue`（退出码 4）。检查通过后按 R-002 更新状态并追加日志，输出 `Graded #<编号>  <评分>  box <新盒子>  due <新到期日>`；若本次评分使 `lapses` 达到 4，再追加一行 `Suspended #<编号> (leech)`。
- **FR-008** `memo card suspend <编号>` 将卡片标记为暂停，任何状态的卡片都可以暂停。卡片不存在时报 `error: card #<编号> not found`（退出码 3）；卡片已暂停时报 `error: card #<编号> already suspended`（退出码 4）。成功时输出 `Suspended #<编号>`，不改变盒子、到期日、`reps`、`lapses`，不写日志。
- **FR-009** `memo card resume <编号> --date <日期>` 恢复已暂停的卡片，状态变化见 R-002。参数按 R-001 校验（顺序为卡片编号、日期）；卡片不存在时报 `error: card #<编号> not found`（退出码 3）；卡片未暂停时报 `error: card #<编号> is not suspended`（退出码 4）。成功时输出 `Resumed #<编号>`，不写评分日志。

## 历史与统计

- **FR-010** `memo history <牌组> [--from <日期>] [--to <日期>]` 按日志序号升序列出该牌组的评分日志，日期范围按 R-008。每行 `#<日志序号>  card #<卡片编号>  <评分日期>  <评分>  box <评分前盒子> -> <评分后盒子>`；没有符合条件的日志时只输出 `No reviews`。牌组不存在时报 `error: deck <牌组> not found`（退出码 3）；范围颠倒时报 `error: invalid range`（退出码 2）。
- **FR-011** `memo due <牌组> --date <日期>` 按 R-004 列出指定日期已到期的学习卡，每行 `#<编号>  <到期日>  box <盒子>`，最后输出一行 `Due <n> card`（`n` 为 1）或 `Due <n> cards`（`n` 不为 1）；没有到期卡片时只输出 `No due cards`。牌组不存在时报 `error: deck <牌组> not found`（退出码 3）。
- **FR-012** `memo stats <牌组> --from <日期> --to <日期>` 统计该牌组在闭区间内的评分日志，两个选项必填，计算规则见 R-011。区间内没有日志时只输出 `No reviews`；否则依次输出四行 `Reviews  <n>`、`New  <n>`、`Retention  <百分比>`、`Lapses  <n>`。牌组不存在时报 `error: deck <牌组> not found`（退出码 3）；范围颠倒时报 `error: invalid range`（退出码 2）。
- **FR-013** `memo forecast <牌组> --date <日期> --days <天数>` 按 R-004 统计从 `<日期>` 当天到 `<日期> + <天数>`（含两端）每个日期的到期学习卡张数，只输出张数大于 0 的日期行，按日期升序，每行 `<日期>  <张数>`；没有任何到期卡片时只输出 `No upcoming reviews`。牌组不存在时报 `error: deck <牌组> not found`（退出码 3）。

# 非功能需求

- **NFR-001** `memo --help` 向 stdout 输出用法说明（至少包含字符串 `memo`），退出码 0。
- **NFR-002** 命令成功时退出码为 0；stdout 与 stderr 均使用 UTF-8 编码；不读取标准输入，不输出颜色或进度条；数据文件只保存在当前工作目录的 `.memo` 目录下（目录或文件不存在时视为没有任何数据）。

# 验收场景

```yaml
- id: AS-001
  covers: [FR-001, FR-002, R-001, R-006]
  steps:
    - run: [deck, list]
      expect: {exit: 0, stdout_contains: ["No decks"]}
    - run: [deck, add, E, 英语, --new, "2", --review, "2"]
      expect: {exit: 2, stderr_contains: ["error: invalid deck E"]}
    - run: [deck, add, eng, "  ", --new, "2", --review, "2"]
      expect: {exit: 2, stderr_contains: ["error: empty text"]}
    - run: [deck, add, eng, 英语, --new, "1.5", --review, "2"]
      expect: {exit: 2, stderr_contains: ["error: invalid limit 1.5"]}
    - run: [deck, add, eng, 英语, --new, "2", --review, "1000"]
      expect: {exit: 2, stderr_contains: ["error: invalid limit 1000"]}
    - run: [deck, add, eng, " 英语 ", --new, "2", --review, "2"]
      expect: {exit: 0, stdout_contains: ["Deck eng added"]}
    - run: [deck, add, eng, 重复, --new, "1", --review, "1"]
      expect: {exit: 4, stderr_contains: ["error: deck eng already exists"]}
    - run: [deck, list]
      expect: {exit: 0, stdout_regex: "^eng  英语  2  2  0$"}

- id: AS-002
  covers: [FR-002, FR-003, R-006]
  steps:
    - run: [deck, add, zeta, "Z 组合", --new, "1", --review, "2"]
      expect: {exit: 0}
    - run: [deck, add, alpha, 甲, --new, "2", --review, "3"]
      expect: {exit: 0}
    - run: [deck, list]
      expect: {exit: 0, stdout_regex: "^alpha  甲  2  3  0\\nzeta  Z 组合  1  2  0$"}
    - run: [deck, set, zeta, --new, "5", --review, "0"]
      expect: {exit: 0, stdout_contains: ["Deck zeta updated"]}
    - run: [deck, list]
      expect: {exit: 0, stdout_regex: "^alpha  甲  2  3  0\\nzeta  Z 组合  5  0  0$"}
    - run: [deck, set, zeta, --new, "1", --review, "1", --extra, "1"]
      expect: {exit: 2, stderr_nonempty: true}
    - run: [deck, set, zeta, --new, "1"]
      expect: {exit: 2, stderr_nonempty: true}
    - run: [deck, set, nope, --new, "1", --review, "1"]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}

- id: AS-003
  covers: [FR-004, FR-005, R-001, R-009]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, " apple ", " 苹果 "]
      expect: {exit: 0, stdout_contains: ["Added card #1"]}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0, stdout_contains: ["Added card #2"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  new  box 0  due -  reps 0  lapses 0\\n#2  new  box 0  due -  reps 0  lapses 0$"}
    - run: [card, add, eng, "  ", 背面]
      expect: {exit: 2, stderr_contains: ["error: empty text"]}
    - run: [card, add, eng, 正面, "  "]
      expect: {exit: 2, stderr_contains: ["error: empty text"]}
    - run: [card, add, nope, 正面, 背面]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}
    - run: [card, list, nope]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}

- id: AS-004
  covers: [FR-006, FR-007, FR-005, R-002, R-003, R-004, R-009]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, " apple ", 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [card, add, eng, cherry, 樱桃]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 2\\n#1  apple\\n#2  banana$"}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 1  due 2026-12-02"]}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 1\\n#2  banana$"}
    - run: [grade, "2", easy, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["Graded #2  easy  box 2  due 2026-12-03"]}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2026-12-02  reps 1  lapses 0\\n#2  learning  box 2  due 2026-12-03  reps 1  lapses 0\\n#3  new  box 0  due -  reps 0  lapses 0$"}

- id: AS-005
  covers: [FR-007, R-002]
  steps:
    - run: [deck, add, eng, 英语, --new, "10", --review, "10"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-01-01"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 1  due 2026-01-02"]}
    - run: [grade, "1", good, --date, "2026-01-02"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 2  due 2026-01-04"]}
    - run: [grade, "1", good, --date, "2026-01-04"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 3  due 2026-01-08"]}
    - run: [grade, "1", good, --date, "2026-01-08"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 4  due 2026-01-15"]}
    - run: [grade, "1", good, --date, "2026-01-15"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 5  due 2026-01-30"]}
    - run: [grade, "1", good, --date, "2026-01-30"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 5  due 2026-02-14"]}
    - run: [grade, "1", easy, --date, "2026-02-14"]
      expect: {exit: 0, stdout_contains: ["Graded #1  easy  box 5  due 2026-03-01"]}
    - run: [grade, "1", again, --date, "2026-03-01"]
      expect: {exit: 0, stdout_contains: ["Graded #1  again  box 1  due 2026-03-02"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2026-03-02  reps 8  lapses 1$"}

- id: AS-006
  covers: [FR-006, FR-007, FR-008, FR-011, FR-013, R-002, R-010]
  steps:
    - run: [deck, add, eng, 英语, --new, "5", --review, "5"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [grade, "1", again, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["Graded #1  again  box 1  due 2026-12-02"]}
    - run: [grade, "1", again, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["Graded #1  again  box 1  due 2026-12-03"]}
    - run: [grade, "1", again, --date, "2026-12-03"]
      expect: {exit: 0, stdout_contains: ["Graded #1  again  box 1  due 2026-12-04"]}
    - run: [grade, "1", again, --date, "2026-12-04"]
      expect: {exit: 0, stdout_regex: "^Graded #1  again  box 1  due 2026-12-05\\nSuspended #1 \\(leech\\)$"}
    - run: [review, eng, --date, "2026-12-05"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [due, eng, --date, "2026-12-05"]
      expect: {exit: 0, stdout_contains: ["No due cards"]}
    - run: [forecast, eng, --date, "2026-12-05", --days, "30"]
      expect: {exit: 0, stdout_contains: ["No upcoming reviews"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  suspended  box 1  due 2026-12-05  reps 4  lapses 4$"}
    - run: [grade, "1", good, --date, "2026-12-05"]
      expect: {exit: 4, stderr_contains: ["error: card #1 is suspended"]}

- id: AS-007
  covers: [FR-005, FR-008, FR-009, R-002, R-010]
  steps:
    - run: [deck, add, eng, 英语, --new, "5", --review, "5"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [card, suspend, "1"]
      expect: {exit: 0, stdout_contains: ["Suspended #1"]}
    - run: [card, suspend, "1"]
      expect: {exit: 4, stderr_contains: ["error: card #1 already suspended"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  suspended  box 1  due 2026-12-02  reps 1  lapses 0$"}
    - run: [review, eng, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [card, resume, "1", --date, "2026-12-03"]
      expect: {exit: 0, stdout_contains: ["Resumed #1"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2026-12-03  reps 1  lapses 0$"}
    - run: [card, resume, "1", --date, "2026-12-03"]
      expect: {exit: 4, stderr_contains: ["error: card #1 is not suspended"]}
    - run: [card, suspend, "99"]
      expect: {exit: 3, stderr_contains: ["error: card #99 not found"]}
    - run: [card, suspend, abc]
      expect: {exit: 2, stderr_contains: ["error: invalid card abc"]}

- id: AS-008
  covers: [FR-006, FR-007, R-003, R-004]
  steps:
    - run: [deck, add, eng, 英语, --new, "3", --review, "1"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [card, add, eng, cherry, 樱桃]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "2", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "3", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Review 1\\n#1  apple\\nNew 0$"}
    - run: [grade, "2", good, --date, "2026-12-02"]
      expect: {exit: 4, stderr_contains: ["error: card #2 is not in today's queue"]}
    - run: [grade, "3", good, --date, "2026-12-02"]
      expect: {exit: 4, stderr_contains: ["error: card #3 is not in today's queue"]}
    - run: [grade, "1", good, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 2  due 2026-12-04"]}
    - run: [review, eng, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [review, eng, --date, "2026-12-03"]
      expect: {exit: 0, stdout_regex: "^Review 1\\n#2  banana\\nNew 0$"}

- id: AS-009
  covers: [FR-006, FR-007, R-003, R-004]
  steps:
    - run: [deck, add, eng, 英语, --new, "1", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 1\\n#1  apple$"}
    - run: [grade, "2", good, --date, "2026-12-01"]
      expect: {exit: 4, stderr_contains: ["error: card #2 is not in today's queue"]}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 1  due 2026-12-02"]}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [review, eng, --date, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Review 1\\n#1  apple\\nNew 1\\n#2  banana$"}
    - run: [grade, "2", easy, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["Graded #2  easy  box 2  due 2026-12-04"]}
    - run: [review, eng, --date, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Review 1\\n#1  apple\\nNew 0$"}
    - run: [grade, "1", good, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 2  due 2026-12-04"]}
    - run: [review, eng, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}

- id: AS-010
  covers: [FR-007, R-001, R-006]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 1  due 2026-12-02"]}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 4, stderr_contains: ["error: card #1 is not due"]}
    - run: [grade, "1", meh, --date, bad]
      expect: {exit: 2, stderr_contains: ["error: invalid grade meh"]}
    - run: [grade, abc, good, --date, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid card abc"]}
    - run: [grade, "0", good, --date, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid card 0"]}
    - run: [grade, "1", good]
      expect: {exit: 2, stderr_nonempty: true}
    - run: [grade, "2", good, --date, "2026-12-01"]
      expect: {exit: 3, stderr_contains: ["error: card #2 not found"]}

- id: AS-011
  covers: [FR-007, FR-008, FR-009, R-001, R-006]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, suspend, "1"]
      expect: {exit: 0}
    - run: [grade, "1", meh, --date, bad]
      expect: {exit: 2, stderr_contains: ["error: invalid grade meh"]}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 4, stderr_contains: ["error: card #1 is suspended"]}
    - run: [card, resume, "1", --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 2  due 2026-12-03"]}
    - run: [card, suspend, "1"]
      expect: {exit: 0}
    - run: [card, suspend, "1"]
      expect: {exit: 4, stderr_contains: ["error: card #1 already suspended"]}

- id: AS-012
  covers: [FR-011, FR-005, R-004, R-009]
  steps:
    - run: [deck, add, eng, 英语, --new, "5", --review, "5"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [card, add, eng, cherry, 樱桃]
      expect: {exit: 0}
    - run: [card, add, eng, date, 枣]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-05"]
      expect: {exit: 0}
    - run: [grade, "2", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "3", good, --date, "2026-12-04"]
      expect: {exit: 0}
    - run: [card, suspend, "4"]
      expect: {exit: 0}
    - run: [due, eng, --date, "2026-12-04"]
      expect: {exit: 0, stdout_regex: "^#2  2026-12-02  box 1\\nDue 1 card$"}
    - run: [due, eng, --date, "2026-12-06"]
      expect: {exit: 0, stdout_regex: "^#2  2026-12-02  box 1\\n#3  2026-12-05  box 1\\n#1  2026-12-06  box 1\\nDue 3 cards$"}
    - run: [due, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No due cards"]}
    - run: [due, nope, --date, "2026-12-01"]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}
    - run: [due, eng, --date, "2026-13-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid date 2026-13-01"]}

- id: AS-013
  covers: [FR-010, R-007, R-008, R-006]
  steps:
    - run: [deck, add, eng, 英语, --new, "5", --review, "5"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "1", again, --date, "2026-12-02"]
      expect: {exit: 0}
    - run: [grade, "2", easy, --date, "2026-12-03"]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-03"]
      expect: {exit: 0}
    - run: [history, eng]
      expect: {exit: 0, stdout_regex: "^#1  card #1  2026-12-01  good  box 0 -> 1\\n#2  card #1  2026-12-02  again  box 1 -> 1\\n#3  card #2  2026-12-03  easy  box 0 -> 2\\n#4  card #1  2026-12-03  good  box 1 -> 2$"}
    - run: [history, eng, --from, "2026-12-02", --to, "2026-12-03"]
      expect: {exit: 0, stdout_regex: "^#2  card #1  2026-12-02  again  box 1 -> 1\\n#3  card #2  2026-12-03  easy  box 0 -> 2\\n#4  card #1  2026-12-03  good  box 1 -> 2$"}
    - run: [history, eng, --from, "2026-12-04"]
      expect: {exit: 0, stdout_contains: ["No reviews"]}
    - run: [history, eng, --from, "2026-12-05", --to, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid range"]}
    - run: [history, nope]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}
    - run: [history, eng, --from, "2026-13-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid date 2026-13-01"]}

- id: AS-014
  covers: [FR-012, R-011, R-005, R-008]
  steps:
    - run: [deck, add, eng, 英语, --new, "10", --review, "10"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [card, add, eng, cherry, 樱桃]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "2", again, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "3", easy, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [stats, eng, --from, "2026-12-01", --to, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Reviews  3\\nNew  3\\nRetention  66.7%\\nLapses  1$"}
    - run: [grade, "1", again, --date, "2026-12-02"]
      expect: {exit: 0}
    - run: [grade, "2", good, --date, "2026-12-02"]
      expect: {exit: 0}
    - run: [stats, eng, --from, "2026-12-02", --to, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Reviews  2\\nNew  0\\nRetention  50.0%\\nLapses  1$"}
    - run: [stats, eng, --from, "2026-12-01", --to, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Reviews  5\\nNew  3\\nRetention  60.0%\\nLapses  2$"}
    - run: [stats, eng, --from, "2026-12-10", --to, "2026-12-11"]
      expect: {exit: 0, stdout_contains: ["No reviews"]}
    - run: [stats, eng, --from, "2026-12-05", --to, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid range"]}
    - run: [stats, nope, --from, "2026-12-01", --to, "2026-12-02"]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}

- id: AS-015
  covers: [FR-013, R-004, R-008, R-001]
  steps:
    - run: [deck, add, eng, 英语, --new, "5", --review, "5"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [card, add, eng, cherry, 樱桃]
      expect: {exit: 0}
    - run: [card, add, eng, date, 枣]
      expect: {exit: 0}
    - run: [card, add, eng, elder, 接骨木]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "2", easy, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "3", good, --date, "2026-11-30"]
      expect: {exit: 0}
    - run: [grade, "4", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [card, suspend, "4"]
      expect: {exit: 0}
    - run: [forecast, eng, --date, "2026-12-02", --days, "1"]
      expect: {exit: 0, stdout_regex: "^2026-12-02  1\\n2026-12-03  1$"}
    - run: [forecast, eng, --date, "2026-12-02", --days, "0"]
      expect: {exit: 0, stdout_regex: "^2026-12-02  1$"}
    - run: [forecast, eng, --date, "2025-12-01", --days, "3"]
      expect: {exit: 0, stdout_contains: ["No upcoming reviews"]}
    - run: [forecast, eng, --date, "2026-12-02", --days, "1.5"]
      expect: {exit: 2, stderr_contains: ["error: invalid days 1.5"]}
    - run: [forecast, eng, --date, bad, --days, "1"]
      expect: {exit: 2, stderr_contains: ["error: invalid date bad"]}
    - run: [forecast, nope, --date, "2026-12-02", --days, "1"]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}

- id: AS-016
  covers: [FR-009, FR-008, FR-012, R-002, R-011]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [grade, "1", again, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "1", again, --date, "2026-12-02"]
      expect: {exit: 0}
    - run: [grade, "1", again, --date, "2026-12-03"]
      expect: {exit: 0}
    - run: [grade, "1", again, --date, "2026-12-04"]
      expect: {exit: 0}
    - run: [card, resume, "1", --date, "2026-12-05"]
      expect: {exit: 0, stdout_contains: ["Resumed #1"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2026-12-05  reps 4  lapses 0$"}
    - run: [grade, "1", again, --date, "2026-12-05"]
      expect: {exit: 0, stdout_regex: "^Graded #1  again  box 1  due 2026-12-06$"}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2026-12-06  reps 5  lapses 1$"}
    - run: [stats, eng, --from, "2026-12-01", --to, "2026-12-05"]
      expect: {exit: 0, stdout_regex: "^Reviews  5\\nNew  1\\nRetention  0.0%\\nLapses  5$"}

- id: AS-017
  covers: [FR-009, FR-008, R-001, R-002, R-008]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, suspend, "1"]
      expect: {exit: 0}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  suspended  box 0  due -  reps 0  lapses 0$"}
    - run: [card, resume, "1", --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2026-12-01  reps 0  lapses 0$"}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 1\\n#1  apple\\nNew 0$"}
    - run: [card, resume, "1", --date, "2026-12-02"]
      expect: {exit: 4, stderr_contains: ["error: card #1 is not suspended"]}
    - run: [card, suspend, "1"]
      expect: {exit: 0}
    - run: [card, resume, "1", --date, "2026-02-29"]
      expect: {exit: 2, stderr_contains: ["error: invalid date 2026-02-29"]}
    - run: [card, resume, "1", --date, "2028-02-29"]
      expect: {exit: 0, stdout_contains: ["Resumed #1"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2028-02-29  reps 0  lapses 0$"}

- id: AS-018
  covers: [NFR-001, FR-002, FR-005, FR-006, FR-010, FR-011, FR-012, FR-013]
  steps:
    - run: [--help]
      expect: {exit: 0, stdout_contains: ["memo"]}
    - run: [deck, list]
      expect: {exit: 0, stdout_contains: ["No decks"]}
    - run: [deck, add, empty, 空牌组, --new, "1", --review, "1"]
      expect: {exit: 0}
    - run: [card, list, empty]
      expect: {exit: 0, stdout_contains: ["No cards"]}
    - run: [review, empty, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [history, empty]
      expect: {exit: 0, stdout_contains: ["No reviews"]}
    - run: [stats, empty, --from, "2026-12-01", --to, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No reviews"]}
    - run: [due, empty, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No due cards"]}
    - run: [forecast, empty, --date, "2026-12-01", --days, "3"]
      expect: {exit: 0, stdout_contains: ["No upcoming reviews"]}

- id: AS-019
  covers: [FR-001, FR-004, R-001, R-006]
  steps:
    - run: [deck, add, "bad!", 名称, --new, bad, --review, worse]
      expect: {exit: 2, stderr_contains: ["error: invalid deck bad!"]}
    - run: [deck, add, eng, "   ", --new, bad, --review, "2"]
      expect: {exit: 2, stderr_contains: ["error: empty text"]}
    - run: [deck, add, eng, 名称, --new, bad, --review, "2"]
      expect: {exit: 2, stderr_contains: ["error: invalid limit bad"]}
    - run: [deck, add, eng, 名称, --new, "2", --review, worse]
      expect: {exit: 2, stderr_contains: ["error: invalid limit worse"]}
    - run: [deck, add, eng, 名称, --new, "2", --review, "2"]
      expect: {exit: 0, stdout_contains: ["Deck eng added"]}
    - run: [deck, add, eng, "  ", --new, bad, --review, worse]
      expect: {exit: 2, stderr_contains: ["error: empty text"]}
    - run: [deck, add, eng, 名称, --new, "2", --review, "2"]
      expect: {exit: 4, stderr_contains: ["error: deck eng already exists"]}
    - run: [deck, add, eng2, 名称, --new, "2"]
      expect: {exit: 2, stderr_nonempty: true}
    - run: [deck, add, eng3, 名称, --new, "2", --review, "2", extra]
      expect: {exit: 2, stderr_nonempty: true}
    - run: [card, add, nope, "  ", 背面]
      expect: {exit: 2, stderr_contains: ["error: empty text"]}
    - run: [card, add, eng, "  ", 背面]
      expect: {exit: 2, stderr_contains: ["error: empty text"]}

- id: AS-020
  covers: [FR-003, FR-006, FR-007, R-003]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [card, add, eng, cherry, 樱桃]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 2\\n#1  apple\\n#2  banana$"}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [deck, set, eng, --new, "0", --review, "2"]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [deck, set, eng, --new, "1", --review, "2"]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [deck, set, eng, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 1\\n#2  banana$"}
    - run: [grade, "2", good, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["Graded #2  good  box 1  due 2026-12-02"]}

- id: AS-021
  covers: [FR-006, FR-007, FR-010, FR-011, FR-012, FR-013, R-003, R-011]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [card, add, eng, cherry, 樱桃]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 2\\n#1  apple\\n#2  banana$"}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "2", again, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [review, eng, --date, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Review 2\\n#1  apple\\n#2  banana\\nNew 1\\n#3  cherry$"}
    - run: [grade, "3", easy, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["Graded #3  easy  box 2  due 2026-12-04"]}
    - run: [grade, "1", good, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 2  due 2026-12-04"]}
    - run: [grade, "2", good, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["Graded #2  good  box 2  due 2026-12-04"]}
    - run: [review, eng, --date, "2026-12-03"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [history, eng, --from, "2026-12-01", --to, "2026-12-03"]
      expect: {exit: 0, stdout_regex: "^#1  card #1  2026-12-01  good  box 0 -> 1\\n#2  card #2  2026-12-01  again  box 0 -> 1\\n#3  card #3  2026-12-02  easy  box 0 -> 2\\n#4  card #1  2026-12-02  good  box 1 -> 2\\n#5  card #2  2026-12-02  good  box 1 -> 2$"}
    - run: [stats, eng, --from, "2026-12-01", --to, "2026-12-03"]
      expect: {exit: 0, stdout_regex: "^Reviews  5\\nNew  3\\nRetention  80.0%\\nLapses  1$"}
    - run: [due, eng, --date, "2026-12-04"]
      expect: {exit: 0, stdout_regex: "^#1  2026-12-04  box 2\\n#2  2026-12-04  box 2\\n#3  2026-12-04  box 2\\nDue 3 cards$"}
    - run: [forecast, eng, --date, "2026-12-04", --days, "0"]
      expect: {exit: 0, stdout_regex: "^2026-12-04  3$"}

- id: AS-022
  covers: [FR-012, R-005, R-011]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [grade, "1", again, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [stats, eng, --from, "2026-12-01", --to, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Reviews  1\\nNew  1\\nRetention  0.0%\\nLapses  1$"}
    - run: [grade, "1", good, --date, "2026-12-02"]
      expect: {exit: 0}
    - run: [stats, eng, --from, "2026-12-02", --to, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Reviews  1\\nNew  0\\nRetention  100.0%\\nLapses  0$"}

- id: AS-023
  covers: [FR-010, FR-012, R-007, R-008]
  steps:
    - run: [deck, add, eng, 英语, --new, "5", --review, "5"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-05"]
      expect: {exit: 0}
    - run: [grade, "2", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [history, eng]
      expect: {exit: 0, stdout_regex: "^#1  card #1  2026-12-05  good  box 0 -> 1\\n#2  card #2  2026-12-01  good  box 0 -> 1$"}
    - run: [history, eng, --from, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^#1  card #1  2026-12-05  good  box 0 -> 1$"}
    - run: [stats, eng, --from, "2026-12-01", --to, "2026-12-05"]
      expect: {exit: 0, stdout_regex: "^Reviews  2\\nNew  2\\nRetention  100.0%\\nLapses  0$"}
    - run: [history, eng, --from, "2026-12-06", --to, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid range"]}

- id: AS-024
  covers: [FR-002, FR-005, FR-006, FR-008, R-007, R-009]
  steps:
    - run: [deck, add, alpha, 甲, --new, "1", --review, "1"]
      expect: {exit: 0}
    - run: [deck, add, zeta, 乙, --new, "1", --review, "1"]
      expect: {exit: 0}
    - run: [card, add, alpha, a1, 一]
      expect: {exit: 0}
    - run: [card, add, zeta, b1, 二]
      expect: {exit: 0}
    - run: [card, suspend, "1"]
      expect: {exit: 0}
    - run: [card, add, alpha, a2, 三]
      expect: {exit: 0}
    - run: [grade, "3", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [card, suspend, "3"]
      expect: {exit: 0}
    - run: [card, list, alpha]
      expect: {exit: 0, stdout_regex: "^#1  suspended  box 0  due -  reps 0  lapses 0\\n#3  suspended  box 1  due 2026-12-02  reps 1  lapses 0$"}
    - run: [card, list, zeta]
      expect: {exit: 0, stdout_regex: "^#2  new  box 0  due -  reps 0  lapses 0$"}
    - run: [deck, list]
      expect: {exit: 0, stdout_regex: "^alpha  甲  1  1  2\\nzeta  乙  1  1  1$"}
    - run: [review, alpha, --date, "2026-12-02"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [review, zeta, --date, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 1\\n#2  b1$"}

- id: AS-025
  covers: [FR-013, FR-012, FR-007, R-004, R-011]
  steps:
    - run: [deck, add, eng, 英语, --new, "5", --review, "5"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [grade, "2", again, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [forecast, eng, --date, "2026-12-02", --days, "5"]
      expect: {exit: 0, stdout_regex: "^2026-12-02  2$"}
    - run: [grade, "1", good, --date, "2026-12-02"]
      expect: {exit: 0}
    - run: [grade, "2", good, --date, "2026-12-02"]
      expect: {exit: 0}
    - run: [forecast, eng, --date, "2026-12-02", --days, "5"]
      expect: {exit: 0, stdout_regex: "^2026-12-04  2$"}
    - run: [forecast, eng, --date, "2026-12-04", --days, "1"]
      expect: {exit: 0, stdout_regex: "^2026-12-04  2$"}
    - run: [stats, eng, --from, "2026-12-01", --to, "2026-12-02"]
      expect: {exit: 0, stdout_regex: "^Reviews  4\\nNew  2\\nRetention  75.0%\\nLapses  1$"}

- id: AS-026
  covers: [FR-005, FR-006, FR-007, R-010]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 1\\n#1  apple$"}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_regex: "^Review 0\\nNew 1\\n#1  apple$"}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [review, eng, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["No cards to review"]}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 4, stderr_contains: ["error: card #1 is not due"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2026-12-02  reps 1  lapses 0$"}

- id: AS-027
  covers: [FR-004, FR-007, FR-010, R-007, R-010]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [card, add, eng, "  ", 背面]
      expect: {exit: 2}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0, stdout_contains: ["Added card #1"]}
    - run: [card, add, nope, a, b]
      expect: {exit: 3}
    - run: [card, add, eng, banana, 香蕉]
      expect: {exit: 0, stdout_contains: ["Added card #2"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  new  box 0  due -  reps 0  lapses 0\\n#2  new  box 0  due -  reps 0  lapses 0$"}
    - run: [grade, "99", good, --date, "2026-12-01"]
      expect: {exit: 3}
    - run: [grade, "1", meh, --date, "2026-12-01"]
      expect: {exit: 2}
    - run: [grade, "1", good, --date, "2026-12-01"]
      expect: {exit: 0}
    - run: [history, eng]
      expect: {exit: 0, stdout_regex: "^#1  card #1  2026-12-01  good  box 0 -> 1$"}

- id: AS-028
  covers: [FR-010, FR-012, R-001, R-006, R-008]
  steps:
    - run: [deck, add, eng, 英语, --new, "2", --review, "2"]
      expect: {exit: 0}
    - run: [history, nope, --from, "2026-12-05", --to, "2026-12-01"]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}
    - run: [history, eng, --from, "2026-12-05", --to, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid range"]}
    - run: [stats, nope, --from, "2026-12-05", --to, "2026-12-01"]
      expect: {exit: 3, stderr_contains: ["error: deck nope not found"]}
    - run: [stats, eng, --from, "2026-12-05", --to, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid range"]}
    - run: [stats, nope, --from, "2026-02-30", --to, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid date 2026-02-30"]}
    - run: [stats, eng, --from, "2026-02-30", --to, "2026-12-01"]
      expect: {exit: 2, stderr_contains: ["error: invalid date 2026-02-30"]}
    - run: [history, eng, --from, "2026-12-01", --to, bad]
      expect: {exit: 2, stderr_contains: ["error: invalid date bad"]}

- id: AS-029
  covers: [FR-007, FR-008, FR-010, R-001, R-006]
  steps:
    - run: [deck, add, eng, 英语, --new, "5", --review, "5"]
      expect: {exit: 0}
    - run: [card, add, eng, apple, 苹果]
      expect: {exit: 0}
    - run: [grade, "01", good, --date, "2026-12-01"]
      expect: {exit: 0, stdout_contains: ["Graded #1  good  box 1  due 2026-12-02"]}
    - run: [card, list, eng]
      expect: {exit: 0, stdout_regex: "^#1  learning  box 1  due 2026-12-02  reps 1  lapses 0$"}
    - run: [card, suspend, "01"]
      expect: {exit: 0, stdout_contains: ["Suspended #1"]}
    - run: [card, suspend, "01"]
      expect: {exit: 4, stderr_contains: ["error: card #1 already suspended"]}
    - run: [card, suspend, "007"]
      expect: {exit: 3, stderr_contains: ["error: card #7 not found"]}
    - run: [grade, "001", good, --date, "2026-12-02"]
      expect: {exit: 4, stderr_contains: ["error: card #1 is suspended"]}
    - run: [history, eng]
      expect: {exit: 0, stdout_regex: "^#1  card #1  2026-12-01  good  box 0 -> 1$"}
```

