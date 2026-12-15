"""Start an additional local demo with a separate project ID; never start a second service."""
from argparse import ArgumentParser
from datetime import datetime
from uuid import uuid4

from . import run_demo, StudioError


def main():
    p = ArgumentParser(description="向已启动的本机 RelayTrace Studio 上报一次六角色统计任务。")
    p.add_argument("--url", required=True, help="启动窗口的实际 http://127.0.0.1:端口")
    args = p.parse_args()
    project = "demo-" + datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:8]
    try:
        result = run_demo(args.url, project)
    except (OSError, ValueError, StudioError) as err:
        raise SystemExit(f"本机示例未完成（{type(err).__name__}）。请确认当前服务的地址和目录写权限。")
    print("实际运行完成：", project)
    print("已上报事件：", result["events"])
    print("报告位于项目目录下的 runtime/" + result["report"])


if __name__ == "__main__":
    main()
