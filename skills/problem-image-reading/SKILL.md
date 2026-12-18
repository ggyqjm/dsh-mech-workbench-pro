---
name: problem-image-reading
description: 题目图片的读取与核对规范。学生发来题目照片、截图、手写稿、试卷整页、图表或表格，需要把它准确转写成结构化题面（含 LaTeX、单位、图中要素、存疑标注）时使用；也用于判断"这个数值到底读对没有"。涵盖任意学科。
含工具字段速查。
---

# 原则

**读图的目标不是"看懂大意"，而是"每个数值、单位、符号、下标都可核对"。**
这一步错了，后面全错，而且错得看起来很有道理。

**使用约定**：调用 `mech_read_problem` 后，先看 `must_confirm` 与 `annotation_path` 指向的证据图，逐项确认后再引用 `quantities`；`must_confirm` 非空时不得直接引用任何 `quantities`。

你可以直接看图（当前路由已声明图片输入）。所以：
- 允许看图 → 但**关键数值仍要逐项复述**给学生确认，尤其是：
  数字（10 / 1.0 / 16）、单位（kN / N、mm / m、MPa / Pa）、下标（σ₁ vs σₓ，R_A vs R_B）、
  上下标与幂次（cm³、m⁴、10²）、正负号、方向箭头、支座类型。
- 看不清就**说看不清**，不许猜。给出位置描述（"图右下角第 3 行那个数值"），
  并给出你倾向的两种可能读法，请学生选。

# 步骤

1. **先看整图**：几张图？一页几题？→ 一页多题用 `mech_read_problem` 的 `split`（`{"mode":"auto"}` 可按空白自动切）。
2. **预处理**（`mech_read_problem` 的 `ops`）：
   - 默认 `auto_orient` + `autocontrast` 就够。
   - 手机斜拍 → `{"op":"deskew"}`；明显透视（纸面梯形）→ `{"op":"perspective"}`（或先 `auto_detect`）。
   - 浅色扫描 / 复印发灰 → `{"op":"enhance_text"}` 或 `{"op":"binarize"}`。
   - **小字读不清 → `{"op":"zoom","box":[l,t,r,b],"factor":3}`**（box 是 0–1 归一化）。
     这是最有用的一步：先把可疑区域放大成一张新图，再看。
   - `probe` 可以只读探测图片指标并给出建议 ops（对比度低 / 边框过小 / 有旋转）。
3. **转写结构**（默认提示词会要求这些字段）：
   `subject`、`statement_latex`、`given`（每条含量/符号/数值/单位）、`find`、
   `figure`（几何尺寸、标注、支座/连接/元件、坐标系、曲线关键点）、`tables`、`equations`、
   `constants`、`low_confidence`（低置信字段 + 位置 + 为什么不确定）、`unreadable`。
4. **核对**（有疑问时必做）：
   - `mech_verify_reading`：把你的转写渲染成图，与**原图并排**输出对照图 → 自己逐项比对。
   - `viz_annotate`：在原图上圈出/放大你读的那个数 → 再确认一次。
   - 现在你能看到对照图，**要真的去看**，而不是只看工具返回的 "ok"。
5. **复述给学生**：题目复述 + 存疑清单 → 等确认。图片题**未确认不得求解**。

# 硬性规则

- 只转写、不求解、不画解题图（标注讲解归 `viz_annotate`）。
- 看不清就说不清；宁可多问一句，不要脑补一个数。
- 单位、上下标、正负号是"字"，不是"意思"——照抄原图，不要顺手"规范化"。
- 表格与图表是题面的一部分：坐标轴名、单位、刻度、图例、关键点数值都要转写。
- 手写稿的 1/7、0/6、2/z、μ/u、下标数字尤其要放慢，必要时放大再读。

# 输出模板（复述时用）

```
【题目复述】
- 学科 / 题型：
- 题面：
- 已知（逐条：符号 = 数值 单位）：
- 所求：
- 图中要素：
- 公式：
【存疑】无 / 具体位置 + 两种读法
```

## 工具字段速查（mech_read_problem / mech_verify_reading / mech_card）

- `mech_read_problem`：`image`（题图路径）、`workspace`、`out_dir`、`ops`（缺省 `auto_orient+autocontrast`）、`split`、`second_reader`（`true/"transcribe"` 默认转写；`false/"off"` 关闭；`"audit"` 只审计）、`audit_provider`、`ocr`（`off/auto/on`）、`annotation`、`questions`、`prompt`。
- `ops` 可用：`auto_orient`、`autocontrast(cutoff)`、`upscale(factor)`、`zoom(box:[l,t,r,b] 0–1, factor)`、`deskew`、`perspective(corners:[[x,y]×4])`、`enhance_text`、`binarize`、`rotate(angle 度，正=逆时针)`。
- `split`：`{"count":3,"axis":"y","overlap":0.05}` 或 `{"mode":"auto"}`。
- `audit` 模式返回 `flags`、`must_confirm` 与 bbox 证据图；`annotation` 缺省 audit=true、transcribe=false；`questions` 仅 audit 生效；`prompt` 仅 transcribe 生效。`ocr` 缺失 tesseract 时自动跳过且不阻断。
- `mech_verify_reading`：`original`、`transcription`（公式 `$...$`）、`out`、`workspace`、`crop_original:[l,t,r,b]`（0–1）、`font_size`（缺省 22）。
- `mech_card`：`action` 为 `save|get|list|append`；`save` 字段 `{id,title,source_images,transcription,given,find,assumptions,answers,doubts}`；`field` 取 `steps/doubts/checks/answers`；`items` 单个对象或数组。

## 运行时调用建议（v3.5.0）

- **同图重读先复用，不重复上传/OCR**：`vision.py` / `ocr_whitelist.py` 结果按图片内容（字节数+SHA-256）缓存，同图复制、改名或换时间戳路径都会命中；只有改图（哪怕同路径覆盖）才失配重算。
- **同原图+同 `out_dir`+同 `ops` 的 `mech_read_problem` 会复用已落盘预处理产物**（跳过重复预处理），并仍返回指向有效文件的 `main`；改了 `ops`/`split`/`out_dir` 才会重新预处理。
- **视觉第二读者与 OCR 并行**：同一次 `mech_read_problem` 里 `second_reader`（audit/transcribe）与 `ocr` 同时执行，不需要为了“先 OCR 再转写”而拆成两次调用。
- 需要换预处理参数对比时直接改参调用，无需手动清理 `mech-images`；缓存条目最多 16 条且校验输出文件存在，文件被删会自动重算。
