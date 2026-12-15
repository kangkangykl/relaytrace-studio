# 本机接口 · RelayTrace Studio

仅服务 127.0.0.1，默认端口 18744（冲突时另选，以控制台为准）。请求仅在本机显式发起，不扫描账号、目录或其他产品的日志。无外部模型。导入和 SDK 来源仅表示接入途径，不核验发送者身份。日志和路径可能含隐私；请使用可信的单人电脑，导出前复查。

- GET /api/health → {app:"AgentScope",instance,ok:true}
- GET /api/state?project=编号&at=编码后的时间。两者可不传，默认最新项目、实时。响应 {project,projects,at,events,snapshot,usage,now,sdk}。未选择项目、空库时 project 和 snapshot 为 null。projects 元素是 {project,count,first_ts,last_ts,sources}。events 是当前项目全事件，以便移动时间轴，不能直接拿它当历史快照。snapshot 只纳入时间戳不晚于 at 的事件，usage 同样受 at 限制，统计除内置赛车模拟以外的所有项目。at、now 为 UTC 毫秒 Z，实时浏览 at=null。sdk 为 {running,project,error}，只代表当前服务进程内最近一次演示，不是通用执行状态。
- POST 统一需要 X-Lab: AgentScope，浏览器必须同源，不返回跨域许可。除文件导入外 Content-Type: application/json。失败返回 HTTP 4xx/5xx 与 {error:中文说明}。
- POST /api/events（本机 SDK）、/api/manual（手工录入），接受同一项目单个事件或数组，5000 条与 8 MiB 上限。POST /api/import?format=json 或 jsonl 或 csv，原始字节，可跨项目，单文件 2 万条、32 MiB。成功返回 {project,projects,inserted,duplicates}，project 为本批首个项目。冲突整批回滚。见 [事件格式](../events/事件格式.md)。
- GET /api/export?project=编号&format=jsonl。另支持 json、csv。导出完整项目事件，不导出服务端来源背书，历史回放时导出也包含其后的记录。用 JSONL 备份。内置 racing-lab 仅供演示，不能通过外部接口写入，复制样例做实验须更换 project。
- POST /api/sample 与 /api/reset-sample 均传 {}。前者加入内置赛车模拟项目，重复加载不重复计数；后者仅移除它，不清除其他项目。POST /api/demo 传 {}，发起一次本机 SDK 演示，返回 {project}。同一进程已有演示运行时拒绝重入。演示输出写在本次数据库同级的新项目目录，仅读写此次生成的文件。导入中的 path 字段只作字符串展示。

[指标与历史口径](../metrics/CONTRACT.md) · [根目录](../README.md)

### 显式协作关系

仍使用 `POST /api/events`，事件可选 `assign`（`agent` 为派活人，`to` 为经手人）、`review_request`（`agent` 为送审人，`to` 为审查人）。沿用 `handoff` 表示当前经手人交接，`review` 表示已做检查的结果。所有记录都要求项目、稳定事件编号及带时区时间。写入回执只确认保存，不能视为工作开始或独立验收通过。

`/api/state?project=...&at=...` 的 `snapshot.relations` 包含当时成立的派活、转交和版本明确的送审；每项有 `type,id,sender,receiver,task,ts`，送审另有 `artifact,version`。未知收件人、尚未发布或版本不符的送审不画线，也不影响任务；原始事件仍可在导出文件中核对。省略 `at` 看当前。字段与完整工作流程请见 [协作上报流程](协作上报流程.md)。
