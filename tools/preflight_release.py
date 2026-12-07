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
    """令牌来源：--token > GITHUB_TOKEN > GH_TOKEN > `gh auth token`。

    v3.3.2：加 gh 兜底。旧实现没令牌就直接 exit 2，主机上没配环境变量时
    每次都被当成"脚本坏了"而绕过——门就形同虚设。
    """
    if args.token:
        return args.token.strip()
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    try:
        out = subprocess.check_output(["gh", "auth", "token"], stderr=subprocess.DEVNULL)
        token = out.decode("utf-8").strip()
        if token:
            return token
    except Exception:  # noqa: BLE001 —— 没装 gh / 没登录都走这里
        pass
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
    parser.add_argument("--event", default="push",
                        help="只认该事件触发的运行（默认 push）")
    parser.add_argument("--workflow", default="selftest.yml",
                        help="只认该 workflow 文件（默认 selftest.yml）")
    parser.add_argument("--workflow-name", default="selftest",
                        help="workflow 显示名（默认 selftest）")
    args = parser.parse_args(argv)

    sha = _head_sha(args.sha)
    token = _token(args)
    if not token:
        print("[gate] 没有 GITHUB_TOKEN/GH_TOKEN：无法查询 CI，按『不可发』处理。")
        print("[gate] 设置令牌后重试，或人工确认 CI 绿后再发。")
        return 2

    # v3.3.2：必须按 workflow + event 过滤。旧实现只按 head_sha 取第一条，
    # 以后仓库里再加一个 workflow（docs/lint…），它绿了就会把红着的 selftest 放过去。
    url = ("%s/repos/%s/actions/runs?head_sha=%s&event=%s&per_page=20"
           % (API, args.repo, sha, args.event))
    try:
        data = _get(url, token)
    except Exception as exc:  # noqa: BLE001
        print("[gate] 查询 CI 失败（网络/权限）：%s" % exc)
        return 2

    runs = data.get("workflow_runs") or []
    if not runs:
        print("[gate] %s 在 event=%s 下没有 CI 运行记录：可能还没触发，或提交没推上去。"
              % (sha[:12], args.event))
        return 1

    # 只认指定的 workflow（按 .github/workflows 下的文件名/路径尾段匹配）。
    # 有 path 字段就只认 path —— 不能再用 name 兜底，否则 --workflow docs.yml
    # 会被 name=="selftest" 的同类运行放过去（实测踩到）。
    wanted = args.workflow.strip().rstrip("/")
    if any(r.get("path") for r in runs):
        matched = [r for r in runs if str(r.get("path") or "").endswith(wanted)]
    else:
        matched = [r for r in runs if str(r.get("name") or "") == args.workflow_name]
    if not matched:
        print("[gate] %s 没有找到 workflow=%r 的运行记录（现有：%s）。"
              % (sha[:12], wanted, ", ".join(sorted({str(r.get("path")) for r in runs}))))
        return 1
    run = matched[0]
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
