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

REPO = Path(r"D:\DSHwork\zcode-v161")
BUNDLE_IN_REPO = REPO / "test" / "out" / "zcode-v161-b19-3.bundle"

MSG = ("B19-3: circuitikz 验收修补（修补令 6 项全修）\n\n"
       "- tikz_emit 重写：to_tikz 单出口（P0-2）、轨/地挂线全量（P0-1）、\n"
       "  引脚-器件映射去重（跨器件真导线不再被吞）、V/VAC 自下而上画（P1-2）\n"
       "- schematic_grid：embed(pitch, bridge_style)、Q 块 C/E 列距（P1-1）、\n"
       "  self.ROW 行距映射、_embed_bridge_diamond 菱形模板（P0-3）、\n"
       "  分压上臂置顶/源下移（标签让位）、pitch>=2 跳过 aspect_widen\n"
       "- schematic_oracle：parse_svg 补 H/h/V/v（cur_raw）+ 线宽下限 0.2pt\n"
       "  （circuitikz 0.3985pt 线此前全被过滤器丢弃）\n"
       "- 新增 test/cases/tikz_cases.py：SVG oracle 门 + 三条硬断言 + 门 D +\n"
       "  too-dense 出口；tikz_batch.py 改为薄壳\n"
       "- 产物：G1/G12/G17 全绿（8.07x9.00 / 9.00x5.33 / 9.95x5.63cm），\n"
       "  红基线快照 test/out/schematic-tikz-baseline-red/\n"
       "- 回归：golden 545 条 0 diff；schematic_cases 24 项 0 失败；R05 遗留 5 张\n"
       "- REPORT-B19.md：逐条证据版")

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
        "tools/git_commit_bundle.py",
        "test/cases/tikz_cases.py", "REPORT-B19.md",
        "test/out/schematic-tikz/G1/G1.png", "test/out/schematic-tikz/G1/G1.tex",
        "test/out/schematic-tikz/G1/G1.pdf", "test/out/schematic-tikz/G1/G1.svg",
        "test/out/schematic-tikz/G12/G12.png", "test/out/schematic-tikz/G12/G12.tex",
        "test/out/schematic-tikz/G12/G12.pdf", "test/out/schematic-tikz/G12/G12.svg",
        "test/out/schematic-tikz/G17/G17.png", "test/out/schematic-tikz/G17/G17.tex",
        "test/out/schematic-tikz/G17/G17.pdf", "test/out/schematic-tikz/G17/G17.svg",
        "test/out/schematic-tikz/tikz_cases_report.json",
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
        for name, sub in t.as_dict().items():
            if name.decode() == parts[0]:
                if len(parts) == 1:
                    return sub
                return lookup(repo.object_store[sub], parts[1:])
        return None

    for path in ("test/cases/tikz_cases.py", "REPORT-B19.md",
                 "tools/git_commit_bundle.py",
                 "test/out/schematic-tikz/G1/G1.png"):
        parts = path.split("/")
        got = lookup(tree, parts)
        print("  tracked:", path, "->", "OK" if got else "MISSING")
