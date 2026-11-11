# -*- coding: utf-8 -*-
"""B19-3：dulwich 提交 + 生成 git bundle（无 git.exe 环境的替代路径）。

bundle 先落仓库内 test/out/，交付时复制到上一棒 bundle 所在的交付目录
（与 zcode-v161-b19.bundle 并列，由外层批处理完成复制）。
"""
import io
import os
from pathlib import Path

from dulwich import porcelain
from dulwich.pack import write_pack_objects
from dulwich.repo import Repo
from dulwich.walk import Walker

REPO = Path(__file__).resolve().parent.parent  # tools/ 的上一级 = 仓库根
BUNDLE_IN_REPO = REPO / "test" / "out" / "git-commit-bundle.bundle"

MSG = ("B19-4: 标注放置算法 + 三条标注 lint（修补令 A/B/C/D 全修）\n\n"
       "- A 斜置元件禁用 l=/a=：水平 \\node 于中点+外法线×0.55/1.05 格\n"
       "- B 侧别计算：对称元件画向二选一按避让评分（实盒两遍编译、\n"
       "  边缘镜像 rev 预测、0.12cm 保守边距、tier-3 八候选兜底、\n"
       "  全配置 best-response 播种迭代）；l_=/a_= 翻面语法经探针证伪弃用\n"
       "- C 三条标注 lint（label-rotated/label-on-dot/label-label-overlap，\n"
       "  解析 text-SVG 文本节点）：G1/G12/G17 全 0 finding；\n"
       "  变异 V1/V2/V3 各自单独跑各自变红（--mutations exit 0）\n"
       "- D mpl R25/R26/R27 存量 = 对照基线（blocker=23 high=30 未动，\n"
       "  golden 545 条 0 diff 为证），未标成已修\n"
       "- V4：G12 双回流线净距 0.5 → 1.2 格\n"
       "- 产物：G1/G12/G17 全门绿（7.90x9.00 / 9.00x5.88 / 9.95x5.58cm）\n"
       "- 回归：golden 545 条 0 diff；schematic_cases 24 项 0 失败；\n"
       "  lint 42 张同分布；tikz_cases 3/3 PASS + --mutations PASS\n"
       "- REPORT-B19-4.md：先红后绿证据链 + mpl-vs-tikz 标注对照表")

os.environ.setdefault("EMAIL", "zcode@dsh.local")
os.environ.setdefault("GIT_AUTHOR_NAME", "zcode")
os.environ.setdefault("GIT_COMMITTER_NAME", "zcode")

with Repo(str(REPO)) as repo:
    print("HEAD before:", repo.head().decode())
    status = porcelain.status(str(REPO))
    raw = set(status.staged) | set(status.unstaged)
    changed = sorted(p.decode(errors="replace") if isinstance(p, bytes) else p
                     for p in raw)
    print("changed/added:", len(changed))
    for p in changed[:24]:
        print("  ", p.decode(errors="replace") if isinstance(p, bytes) else p)
    porcelain.add(str(REPO), [
        "tools/tikz_emit.py", "tools/tikz_batch.py",
        "tools/schematic_oracle.py", "scripts/schematic_grid.py",
        "tools/git_commit_bundle.py", "test/make_crops_b19_4.py",
        "test/cases/tikz_cases.py", "REPORT-B19.md", "REPORT-B19-4.md",
        "test/out/schematic-tikz/G1/G1.png", "test/out/schematic-tikz/G1/G1.tex",
        "test/out/schematic-tikz/G1/G1.pdf", "test/out/schematic-tikz/G1/G1.svg",
        "test/out/schematic-tikz/G12/G12.png", "test/out/schematic-tikz/G12/G12.tex",
        "test/out/schematic-tikz/G12/G12.pdf", "test/out/schematic-tikz/G12/G12.svg",
        "test/out/schematic-tikz/G17/G17.png", "test/out/schematic-tikz/G17/G17.tex",
        "test/out/schematic-tikz/G17/G17.pdf", "test/out/schematic-tikz/G17/G17.svg",
        "test/out/schematic-tikz/tikz_cases_report.json",
        "test/out/schematic-tikz/tikz_mutations_report.json",
    ])
    commit_sha = porcelain.commit(str(REPO), message=MSG)
    print("commit:", commit_sha.decode() if isinstance(commit_sha, bytes)
          else commit_sha)

with Repo(str(REPO)) as repo:
    ref = b"refs/heads/feat/schematic-v2"
    try:
        target = repo.refs[ref]
        ref_out = ref
    except KeyError:
        target = repo.head()
        ref_out = b"HEAD"
    print("bundling", ref_out.decode(), target.decode())
    seen = {}

    def add_obj(sha):
        if sha in seen:
            return
        obj = repo.object_store[sha]
        seen[sha] = obj
        if obj.type_name == b"tree":
            for _mode, _name, sub in obj.items():
                add_obj(sub)

    commit_obj = repo.object_store[target]
    seen[target] = commit_obj
    add_obj(commit_obj.tree)
    # 全部祖先提交（bundle 需完整历史，无 prerequisites）
    cur = commit_obj
    while True:
        parents = cur.parents
        if not parents:
            break
        psha = parents[0]
        pobj = repo.object_store[psha]
        if psha in seen:
            break
        seen[psha] = pobj
        add_obj(pobj.tree)
        cur = pobj
    buf = io.BytesIO()
    from dulwich.object_format import DEFAULT_OBJECT_FORMAT  # noqa: E402
    write_pack_objects(buf.write, list(seen.values()), DEFAULT_OBJECT_FORMAT)
    payload = (b"# v2 git bundle\n" + ref_out + b" " + target + b"\n\n"
               + buf.getvalue())
    BUNDLE_IN_REPO.write_bytes(payload)
    print("bundle:", BUNDLE_IN_REPO.name, "objects:", len(seen),
          "bytes:", len(payload))

    # 验证 HEAD 树包含本轮交付文件
    from dulwich.objects import Tree  # noqa: E402
    tree = repo.object_store[commit_obj.tree]

    def lookup(t, parts):
        key = parts[0].encode()
        if key not in t:
            return None
        _mode, sha = t[key]
        if len(parts) == 1:
            return sha
        return lookup(repo.object_store[sha], parts[1:])

    for path in ("test/cases/tikz_cases.py", "REPORT-B19.md",
                 "tools/git_commit_bundle.py",
                 "test/out/schematic-tikz/G1/G1.png"):
        parts = path.split("/")
        got = lookup(tree, parts)
        print("  tracked:", path, "->", "OK" if got else "MISSING")
