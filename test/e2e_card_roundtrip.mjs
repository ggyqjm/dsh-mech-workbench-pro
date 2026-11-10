// Z1.5-C：mech_card 通道的真实 save/get 往返（走 lib/cards.js 本体，不是复制品）。
// 用法：node test/e2e_card_roundtrip.mjs <workspace> '<payload-json>'
const [workspace, payloadJson] = process.argv.slice(2)
const mod = await import(new URL('../lib/cards.js', import.meta.url).href)
const payload = JSON.parse(payloadJson)
const saved = await mod.saveCard(payload, { workspace })
const got = await mod.getCard(saved.card.id, { workspace })
process.stdout.write(JSON.stringify({
  ok: true,
  path: saved.path,
  id: saved.card.id,
  roundtrip_title: got.card.title ?? null,
  roundtrip_figures: got.card.figures ?? null,
}))
