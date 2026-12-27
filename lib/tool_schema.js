/**
 * 二次 schema 压缩（v3.4.0）：常驻 schema 只保留「触发条件 + 参数名 + 必填 +
 * 枚举 + 关键约束」，冗长字段/op 速查移到随包技能与 docs/tool-reference.md，
 * 由模型按需加载，避免每轮 LLM 请求重复携带整套手册。
 *
 * 设置 `DSH_MECH_SCHEMA=full` 可还原 index.js 里的详细版（用于对照/排障）。
 * 这里只覆盖 description，不改参数类型、必填性、enum、默认行为。
 */
import { externalSubjectNamespaces } from './extensions.js'

const COMPACT_SCHEMAS = {
  mech_read_problem: {
    description:
      '读题图片（任意学科）：预处理（转正/增强/分栏），可选独立视觉模型转写或审计，产出证据图与存疑清单。收到题图先调本工具；看不清用 ops.zoom；字段与操作见技能 problem-image-reading。',
    parameters: {
      image: { description: '题图路径' },
      workspace: { description: '工作区根目录（缺省会话目录）' },
      out_dir: { description: '输出目录（缺省 <workspace>/mech-images）' },
      ops: {
        description:
          '预处理操作数组；缺省 auto_orient+autocontrast。op：auto_orient、autocontrast、upscale、zoom、deskew、perspective、enhance_text、binarize、rotate；字段见技能 problem-image-reading。',
      },
      split: { description: '分栏：{count,axis,overlap} 或 {mode:"auto"}' },
      second_reader: {
        description: 'true/"transcribe"（默认转写）| false/"off"（不调用）| "audit"（只审计）',
      },
      audit_provider: { description: '审计引擎（siliconflow-qwen/zhipu-glm/deepseek/sensenova/gemini）' },
      ocr: { description: 'off（默认）| auto | on；缺 tesseract 自动跳过' },
      annotation: { description: '生成 bbox 证据图；缺省 audit=true' },
      questions: { description: '审计问题数组（仅 audit）' },
      prompt: { description: '自定义转写提示词（仅 transcribe）' },
    },
  },

  mech_verify_reading: {
    description:
      '读题自检：把转写渲染成图与原图并排回传，核对文字/数值/单位/符号/图表要素；存疑先核对再解题。',
    parameters: {
      original: { description: '原图路径（通常为 mech_read_problem 的 main）' },
      transcription: { description: '转写文本；公式用 $...$' },
      out: { description: '对照图路径；缺省 <workspace>/mech-images/compare-<ts>.png' },
      workspace: { description: '工作区根目录（缺省会话目录）' },
      crop_original: { description: '原图裁切 [l,t,r,b]（0–1）' },
      font_size: { description: '转写面板字号（缺省 22）' },
    },
  },

  mech_analyze: {
    description:
      '力学数值内核：反力、N/Q/M/T、极值、截面几何、应力与独立校核；静不定走力法。绘图用 mech_diagram。spec.op 可路由概念题（claim_split/claim_judge/short_rubric）与学科内核（em:/dsp:/analog:/process:/digital:/ic:/hf:）。完整 spec 见技能 engineering-mechanics 速查。',
    parameters: {
      spec: {
        description:
          '力学：{kind:"bar|beam|shaft",length,units,supports,section,loads,...}；桁架/刚架：{kind:"truss|frame",nodes,members,supports,loads,member_udl?}；deformation 需 section.E；静不定走 force_method。概念题 {op:"claim_split|claim_judge|short_rubric",...}；学科内核 {op:"em:<op>",...}。字段细节见技能 engineering-mechanics 速查。',
      },
      detail: {
        description: 'compact（缺省）：极值+每图≤9 关键点，无原始 JSON；full：全量点+原始 JSON。画图用 full。',
      },
    },
  },

  mech_diagram: {
    description:
      '画工程力学图并回传图片：preset（旧 kind 等价）取 axial|shear|moment|torque|stress|mohr|deflection；panels 可共享 x 轴并列。只呈现给定数据；用 mech_analyze 曲线画图前先取 detail:"full"（compact 每图 9 点）。完整 spec 见技能 engineering-mechanics。',
    parameters: {
      spec: {
        description:
          '{preset:"axial|shear|moment|torque|stress|mohr|deflection",unit,title,x_label,xlim,ylim,segments:[{x0,x1,value,label}],points:[{x,value}],dist:[{y,sigma}],sigma_x,sigma_y,tau_xy,neutral_axis,type:"linear|parabolic",marks,footnotes,panels,width,height,dpi_scale,backend}。例 {"preset":"moment","unit":"kN·m","points":[{"x":0,"value":0},{"x":2,"value":10},{"x":4,"value":0}]}。',
      },
      out: { description: 'PNG 路径；缺省 <workspace>/mech-diagrams/<preset>-<ts>.png' },
      workspace: { description: '工作区根目录（缺省会话目录）' },
    },
  },

  mech_card: {
    description:
      '题目卡片持久化：按 id 存取图片路径、转写、假设、步骤、答案、校核、存疑，上下文压缩后仍可取回。',
    parameters: {
      action: { description: 'save | get | list | append' },
      workspace: { description: '工作区根目录（缺省会话目录）' },
      id: { description: '卡片 id（save 可省，按 title 生成）' },
      card: { description: 'save 字段：{id,title,source_images,transcription,given,find,assumptions,answers,doubts}' },
      field: { description: 'append 字段：steps/doubts/checks/answers' },
      items: { description: 'append 条目（对象或数组）' },
    },
  },

  viz_figure: {
    description:
      '通用出图引擎（学科无关）：声明式 spec→PNG/SVG/PDF；matplotlib 优先，缺则退 Pillow 并列 unsupported。支持多子图 axes、常见 series/图元、数学字体与 preset（力学/电工 bode/kmap/truth_table/信号 spectrum/polezero/smith/timing）；check:true 自动视觉评审。完整字段/示例见技能 engineering-visualization。',
    parameters: {
      spec: {
        description:
          '{out?,title?,subtitle?,note?,width?,height?,dpi_scale?,backend?:"auto|matplotlib|pillow",grid?:{rows,cols},axes:[{slot?,type?,xlim?,ylim?,xlabel?,ylabel?,title?,grid?,legend?,aspect?:"equal",series:[...]}]}。series.kind 及字段（x,y,z,u,v,yerr,expr,xrange,fx,fy,trange,xy,xytext,box…）、轴类型（cartesian/logx/logy/loglog/polar 或 xscale/yscale:"log"）、字体与 preset 详见技能 engineering-visualization 速查。未识别键进 warnings。',
      },
      out: { description: '输出路径；缺省 <workspace>/figures/figure-<ts>.png' },
      backend: { description: 'auto|matplotlib|pillow（缺省 auto）' },
      python: { description: '显式解释器路径' },
      check: { description: '出图后自动视觉质检' },
      qa_provider: { description: '质检引擎（缺省故障转移）' },
      workspace: { description: '工作区根目录（缺省会话目录）' },
    },
  },

  viz_check: {
    description:
      '独立视觉评审：返回 verdict(PASS/FAIL)、文字完整性/乱码、重叠/越界/裁切、图形自洽性与主要问题；也可用 prompt 读图。',
    parameters: {
      image: { description: '图片路径（相对工作区或绝对）' },
      prompt: { description: '自定义提问（需自行要求只输出 JSON）' },
      provider: { description: 'zhipu-glm/deepseek/siliconflow/sensenova/gemini' },
      workspace: { description: '工作区根目录（缺省会话目录）' },
    },
  },

  viz_annotate: {
    description:
      '在原图上做讲解标注并回传图片：0–1 归一化坐标（px:true 时像素），支持框/高亮/箭头/尺寸线/文字/放大/网格/裁剪。只画不做物理判断；超 max_side 等比缩小并写入 warnings。',
    parameters: {
      src: { description: '原图路径（绝对或相对 workspace）' },
      ops: {
        description:
          '标注操作数组：crop、box、highlight、circle、ellipse、arrow、line、dimension、text、zoom、grid、invert、grayscale；字段见技能 engineering-visualization 速查。',
      },
      out: { description: '输出 PNG；缺省 <workspace>/mech-images/annotated-<ts>.png' },
      note: { description: '底部说明（最多 4 行）' },
      workspace: { description: '工作区根目录（缺省会话目录）' },
    },
  },

  viz_schematic: {
    description:
      '画教材级电路原理图（PNG+SVG）：JSON 网表→标准符号 R/C/L/D/V/VAC/I/Q/M/U；可传 ee_result/annotate 做红色电压电流标注。自动布局选 spec.engine="schc"（模电/数电全类型无需 nodes；单级 NPN 共射自动套教材模板），无 TeX 传 render_backend="svg"；不传 engine 时单环自动布局，其余给 nodes，backend auto/mpl/circuitikz 规则不变。完整字段见技能 electrical-signals-circuits。',
    parameters: {
      spec: {
        description:
          '{netlist:[{type,name,nodes,value,polarity?,at?,via?}],ground?,annotate?/ee_result?,nodes?:{节点:[x,y]},wires?:[{from,to}],title?,font_family?,open_ports?,port_names?,engine?:"schc"|"schc-compat",render_backend?:"svg"}。netlist 同 ee_analyze mna；engine=schc 自动排版布线并支持 open_ports/port_names；传统通道单环自动布局，多支路给 nodes。细节见技能 electrical-signals-circuits。',
      },
      out: { description: '输出路径；缺省 <workspace>/figures/schematic-<ts>.png（同名 .svg 一并生成）' },
      python: { description: '显式解释器路径' },
      workspace: { description: '工作区根目录（缺省会话目录）' },
    },
  },

  ee_analyze: {
    description:
      '电工电子确定性内核（公式+独立复核）。op：mna、bjt、filter、rectifier、buck、osc555、mna_ac、two_port、coupled、three_phase、regulator、power_amp、opamp_nonideal；各 op 参数名与示例见技能 electrical-signals-circuits 速查（或 scripts/ee.py OP_PARAMS）。返回 checks/warnings；非线性二极管用 solve_math。',
    parameters: {
      spec: {
        description:
          '{"op":"<op>",...}。例 {"op":"mna","elements":[{"type":"R","name":"R1","nodes":["1","2"],"value":1000},{"type":"V","name":"V1","nodes":["1","0"],"value":5}],"ground":"0"}；filter 的 num/den 可喂 viz_figure preset=bode。',
      },
    },
  },

  semi_analyze: {
    description:
      '微电子器件与工艺确定性内核（材料常数内置，50+ op）。op 全表与参数见技能 electrical-signals-circuits 速查或 scripts/semi.py OP_PARAMS；例 {op:"mos_op",kn:2e-4,lambda:0,vds:3,vgs:1.5,vth:1,wl:10}。返回 checks/warnings。',
    parameters: {
      spec: {
        description:
          '{"op":"<op>",...}。例 semiconductor {"material":"Si","T":300,"nd":1e15}（na/nd 至少一个，cm^-3）；pn_junction {"na":1e17,"nd":1e16,"vr":5}。完整参数见技能速查与 scripts/semi.py 的 OP_PARAMS。',
      },
    },
  },

  signal_analyze: {
    description:
      '信号与系统/DSP 确定性内核。op：fourier_series、fourier_transform、ztransform、iztransform、convolution、sampling、dft、filter_design、statespace、window_analysis、sysresp、sys_interconnect、multirate、psd_welch、lms；参数/示例见技能 electrical-signals-circuits 速查或 scripts/signal.py OP_PARAMS。',
    parameters: {
      spec: {
        description:
          '{"op":"<op>",...}。例 dft {"x":[1,2,3,4]}；filter_design {"mode":"fir","fs":8000,"fc":2000,"n_taps":31}；表达式用受限数学语法。完整参数见 scripts/signal.py OP_PARAMS。',
      },
    },
  },

  rf_analyze: {
    description:
      '高频/电磁确定性内核（CODATA-2018）。op：resonator、matching、transmission_line、plane_wave、waveguide、antenna、microstrip、fresnel、yparams、mixer、phasenoise、stability、fresnel_multilayer、waveguide_mode、polarization、array_factor、lna_nfmatch、iip3、vco_tuning、pa_loadline、onchip_inductor、quarter_wave、smith_chart、normal_incidence、directional_coupler、circulator、magic_tee、wilkinson；参数/示例见技能 electrical-signals-circuits 速查或 scripts/rf.py OP_PARAMS。复数阻抗 "50+25j" 或 {re,im}。',
    parameters: {
      spec: {
        description:
          '{"op":"<op>",...}。例 resonator {"kind":"series","L":100e-6,"C":100e-12,"R":10}；transmission_line {"z0":50,"zl":"100","f":1e9,"length":0.0749}。单位：H/F/Ω/Hz/m。',
      },
    },
  },

  comm_analyze: {
    description:
      '通信原理确定性内核。op：modulation、digital_mod、pcm、channel_coding、matched_filter、channel_model、link_budget；参数/示例见技能 electrical-signals-circuits 速查或 scripts/comm.py OP_PARAMS。',
    parameters: {
      spec: {
        description:
          '{"op":"<op>",...}。例 digital_mod {"scheme":"bpsk","eb_n0_db":10}；link_budget {"pt_dbm":0,"gt_dbi":0,"gr_dbi":0,"f_mhz":2400,"d_km":0.1}。',
      },
    },
  },

  mcu_analyze: {
    description:
      '单片机/嵌入式确定性内核。op：uart_baud、timer_config、adc_spec、pwm_config、i2c_timing、spi_mode、gpio_current、power_budget、interrupt、watchdog、lowpower、memory_map、capture_compare、adc_impedance；参数/示例见技能 electrical-signals-circuits 速查或 scripts/mcu.py OP_PARAMS。',
    parameters: {
      spec: {
        description:
          '{"op":"<op>",...}。例 uart_baud {"f_osc_hz":16000000,"baud":9600}；power_budget {"modes":[{"name":"run","current_ma":20,"time_ms":10}],"battery_mah":2000}。',
      },
    },
  },

  solve_math: {
    description:
      '通用符号/数值求解与独立验算。op：solve、simplify、expand、factor、together、apart、laplace、ilaplace、logic、diff、integrate、limit、series、dsolve、matrix、evaluate、roots、optimize、fit、table、probe、decompose、dist、markov、rk4。sympy 精确路径；缺则 numpy 降级并列 unsupported。完整字段/示例见技能 engineering-problem-solving 速查。',
    parameters: {
      spec: {
        description:
          '{"op":"<op>",...}。常用键：solve:{equations,unknowns}；integrate:{expr,var,limits}；dsolve:{ode,func,ics}；matrix:{a,action}；fit:{x,y,degree}；decompose:{a,action}；dist:{dist,query,...}；markov:{p,action}；rk4:{f,t0,t1,y0,steps}；evaluate:{expr,unit_in?,unit_out?}；可选 digits；evaluate/solve 可给 constants:{"material":"Si","T":300} 注入物理/材料常数。完整字段见技能速查。',
      },
      detail: {
        description: 'compact（缺省）无原始 JSON；full 内嵌完整原始 JSON。',
      },
    },
  },
}

/** 把紧凑描述投影到工具定义上（不改类型/必填/enum 等契约字段）。 */
export function applyCompactSchema(definition) {
  if (!definition || process.env.DSH_MECH_SCHEMA === 'full') return definition
  const schema = COMPACT_SCHEMAS[definition.name]
  if (!schema) return definition
  const parameters = {}
  for (const [key, field] of Object.entries(definition.parameters ?? {})) {
    const override = schema.parameters?.[key]
    parameters[key] = override?.description !== undefined
      ? { ...field, description: override.description }
      : field
  }
  let description = schema.description ?? definition.description
  // 扩展学科内核不需要改本文件：紧凑描述也自动列出外部命名空间。
  if (definition.name === 'mech_analyze') {
    const extra = externalSubjectNamespaces()
    if (extra.length) description = `${description}扩展学科命名空间：${extra.join('/')}。`
  }
  return {
    ...definition,
    description,
    parameters,
  }
}

export { COMPACT_SCHEMAS }
