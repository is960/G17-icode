# 规约格式说明

本目录是需求分析模块的产物，供设计与实现模块读取。

## 文件布局

| 文件 | 内容 |
| --- | --- |
| `index.json` | 契约要求的索引：每条功能需求对应哪些规约条目与文件，以及功能切片 |
| `interface.json` | 契约要求的接口目录：命令、参数、选项、错误与退出码 |
| `rules.yml` | 全局规则（需求「规则」一节），对全部命令适用 |
| `fr/<切片>.yml` | 每个功能切片一个文件，装该切片全部功能需求的规约条目 |

## `rules.yml`

```yaml
requirement: flash-cards
rules:
- id: R-001
  text: 日期参数一律写作 YYYY-MM-DD，必须是真实存在的日期（示例）
  errors:
  - message: "error: invalid date <原值>"
    exit: 2
```

- `id`：需求里的规则编号，形如 `R-001`（需求用了别的编号体系时照抄，如 `NFR-001`）。
- `text`：该规则的复述。
- `errors`：该规则写出的错误；规则没写错误时为空数组。

## `fr/<切片>.yml`

```yaml
section: tasks
title: 记录
frs:
- fr: FR-001
  spec_id: S-001
  notes: 登记一条记录，类型默认为 simple；名称重复时报错
  commands: ["demo add <名称> [--type simple|full]"]
  checks:
  - message: "error: <名称> already exists"
    exit: 4
    when: 名称已存在
  output: ["Added <名称>"]
```

字段含义：

| 字段 | 说明 |
| --- | --- |
| `fr` | 功能需求编号 |
| `spec_id` | 规约条目编号，全局唯一 |
| `notes` | 这条需求到底要求什么：状态变化、排序、单复数、边界条件等说明性细节 |
| `commands` | 命令行模板，不含程序名。`<...>` 是位置参数或选项取值，`[...]` 表示可选；一条 FR 有几条命令就写几条，纯定义型 FR 为空数组 |
| `checks` | 该 FR 写出的错误，**顺序即检查顺序**（只报告第一个）。`message` 是 stderr 原文（含 `error: ` 前缀），`exit` 是非零退出码，`when` 说明触发条件 |
| `output` | 该 FR 写出的输出行，一条一行，原样照抄需求里的格式 |

## 读取方式

1. 读 `index.json` 的 `slices`，按 `depends_on` 拓扑排序，得到实现顺序。
2. 每个切片的 FR 用 `items` 里的 `fr` 查到 `spec_ids` 与 `files`，读对应文件里的条目。
3. 全局规则只在 `rules.yml` 读一次：它列出对全部命令生效的参数校验与错误（如非法日期、非法编号），条目内部不重复抄写。
4. 实现某条命令时，检查顺序是：先按 `rules.yml` 校验参数格式，再校验对象是否存在，最后按该条目 `checks` 的列出顺序校验业务规则。

## 约定

- 条目里的 `message` 与需求原文逐字一致，会随输入变化的部分写成 `<...>` 占位符。
- `exit` 一律是整数，且不为 0。
- 字段只增不改名；下游遇到不认识的字段应忽略。
