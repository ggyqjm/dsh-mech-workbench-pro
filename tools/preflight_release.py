# -*- coding: utf-8 -*-
"""发版门：打 tag 之前先问 CI。

背景：v3.3.0 出现过"tag 打了、Release 发了、CI 是红的"——Release 发布时间
比 CI 出结论早了 15 分钟。这个脚本把顺序钉死：**只有 HEAD 的最近一次 CI 结论
是 success 才允许打 tag**。

用法（在仓库根目录）：

    python tools/preflight_release.py                  # 查 HEAD
    python tools/preflight_release.py --sha abc1234      # 查指定提交
    python tools/preflight_release.py --tag v3.3.1       # 通过后打本地 tag 的提示

退出码：0 = 可以发；1 = 不能发（会给原因）；2 = 环境/网络问题（不是"绿"）。

令牌来源（按序）：环境变量 GITHUB_TOKEN / GH_TOKEN，或 --token。
仓库默认 ggyqjm/dsh-mech-workbench-pro，可用 --repo 覆盖。
"""

from __future__ import print_function

import argparse
import json
import os
import subprocess
import sys
import urllib.request

API = "https://api.github.com"


def _say(text):
    """把输出按控制台编码降级（中文 Windows 是 GBK，符号会炸 UnicodeEncodeError）。"""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
        sys.stdout.write(text.encode(encoding, "replace").decode(encoding, "replace") + "\n")


def _token(args):
    if args.token:
        return args.token
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(name)
        if value:
            return value.strip()
    return None


def _get(url, token):
    request = urllib.request.Request(url)
    request.add_header("Accept", "application/vnd.github+json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _head_sha(explicit):
    if explicit:
        return explicit
    try:
        out = subprocess.check_output(["git", "rev-parse", "HEAD"], stderr=subprocess.STDOUT)
        return out.decode("utf-8").strip()
    except Exception as exc:  # noqa: BLE001
        print("[gate] 取不到 git HEAD：%s（请用 --sha 指定）" % exc)
        sys.exit(2)


def main(argv=None):
    parser = argparse.ArgumentParser(description="发版门：CI 绿了才允许打 tag")
    parser.add_argument("--repo", default="ggyqjm/dsh-mech-workbench-pro")
    parser.add_argument("--sha", default=None, help="要检查的提交（默认 HEAD）")
    parser.add_argument("--tag", default=None, help="仅用于提示：通过后要打的 tag 名")
    parser.add_argument("--token", default=None)
    args = parser.parse_args(argv)

    sha = _head_sha(args.sha)
    token = _token(args)
    if not token:
        print("[gate] 没有 GITHUB_TOKEN/GH_TOKEN：无法查询 CI，按『不可发』处理。")
        print("[gate] 设置令牌后重试，或人工确认 CI 绿后再发。")
        return 2

    url = "%s/repos/%s/actions/runs?head_sha=%s&per_page=1" % (API, args.repo, sha)
    try:
        data = _get(url, token)
    except Exception as exc:  # noqa: BLE001
        print("[gate] 查询 CI 失败（网络/权限）：%s" % exc)
        return 2

    runs = data.get("workflow_runs") or []
    if not runs:
        print("[gate] %s 没有 CI 运行记录：可能是还没触发，或提交没推上去。" % sha[:12])
        return 1

    run = runs[0]
    status = run.get("status")
    conclusion = run.get("conclusion")
    print("[gate] commit   : %s" % sha[:12])
    print("[gate] run      : #%s (%s)" % (run.get("run_number"), run.get("html_url")))
    print("[gate] status   : %s / %s" % (status, conclusion))

    if status != "completed":
        print("[gate] CI 还在跑（%s）：等它结束再看，别抢跑。" % status)
        return 1
    if conclusion != "success":
        _say("[gate] [FAIL] CI 结论是 %r，不能打 tag。" % conclusion)
        jobs = []
        try:
            jobs_data = _get("%s/repos/%s/actions/runs/%s/jobs" % (API, args.repo, run.get("id")), token)
            jobs = jobs_data.get("jobs") or []
        except Exception:  # noqa: BLE001
            pass
        for job in jobs:
            if job.get("conclusion") == "failure":
                print("[gate]   失败 job：%s" % job.get("name"))
        return 1

    _say("[gate] [OK] CI 绿，可以打 tag%s。"
         % (" " + args.tag if args.tag else ""))
    if args.tag:
        print("[gate] 下一步：git tag -a %s -m \"%s\" && git push origin %s"
              % (args.tag, args.tag, args.tag))
    return 0


if __name__ == "__main__":
    sys.exit(main())
