# RelayTrace Studio · 回放投影协议

`metrics.snapshot(events, at=None)` 在**单个项目**的事件上重建状态。按 UTC 时间升序、同毫秒按首次入库顺序。只取 ts ≤ at。传 None 时观察点是末条事件，并非当前墙钟。仅从已出现的事件取数据，包括名称、测试、文件和任务；不读取磁盘产物或任何平台内部状态。时间均为 UTC ISO 8601 毫秒 Z 字符串，无时间、无引用一律为 null。

## 快照结构

- `project`：项目 id，空记录时 null。`at`：实际观察点。`start/end`：已纳入的首末事件时间。`event_count`：已纳入事件数。
- `agents[]`：{id,name,role,parent,model,status,current_task,completed,last_active,elapsed_ms,tokens,artifacts,reviewed}。current_task 为任务标题，completed 为完成的任务标题数组；artifacts 是当前产物 id 数组；reviewed 是其中有效独立通过数；tokens 为下文统计小计。仅注册无活动时 status=idle，last_active=null，不冒充正在运行。
- `tasks[]`：{id,title,agent,status,depends,start,end,elapsed_ms,verified,artifacts}。depends 为任务 id 数组；artifacts 为产物 id 数组。
- `gantt[]`：{agent,task,status,start,end}，每段区间以事件为界；未结束的区间截至 at。
- `artifacts[]`：{id,agent,task,path,version,ts,approved,reviewer,verdict,history,tests,fixes}。agent=当前作者，approved 只用于当前版本有效的独立通过；history/tests/fixes 均为原事件数组。
- `reviews[]`：{id,agent,author,task,artifact,version,ts,result,text,independent,current,valid,reason}。agent=审查人，author=开发者；independent 独立审查、current 对应当前版本、valid 计入当前通过判定。reason 为中文说明。
- `progress`：{total,completed,verified,percent,verified_percent}，按任务数，百分制 0–100，空项目为 0/0，不把无记录称作已完成。completed 只计状态已完成的任务，verified 还要求有产物且每项产物均通过当前独立复核。
- `tokens`：下述协议，已在观察点截断。

## Token 统计

`metrics.usage(events)` 可传多个项目；与快照中的 tokens 结构相同。统计小计字段为：
- `known`：已知总 Token 数（含缓存），`unknown`：仍缺总量的请求数（不直接计作 0 Token）。`input/output/cached`：记录明确的分类小计，全未知为 null；缓存是输入的子集，不另加。`partial`：已知总量中缺至少一项分类的记录数。
- `requests` 去重请求数，`duplicates` 重复请求观测数，`summaries` 剔除的汇总条数，`snapshots` 读到的累计快照数，`rollbacks` 低于高水位条数，`conflicts` 不一致的重复记录数。
- 额外三个数组只出现在顶层：`daily[]` = {date:'YYYY-MM-DD',...小计}（北京时间 UTC+8）；`by_agent[]` = {project,agent,...小计}；`by_project[]` = {project,...小计}。无数据则数组为空。不换算费用、点数或订阅额度。

## 可手工复核的计量规则

本模块接收经 `events/schema.py` 校验的统一事件，不访问未提供的对话、磁盘项目或账户。示例均为合成日志，不代表任何人的真实使用量。**没有用量字段和实际使用 0 是两件事。**

1. **先按事件去重。** 同项目同 id 的原封重传为一条事件，正文冲突由导入端整批拒绝。跨项目的同名 id 不相互覆盖。计量只读取 kind=usage；流转、测试等事件的数量与 Token 没有固定关系。
2. **逐请求。** `mode=request` 以 (project, request_id) 为键。即使父 Agent 也记录了相同请求，也只计在首个观测的 Agent 和北京日下。后续兼容观测可补上缺项；同一字段值冲突或合并后算不平时保留最早可信值，重复数和冲突数各加一。补报前的历史回放仍显示原来缺失的事实，不提前使用未来日志。
3. **缓存。** 本地口径的 input 已含 cached，已知总量取 total 或同时存在的 input + output，绝不再加缓存。显式 0 是有效值。若既无 total 又缺任一输入或输出，不猜剩下的数，而计为未知请求；其已经上报的分类仍出现在分类小计中。因此缺项时不能用分类小计相加来替换已知总量。来源若把命中量另列在输入之外，应先在导出端规范化输入。
4. **累计流。** `mode=snapshot` 每个 (project, agent, stream_id) 各自有一套计数器。第一条有效快照以 0 为起点，后续只把相对上次接受值的净增长归到本次观测的北京日，未观测到的跨日增量不按时长摊分。例如 100 → 60 → 120 计为 100 + 0 + 20，回退 1 次。等值快照增长 0；任一可核对的计数回退或差额不合口径，保留旧基准。真实重启请显式换 stream_id，不从降幅猜计数器重置。缺总量且也算不出总量时只加 unknown_snapshots，不把一次观测冒称为一次请求。缺失分类的相邻快照不猜该分类差额。
5. **父级汇总。** `mode=summary` 只加 summaries，不重复加进用量。摘要即使有总量，也不是可逐笔核对的独立消费。若只看到父级汇总，known 为 0 意为暂无逐笔或快照证据，不等于该项目真的没有消耗。**请求与快照须覆盖不同的工作**；同一个外部来源请二选一，或把重复的聚合量标为 summary。不能仅据金额碰巧相同猜测是否重复。
6. **日期。** 统一为有时区的 ISO 8601，归一到 UTC 毫秒后排序，再按 UTC+08:00 的自然日汇总。例如 2026-12-13T15:59:59.999Z 仍属北京 13 日，下一毫秒已是 14 日。无小时费率、额度比或任何 Pro/Plus 配额推断。

### 固定核对向量

|日 / 角色|观测|计入已知总量|其他统计|
|---|---|---:|---|
|13 日 A|请求 r1：输入 80（其中缓存 50）+ 输出 20|100|1 个请求|
|13 日 B|请求 r2：输入 200（其中缓存 80）+ 输出 50|250|1 个请求|
|13 日上级|换事件 id 重报 r2，总计 250|不重复计入|重复观测 1|
|13 日上级|汇总 350|不重复计入|摘要 1|
|14 日 A|请求 r3，无用量|未知|未知请求 1|

这些记录即使打乱顺序，再把原事件原封导入一遍，仍是 **已知 350，另有 1 个请求未知**。输入 280、输出 70、缓存 130，不能算成 480。源事件重传由存储层去重；观测重复由计量层去重，两者不是一个计数。

## 历史、工时与验收

- 每次从观察点及以前的事件重建。Agent 后来才补登的名字、后来才修复的文件，都不影响早先时刻。事件顺序相同才能断言同毫秒事件的因果；同毫秒按照首次入库顺序，建议源端按实际顺序提交。
- `task` / `status` 显式更新任务，`handoff` 只将目标设为待开始，不能据此推断已工作。Agent 状态从名下任务中优先显示运行、受阻、等待、待开始、失败、完成、取消，同一状态展示最近更新项。只登记但没有活动时无最后活动时间，未上报 running 区间时不猜工时。
- 甘特段记录当前负责人和状态，任务执行毫秒只累加 running；同一人同时跑两项任务时，个人执行时长取区间并集，避免虚增。未关段以观察点为止。完成度按当前 completed 的任务数除以出现过的总任务数，取消等非完成任务仍留在分母。任务重开会回退完成度。
- `artifact` 发布与 `fix` 修复均打开新的一轮审核，即使版本号复用也不会复活旧审查。同一产物历史开发或修复人员自己的通过只算自检。必须在已有产物上、针对当时版本、由开发者之外的人给出独立结果。最近一次有效独立意见决定结果；一次失败测试会撤销先前通过，即使修复或再发版本，也须先在当前版本复测成功、再重新复核（retest_needed 表示尚欠一次复测）。未上报测试并不表示测试通过。verdict 为 pending/pass/fail；test_result 单独记录，可能为 null。
- verified 要求任务已完成、有关联产物且每件都在当前轮次通过独立审查。例：2 项任务中一项完成但它的两个文件只有一件通过，则完成 50%、独立验收 0%，两件都通过才有 50% 独立验收。系统依据日志中的身份、版本、时间与意见计算，不检验真实文件内容，也不证明两个任意标识背后一定是不同的自然人。

## 重跑

从工程根目录执行：

```text
python -B -X utf8 -m unittest discover -s tests -p test_metrics.py -v
```

测试包含上表固定向量、3,000 条乱序观测的独立数学对照、跨日与毫秒边界、补报冲突、项目隔离、快照回退、工时重叠、同号修复、复测和无活动等情况。

## 真实关系与任务归属

`assign` 明确初始经手人和可选依赖，受领时为 `pending`。同一经手人被再次登记派活不重置状态；发生真实换经手人用 `handoff`。对显式派活的任务，非当前经手人的状态事件不转移归属、不刷新状态时间。老日志未显式派活时保留原归属规则。`review_request` 的发送／接收人、产物及版本须在该历史时点已经可见才形成连线；不会改变任务经手人或形成审查通过。独立性和通过结果仍按 `review`、`test` 与真实产物版本计算。
