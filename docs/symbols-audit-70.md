# 70 类符号逐条结账（v1.7.9 · Z2）

口径：一行一类，共 **70** 行。状态只有两种——**可画**（注册表里有独立画法，过 S1 形状门）或**不画**（`UnsupportedSymbol`，并给出为什么不做）。
S1 形状门证据统一为 `test/cases/schematic_symbols_cases.py` 的 `sch_symbol_sheet.self_check()`（全类 / P1 插槽 / 6 方向校样 / etype 全覆盖，v1.7.9 实跑 PASS）。
注册表键名即 `scripts/schematic_symbols.py` 的 `REGISTRY` 键；不可画的在 `P1_SLOTS` 里。

| 编号 | 名称 | 状态 | 证据 | 依据 |
|---|---|---|---|---|
| 1 | 电阻 R | 可画 | S1 通过；`REGISTRY["R"]` | GB/T 4728.4 / IEC 60617-4 |
| 2 | 电位器 R_pot | 可画 | S1 通过；`REGISTRY["R_pot"]` | GB/T 4728.4 |
| 3 | 排阻 R_array | 可画 | S1 通过；`REGISTRY["R_array"]` | GB/T 4728.4 / 教材排阻画法 |
| 4 | 电容 C | 可画 | S1 通过；`REGISTRY["C"]` | GB/T 4728.4 |
| 5 | 电解电容 C_pol | 可画 | S1 通过；`REGISTRY["C_pol"]` | GB/T 4728.4（极性板） |
| 6 | 电感 L | 可画 | S1 通过；`REGISTRY["L"]` | GB/T 4728.4 |
| 7 | 铁芯电感 L_core | 可画 | S1 通过；`REGISTRY["L_core"]` | GB/T 4728.4（铁芯双线） |
| 8 | 可变电感 L_var | 可画 | S1 通过；`REGISTRY["L_var"]` | GB/T 4728.4（斜箭头） |
| 9 | 直流电压源 V | 可画 | S1 通过；`REGISTRY["V"]` | GB/T 4728.2（圆圈+横杠） |
| 10 | 交流电压源 VAC | 可画 | S1 通过；`REGISTRY["VAC"]`（正弦） | GB/T 4728.2 |
| 11 | 电流源 I | 可画 | S1 通过；`REGISTRY["I"]`（圆圈+箭头，与 V 区分） | GB/T 4728.2 |
| 12 | 基准电压源 VREF | 可画 | S1 通过；`REGISTRY["VREF"]` | GB/T 4728.2 / 教材基准源画法 |
| 13 | 熔断器 FUSE | 可画 | S1 通过；`REGISTRY["FUSE"]` | GB/T 4728.7 |
| 14 | 灯泡 LAMP | 可画 | S1 通过；`REGISTRY["LAMP"]` | GB/T 4728.6 |
| 15 | 开关 SW | 可画 | S1 通过；`REGISTRY["SW"]` | GB/T 4728.7 |
| 16 | 按钮 SW_push | 可画 | S1 通过；`REGISTRY["SW_push"]` | GB/T 4728.7 |
| 17 | 变压器 TRANSFORMER | 可画 | S1 通过；`REGISTRY["TRANSFORMER"]` | GB/T 4728.6 |
| 18 | 接地 ground | 可画 | S1 通过；`REGISTRY["ground"]` | GB/T 4728.2 |
| 19 | 二极管 D | 可画 | S1 通过；`REGISTRY["D"]` | GB/T 4728.5 |
| 20 | 稳压二极管 D_zener | 可画 | S1 通过；`REGISTRY["D_zener"]` | GB/T 4728.5（折线阴极） |
| 21 | 发光二极管 D_led | 可画 | S1 通过；`REGISTRY["D_led"]` | GB/T 4728.5（外向箭头） |
| 22 | 肖特基二极管 D_schottky | 可画 | S1 通过；`REGISTRY["D_schottky"]` | GB/T 4728.5（S 形阴极） |
| 23 | 变容二极管 D_var | 可画 | S1 通过；`REGISTRY["D_var"]` | GB/T 4728.5（斜划线） |
| 24 | 光电二极管 D_photo | 可画 | S1 通过；`REGISTRY["D_photo"]` | GB/T 4728.5（内向箭头） |
| 25 | TVS 二极管 D_tvs | 可画 | S1 通过；`REGISTRY["D_tvs"]` | GB/T 4728.5 / 教材瞬态抑制管 |
| 26 | 双向触发二极管 DIAC | 可画 | S1 通过；`REGISTRY["DIAC"]` | GB/T 4728.5（双向） |
| 27 | NPN 三极管 Q_npn | 可画 | S1 通过；`REGISTRY["Q_npn"]` | GB/T 4728.5 |
| 28 | PNP 三极管 Q_pnp | 可画 | S1 通过；`REGISTRY["Q_pnp"]` | GB/T 4728.5 |
| 29 | 光电三极管 Q_photo | 可画 | S1 通过；`REGISTRY["Q_photo"]` | GB/T 4728.5 |
| 30 | NMOS 增强 M_nmos | 可画 | S1 通过；`REGISTRY["M_nmos"]` | GB/T 4728.5（增强型断线沟道） |
| 31 | PMOS 增强 M_pmos | 可画 | S1 通过；`REGISTRY["M_pmos"]` | GB/T 4728.5 |
| 32 | NMOS 耗尽 M_nmos_d | 可画 | S1 通过；`REGISTRY["M_nmos_d"]` | GB/T 4728.5（耗尽型实线沟道） |
| 33 | PMOS 耗尽 M_pmos_d | 可画 | S1 通过；`REGISTRY["M_pmos_d"]` | GB/T 4728.5 |
| 34 | N 沟道 JFET J_njfet | 可画 | S1 通过；`REGISTRY["J_njfet"]` | GB/T 4728.5 |
| 35 | P 沟道 JFET J_pjfet | 可画 | S1 通过；`REGISTRY["J_pjfet"]` | GB/T 4728.5 |
| 36 | 晶闸管 SCR | 可画 | S1 通过；`REGISTRY["SCR"]` | GB/T 4728.5（控制极） |
| 37 | 双向晶闸管 TRIAC | 可画 | S1 通过；`REGISTRY["TRIAC"]` | GB/T 4728.5（双向） |
| 38 | 运算放大器 U | 可画 | S1 通过；`REGISTRY["U"]`（三角+±） | GB/T 4728.13 / 童诗白《模拟电子技术基础》 |
| 39 | 跨导运放 OTA | **不画** | `UnsupportedSymbol("OTA")`，`P1_SLOTS["OTA"]` | 本轮不做：模电本科作业只用理想运放/比较器；OTA 属集成电路内部结构，需专门的跨导符号（GB/T 4728.13 附录），且与 U 的三角符号易混。留 P2 |
| 40 | 比较器 CMP | 可画 | S1 通过；`REGISTRY["CMP"]` | GB/T 4728.13 |
| 41 | 模拟乘法器 MULT | 可画 | S1 通过；`REGISTRY["MULT"]` | GB/T 4728.13（× 号方框） |
| 42 | 有源滤波器 FILTER | 可画 | S1 通过；`REGISTRY["FILTER"]` | GB/T 4728.13（方框+传递函数） |
| 43 | 环形混频器 MIXER_RING | 可画 | S1 通过；`REGISTRY["MIXER_RING"]` | GB/T 4728.13 / 高频教材混频画法 |
| 44 | 与门 AND | 可画 | S1 通过；`REGISTRY["AND"]` | GB/T 4728.12（国标矩形廓） |
| 45 | 或门 OR | 可画 | S1 通过；`REGISTRY["OR"]` | GB/T 4728.12 |
| 46 | 非门 NOT | 可画 | S1 通过；`REGISTRY["NOT"]` | GB/T 4728.12 |
| 47 | 与非门 NAND | 可画 | S1 通过；`REGISTRY["NAND"]` | GB/T 4728.12 |
| 48 | 或非门 NOR | 可画 | S1 通过；`REGISTRY["NOR"]` | GB/T 4728.12 |
| 49 | 异或门 XOR | 可画 | S1 通过；`REGISTRY["XOR"]` | GB/T 4728.12 |
| 50 | 同或门 XNOR | 可画 | S1 通过；`REGISTRY["XNOR"]` | GB/T 4728.12 |
| 51 | 缓冲器 BUFFER | 可画 | S1 通过；`REGISTRY["BUFFER"]` | GB/T 4728.12 |
| 52 | 传输门 TG | 可画 | S1 通过；`REGISTRY["TG"]` | GB/T 4728.12 |
| 53 | D 触发器 DFF | 可画 | S1 通过；`REGISTRY["DFF"]` | GB/T 4728.12 / 阎石《数字电子技术基础》 |
| 54 | JK 触发器 JKFF | 可画 | S1 通过；`REGISTRY["JKFF"]` | GB/T 4728.12 |
| 55 | T 触发器 TFF | 可画 | S1 通过；`REGISTRY["TFF"]` | GB/T 4728.12 |
| 56 | 基本 RS 触发器 SR | 可画 | S1 通过；`REGISTRY["SR"]` | GB/T 4728.12 |
| 57 | 移位寄存器 SRG | 可画 | S1 通过；`REGISTRY["SRG"]` | GB/T 4728.12 |
| 58 | D 锁存器 DLatch | 可画 | S1 通过；`REGISTRY["DLatch"]` | GB/T 4728.12 |
| 59 | 计数器 COUNTER | 可画 | S1 通过；`REGISTRY["COUNTER"]` | GB/T 4728.12（CTR） |
| 60 | 译码器 DEC | 可画 | S1 通过；`REGISTRY["DEC"]` | GB/T 4728.12（DEC） |
| 61 | 编码器 ENC | 可画 | S1 通过；`REGISTRY["ENC"]` | GB/T 4728.12（ENC） |
| 62 | 数据选择器 MUX | 可画 | S1 通过；`REGISTRY["MUX"]` | GB/T 4728.12（MUX） |
| 63 | 全加器 Sum | 可画 | S1 通过；`REGISTRY["Sum"]` | GB/T 4728.12 |
| 64 | 半加器 HA | 可画 | S1 通过；`REGISTRY["HA"]` | GB/T 4728.12 |
| 65 | 声表面波器件 SAW | 可画 | S1 通过；`REGISTRY["SAW"]` | GB/T 4728.13 / 高频教材 |
| 66 | 陶瓷谐振器 RESONATOR | **不画** | `UnsupportedSymbol("RESONATOR")`，`P1_SLOTS["RESONATOR"]` | 本轮不做：谐振器在本科题里一律用「晶振 XTAL + 电容」或 LC 表示；陶瓷谐振器无统一国标画法（厂商符号各异），画出来反而不如晶振通用。留 P2 |
| 67 | 射频变压器 TRANSFORMER_RF | 可画 | S1 通过；`REGISTRY["TRANSFORMER_RF"]` | GB/T 4728.6 / 高频教材 |
| 68 | 石英晶振 XTAL | 可画 | S1 通过；`REGISTRY["XTAL"]` | GB/T 4728.6（晶片夹板） |
| 69 | 排针 HEADER | 可画 | S1 通过；`REGISTRY["HEADER"]` | GB/T 4728.8 / 接插件画法 |
| 70 | 测试点 TP | 可画 | S1 通过；`REGISTRY["TP"]` | GB/T 4728.8 / 教材测试点 |

## 8 个 P1 插槽的去向（逐条交代）

| 插槽 | 是否在本 70 类清单内 | 本轮处置 | 理由 |
|---|---|---|---|
| OTA 跨导运放 | 是（#39） | 不画（P2） | 本科模电只用理想运放/比较器；OTA 无统一教学符号，且与 U 三角易混 |
| RESONATOR 陶瓷谐振器 | 是（#66） | 不画（P2） | 厂商符号不统一；教学一律用 XTAL + 电容或 LC |
| OPTO 光耦 | 否 | 不画（P2） | 光电耦合器属隔离器件，本科电路/模电作业基本不画；需要时用 D_photo + LAMP 组合示意 |
| HALL 霍尔 | 否 | 不画（P2） | 传感器件，属测控课程，不在电子/电气/材力本科作业范围 |
| RELAY 继电器 | 否 | 不画（P2） | 强电控制器件，弱电作业不出现；且线圈+触点需两侧分别画 |
| MOTOR 直流电机 | 否 | 不画（P2） | 电机学课程符号，电力电子题用「M」方框即可，无需本表符号 |
| STEPPER 步进电机 | 否 | 不画（P2） | 同上，属电机/控制课程 |
| THERMISTOR 热敏电阻 | 否 | 不画（P2） | 属传感器，模电作业不出现；如需可用 R + 斜箭头近似（现由 R_pot 覆盖） |

结论：**70 类里 68 类可画（过 S1），2 类明确不画并给出理由**；8 个 P1 插槽全部有明确去向，无空白格、无"后续补"。
