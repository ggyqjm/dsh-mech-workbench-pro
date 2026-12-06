#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.14.1 S9：两棵树/两轮渲染的「几何变化图」清单（脚本化，禁手写）。

用法：
  python tools/geom_diff.py --old <dir> --new <dir> [--out test/out/geom-diff.json]

判据（lead 对账口径）：PNG sha256 / page_cm / cell_cm 任一变化 → 列入清单。
输出：JSON（全量）+ Markdown 表（stdout 与 .md 同名文件）。
"""
import argparse
import glob
import hashlib
import json
import os
import subprocess

# 墨迹"尺"的默认来源：优先环境变量（开发机可指向自备探针），
# 否则用**仓库内**的墨迹审计器——它是随包发布的同一把尺，
# 保证换机/他人克隆后 probe_sha 仍可复现（旧版写死开发者本机绝对路径，
# 换机即红，且把个人路径带进仓库）。
PROBE_DEFAULT = os.environ.get("PROBE_INK_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "schematic_ink_audit.py")


def _sha256(path):
    if not path or not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def validate(path, probe_path=None):
    """D1：校验 baseline_commit/probe_sha；当前尺不符只 WARN（R3）。"""
    data = json.load(open(path, encoding="utf-8"))
    errors, warns = [], []
    for k in ("baseline_commit", "probe_sha"):
        if not str(data.get(k) or "").strip():
            errors.append("缺少字段 %s" % k)
    if data.get("old") and _git_sha(data["old"]) \
            and str(data.get("baseline_commit")) != _git_sha(data["old"]):
        errors.append("baseline_commit=%s 与旧树 HEAD=%s 不符"
                      % (data.get("baseline_commit"), _git_sha(data["old"])))
    cur = _sha256(probe_path or PROBE_DEFAULT)
    if cur and data.get("probe_sha") and cur != data.get("probe_sha"):
        warns.append("该 json 由旧尺生成（记录 %s… 当前 %s…）"
                     % (str(data["probe_sha"])[:12], cur[:12]))
    return {"ok": not errors, "errors": errors, "warns": warns}


def _git_sha(path):
    """从目录所在 git 树取 commit；取不到返回空串（不猜）。"""
    try:
        out = subprocess.run(
            ["git", "-C", path, "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def _sha(path):
    if not path or not os.path.isfile(path):
        return None
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def _load(d):
    out = {}
    for f in glob.glob(os.path.join(d, "*.geom.json")):
        cid = os.path.basename(f).split(".")[0]
        try:
            with open(f, encoding="utf-8") as fh:
                g = json.load(fh)
        except Exception:
            continue
        png = os.path.join(d, cid + ".png")
        out[cid] = {
            "page_cm": g.get("page_cm"),
            "cell_cm": g.get("cell_cm"),
            "png_sha": _sha(png),
            "png": png,
        }
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", default="")
    ap.add_argument("--new", default="")
    ap.add_argument("--old-sha", default=os.environ.get("GEOM_DIFF_OLD_SHA", ""))
    ap.add_argument("--new-sha", default=os.environ.get("GEOM_DIFF_NEW_SHA", ""))
    ap.add_argument("--baseline-commit", default="")
    ap.add_argument("--probe", default=PROBE_DEFAULT)
    ap.add_argument("--validate", default="")
    ap.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "test", "out", "geom-diff.json"))
    a = ap.parse_args(argv)
    if a.validate:
        r = validate(a.validate, a.probe)
        for w in r["warns"]:
            print("WARN: " + w)
        for e in r["errors"]:
            print("FAIL: " + e)
        print("validate %s：%s" % (a.validate,
                                   "OK" if r["ok"] else "RED"))
        return 0 if r["ok"] else 1
    if not a.old_sha:
        a.old_sha = _git_sha(a.old)
    if not a.new_sha:
        a.new_sha = _git_sha(a.new)
    if not a.baseline_commit:
        a.baseline_commit = a.old_sha or os.environ.get(
            "GEOM_DIFF_BASELINE", "")
    if not a.old_sha:
        print("WARN: old_sha 未提供且无法从旧树取 HEAD——历史基线必须来自旧 "
              "commit 的 worktree/产物，禁止用当前产物冒充。")
    old, new = _load(a.old), _load(a.new)
    rows = []
    for cid in sorted(set(old) | set(new)):
        o, n = old.get(cid), new.get(cid)
        if not o or not n:
            rows.append({"id": cid, "changed": True,
                         "note": "仅一侧存在"})
            continue
        reasons = []
        if o.get("png_sha") != n.get("png_sha"):
            reasons.append("png")
        if o.get("page_cm") != n.get("page_cm"):
            reasons.append("page")
        if o.get("cell_cm") != n.get("cell_cm"):
            reasons.append("cell")
        rows.append({"id": cid, "changed": bool(reasons),
                     "reasons": reasons,
                     "old": o, "new": n})
    changed = [r for r in rows if r["changed"]]
    res = {"old": os.path.abspath(a.old), "new": os.path.abspath(a.new),
           "old_sha": a.old_sha or None, "new_sha": a.new_sha or None,
           "baseline_commit": a.baseline_commit or None,
           "probe_sha": _sha256(a.probe),
           "n_old": len(old), "n_new": len(new),
           "n_changed": len(changed),
           "changed": changed, "all": rows}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=2)
    print("| 图 | 变化 | page_cm old → new | cell old → new | PNG sha old → new |")
    print("|---|---|---|---|---|")
    print("<!-- old_sha=%s new_sha=%s -->" % (res["old_sha"], res["new_sha"]))
    for r in changed:
        if "old" not in r:
            print("| %s | %s | - | - | - |" % (r["id"], r.get("note")))
            continue
        o, n = r["old"], r["new"]
        print("| %s | %s | %s → %s | %s → %s | %s → %s |"
              % (r["id"], ",".join(r["reasons"]),
                 o.get("page_cm"), n.get("page_cm"),
                 o.get("cell_cm"), n.get("cell_cm"),
                 o.get("png_sha"), n.get("png_sha")))
    print("\n%d 图对比，%d 张变化（%s）"
          % (len(rows), len(changed), a.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
