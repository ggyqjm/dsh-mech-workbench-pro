#!/usr/bin/env node
// v1.11.0 M8：ELK 分层布局"他证"离线脚本（只在测试里跑，不进产品运行时）。
//
// 输入（argv[2] 文件或 stdin）：
//   {"nodes":[{"id":"X1","w":1,"h":0.7}, ...],
//    "edges":[{"s":"X1","t":"X2"}, ...],
//    "options":{"layerGap":3,"nodeGap":2}}
// 输出：
//   {"ok":true,"layers":3,"ranks":{"X1":0,...},
//    "order":[["X1"],["X2","A2"],["O1"]],
//    "length":12.34,
//    "engine":"elkjs@0.9.3"}
// 缺 ELK 包/Node 异常 → {"ok":false,"error":...,"skip":true}（调用方必须显式 SKIP，
// 不许把"没跑"当成绿）。
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));

async function main() {
  const argPath = process.argv[2];
  const raw = argPath ? fs.readFileSync(argPath, "utf-8")
                      : fs.readFileSync(0, "utf-8");
  const input = JSON.parse(raw);
  let ELK;
  try {
    const mod = await import("./vendor/elk.bundled.cjs");
    ELK = mod.default || mod;
  } catch (err) {
    console.log(JSON.stringify({ ok: false, skip: true,
      error: "ELK 未安装：" + String(err && err.message || err) }));
    return;
  }
  const opts = input.options || {};
  const layerGap = Number(opts.layerGap ?? 3.0);
  const nodeGap = Number(opts.nodeGap ?? 2.0);
  const nodes = (input.nodes || []).map((n) => ({
    id: String(n.id),
    width: Number(n.w ?? 1.0),
    height: Number(n.h ?? 0.7),
  }));
  const edges = (input.edges || []).map((e, i) => ({
    id: "e" + i, sources: [String(e.s)], targets: [String(e.t)],
  }));
  if (!nodes.length) {
    console.log(JSON.stringify({ ok: false, error: "空图" }));
    return;
  }
  const graph = {
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
      "elk.layered.crossingMinimization.strategy": "LAYER_SWEEP",
      "elk.layered.spacing.nodeNodeBetweenLayers": String(layerGap),
      "elk.spacing.nodeNode": String(nodeGap),
      "elk.spacing.edgeNode": "0.5",
      "elk.spacing.edgeEdge": "0.5",
      "elk.edgeRouting": "ORTHOGONAL",
    },
    children: nodes,
    edges,
  };
  let res;
  try {
    const elk = new ELK();
    res = await elk.layout(graph);
  } catch (err) {
    console.log(JSON.stringify({ ok: false,
      error: "ELK 布局失败：" + String(err && err.message || err) }));
    return;
  }
  const byId = {};
  for (const n of res.children || []) {
    byId[n.id] = { x: Number(n.x || 0), y: Number(n.y || 0),
                   w: Number(n.width || 0), h: Number(n.height || 0) };
  }
  // 层 = x 相同的一组（宽度一致时 x 量化到 1e-3）
  const xs = [...new Set(Object.values(byId).map((p) => p.x.toFixed(3)))]
    .map(Number).sort((a, b) => a - b);
  const layerOf = {};
  for (const [id, p] of Object.entries(byId)) {
    layerOf[id] = xs.indexOf(Number(p.x.toFixed(3)));
  }
  const order = xs.map((x) => Object.entries(byId)
    .filter(([, p]) => Number(p.x.toFixed(3)) === x)
    .sort((a, b) => a[1].y - b[1].y)
    .map(([id]) => id));
  let length = 0;
  for (const e of input.edges || []) {
    const a = byId[String(e.s)], b = byId[String(e.t)];
    if (!a || !b) continue;
    length += Math.abs((a.x + a.w / 2) - (b.x + b.w / 2))
            + Math.abs((a.y + a.h / 2) - (b.y + b.h / 2));
  }
  console.log(JSON.stringify({
    ok: true, layers: xs.length, ranks: layerOf, order,
    length: Math.round(length * 1000) / 1000,
    positions: byId, engine: "elkjs@0.9.3",
  }));
}

main().catch((err) => {
  console.log(JSON.stringify({ ok: false,
    error: String(err && err.stack || err) }));
  process.exitCode = 1;
});
