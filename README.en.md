# RelayTrace Studio

**A DOTS × six-subagent workflow in practice. Six workstreams, one timeline: see who took over, who checked the work, and which version passed.**

A build passed review yesterday, but the file changed today. Does that approval still count? Scrub the timeline through a failed test, a fix, a retest, and an independent review to see how the evidence changes. RelayTrace is a local dashboard for workflow events that collaborators submit explicitly.

[简体中文](README.md) · [Source on GitHub](https://github.com/kangkangykl/relaytrace-studio)

## What's in the dashboard

| View | What you can inspect |
| --- | --- |
| Collaboration map | Members, assignments, task dependencies, handoffs, review requests, and review outcomes. Stale in-progress signals appear as unknown. |
| Timeline replay | Rebuild a previous view by submitted event time, without counting reviews timestamped after that point. |
| Artifacts and reviews | Task completion, passing tests, and independent approval are tracked separately. A new revision doesn't inherit its predecessor's approval. |
| Usage | Sum reported counters, deduplicate identifiable observations, and leave missing figures unknown. The dashboard does not estimate spending or account limits. |

The design grew out of a real workflow with a coordinator and six worker roles. In one independently reviewed case, the submitter labeled those roles “GPT‑6.3 Astra Ultra.” The application does not authenticate those labels and does not provide, run, or grant access to those models. The public repository contains only synthetic examples, not the original project records.

## Quick start

1. Extract into a writable directory. Bring Python 3.11+ with SQLite JSON functions and a web browser. No extra Python packages, GPU, or model key are required to run the dashboard.
2. On Windows, double-click `一键启动.bat`, or run this from the project directory:

       python -I -B -X utf8 app.py --no-browser

   Open the localhost URL printed in the terminal (usually `http://127.0.0.1:18744/`). On Linux, use `python3` if needed.
3. Choose “接入项目” to load the synthetic racing-team replay. Or launch the local SDK demo: six Python roles compute and cross-check teaching statistics without a model call.
4. Import `samples/calibration.jsonl` via “导入日志.” Reimporting the same file still yields 350 known tokens and one request with unknown usage. Those are fixture numbers.
5. Stop with `停止服务.bat` on Windows or run `python -I -B -X utf8 app.py --stop`. If you used `--db` to start, pass the same path to stop.

## Trace a failed review from the graph

Load the racing demo under “接入项目”. In “协作拓扑” (the graph), select “审查结果” (reviews) and click **川岬 → 衡轴**, or Tab to the line and press Enter. Why does the finish gate have two passing reviews?

1. In the evidence panel, find `bay-043` and choose “定位时间线” (locate in timeline). A car landed exactly on the line and lost a lap. The first approval of v1 (`bay-032`) no longer counts.
2. Choose “返回拓扑” (back to graph), close the evidence panel, and expand 逐影’s task under “等谁处理” (who’s waiting). 逐影 reported a blocker and needs 衡轴 to fix the gate. A dependency alone does not prove that a task is blocked.
3. Choose “回到实时” (back to live) and reopen the same line to inspect `bay-053`. This independent review applies to v2. A request, a self-check, and independent approval are different events.

After loading the demo, append `?project=racing-lab` to the local dashboard URL to open that project directly. Replay is read-only. Locating a record highlights it within a time-based snapshot, which also includes other events with the same timestamp.

**Optional browser regression test.** Developers need Node.js 22+, Python 3.11+ and Chrome or Edge. Substitute local paths below; the last argument defaults to `python`:

    node tests/edge_browser.cjs "path to browser executable" "existing scratch directory" "path to Python executable"

The test starts its own loopback service, synthetic event database and browser profile. Afterward, remove only the temporary subdirectory printed by the script, not its parent.

## Give the graph something real to show

- **Organization:** Set `parent` when registering a member. The local `kang.py` reporter takes it explicitly with `--parent`.
- **Assignment:** Use `assign` to record the assignment and assignee. The task starts pending; the assignee reports actual work with `task` or `status`.
- **Handoff:** Use `handoff` when ownership actually changes. Asking someone to review doesn't transfer the task.
- **Review request:** Use `review_request` for a registered artifact version and a named reviewer. It isn't an approval. Record the outcome with `review`.

With no matching event, the graph doesn't invent an edge or backfill prior records. See the [event reporting workflow](docs/协作上报流程.md) for examples.


## Bring your own workflow

Register work manually, submit events with the local Python SDK, or import JSON, JSONL, or CSV. Submitted identities and review evidence are not independently authenticated; file references are display text. The dashboard does not scan chats, accounts, or folders, and it doesn't start agents or call models. The server binds to loopback and is intended for a trusted single-user machine, not public hosting or multi-user authentication.

- [Event schema](events/事件格式.md) · [Local API](docs/API.md) · [Review and usage rules](metrics/CONTRACT.md)
- An independent project, not affiliated with OpenAI or the existing [AgentScope framework](https://github.com/agentscope-ai/agentscope). Model names here identify labels from a workflow example only.

## License

Repository code is released under the [MIT License](LICENSE). Third-party model names are not licensed by this repository, and real project logs are not included.
