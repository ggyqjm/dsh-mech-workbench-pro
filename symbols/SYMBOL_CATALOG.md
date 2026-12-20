# schc v3 SymbolSpec 符号库目录

- 生成器：`scripts/schc/symbols/generate.py`（canonical 单一真源）
- 库文件：`symbols/<kind>.json`
- 类数：**200**

## class 分布

| class | 数量 |
| --- | --- |
| amplifier | 16 |
| block | 9 |
| connector | 15 |
| diode | 18 |
| logic | 45 |
| passive | 42 |
| power | 9 |
| source | 12 |
| transducer | 14 |
| transistor | 20 |

## canonical 锚点类（anchor_frame=circuitikz）

| kind | pins |
| --- | --- |
| U | in1(left), in2(left), out(right) |
| AND | in1(left), in2(left), out(right) |
| BUFFER | in(left), out(right) |
| NAND | in1(left), in2(left), out(right) |
| NOR | in1(left), in2(left), out(right) |
| NOT | in(left), out(right) |
| OR | in1(left), in2(left), out(right) |
| SCHMITT | in(left), out(right) |
| TRI | in(left), en(down), out(right) |
| XNOR | in1(left), in2(left), out(right) |
| XOR | in1(left), in2(left), out(right) |
| PHOTOTRANSISTOR | B(left), C(up), E(down) |
| J_njfet | G(left), D(up), S(down) |
| J_pjfet | G(left), D(down), S(up) |
| M_nmos | G(left), D(up), S(down) |
| M_nmos_d | G(left), D(up), S(down) |
| M_pmos | G(left), D(down), S(up) |
| M_pmos_d | G(left), D(down), S(up) |
| Q_npn | B(left), C(up), E(down) |
| Q_photo | B(left), C(up), E(down) |
| Q_pnp | B(left), C(down), E(up) |

> 说明：Q/M/U 的 pins 来自 `scripts/symbols_anchors.json` 实测锚点；
> J_njfet/J_pjfet 是 v1.17 国标自绘字形（G=(-0.70, 0)），
> circuitikz `njfet/pjfet` 默认字形的 G 偏移（±0.1925）不采用。


## 门皮肤变体

| kind | variants |
| --- | --- |
| AND | ansi, iec |
| BUFFER | ansi, iec |
| NAND | ansi, iec |
| NOR | ansi, iec |
| NOT | ansi, iec |
| OR | ansi, iec |
| SCHMITT | ansi, iec |
| TRI | ansi, iec |
| XNOR | ansi, iec |
| XOR | ansi, iec |

## 动态引脚

| kind | template | names_from |
| --- | --- | --- |
| Block | block | params.pins |
| IC | ic | params.pins |
| MIXER_RING | mixer_ring | params.ports |
| HEADER | header | params.pins |
| R_array | r_array | params.pins |

## 全量清单

| kind | class | pins | variants | dynamic | description |
| --- | --- | --- | --- | --- | --- |
| AGC | amplifier | in(left), ctrl(left), out(right), gnd(down) | - | - | 自动增益控制 |
| CMP | amplifier | in1(left), in2(left), out(right) | - | - | 比较器｜GB/T 4728.13（比较器） |
| Diff | amplifier | in1(left), in2(left), out(right) | - | - | 差分放大器｜GB/T 4728.13（差分放大器） |
| FILTER | amplifier | 1(left), 2(right) | - | - | 有源滤波单元｜GB/T 4728.13（滤波单元） |
| INA | amplifier | inp(left), inn(left), out(right), ref(down) | - | - | 仪表放大器 |
| LOGAMP | amplifier | in(left), out(right) | - | - | 对数放大器 |
| MIXER | amplifier | rf(left), lo(up), if(right) | - | - | 混频器 |
| MULT | amplifier | in1(left), in2(left), out(right) | - | - | 模拟乘法器｜GB/T 4728.13（乘法器） |
| OTA | amplifier | inp(left), inn(left), out(right), iabc(down) | - | - | 跨导运算放大器｜GB/T 4728.13（跨导放大器） |
| PEAK_DET | amplifier | in(left), out(right), gnd(down) | - | - | 峰值检波器 |
| PLL | amplifier | ref(left), fb(left), out(right), vtune(up) | - | - | 锁相环 |
| SAMPLE_HOLD | amplifier | in(left), clk(left), out(right), gnd(down) | - | - | 采样保持器 |
| TIMER555 | amplifier | trig(left), thr(left), reset(left), ctrl(left), out(right), disch(right), vcc(right), gnd(right) | - | - | 555 定时器 |
| U | amplifier | in1(left), in2(left), out(right) | - | - | 运算放大器 |
| VCO | amplifier | vin(left), out(right), vcc(up), gnd(down) | - | - | 压控振荡器 |
| VGA | amplifier | inp(left), inn(left), out(right) | - | - | 可变增益放大器 |
| ADC | block | in(left), clk(down), out(right), ref(up) | - | - | 模数转换器 |
| Block | block | in(left), out(right) | - | block | 功能块｜GB/T 4728.13（方框单元） |
| Bus | block | 1(left), 2(right) | - | - | 总线｜GB/T 4728.3（总线） |
| DAC | block | in(left), clk(down), out(right), ref(up) | - | - | 数模转换器 |
| FPGA | block | vcc(up), gnd(down), clk(left), din(left), dout(right), io0(right), io1(right), io2(right), cfg(left), done(right) | - | - | 现场可编程门阵列 |
| IC | block | in(left), out(right), gnd(down) | - | ic | 集成电路框｜GB/T 4728.13（集成电路框） |
| MCU | block | vdd(up), gnd(down), reset(left), xtal(left), rxd(left), txd(right), p0(right), p1(right) | - | - | 微控制器 |
| MIXER_RING | block | rf(left), lo(left), if(right) | - | mixer_ring | 环形混频器｜教材高频章节（环形混频器） |
| Sum | block | in1(left), in2(down), out(right) | - | - | 求和点｜GB/T 4728.13（求和点） |
| BANANA | connector | 1(left) | - | - | 香蕉插头 |
| BNC | connector | 1(left), 2(down) | - | - | BNC 同轴连接器 |
| CONN_2P | connector | 1(left), 2(right) | - | - | 两芯连接器 |
| CONN_4P | connector | 1(left), 2(left), 3(right), 4(right) | - | - | 四芯连接器 |
| CONN_8P | connector | p1(down), p2(down), p3(down), p4(down), p5(down), p6(down), p7(down), p8(down) | - | - | 八芯连接器 |
| CROC_CLIP | connector | 1(left) | - | - | 鳄鱼夹 |
| HEADER | connector | p1(down), p2(down), p3(down), p4(down) | - | header | 排针｜GB/T 4728.13（连接器件） |
| HEADER_2X | connector | p1(down), p2(down), p3(down), p4(down), p5(down), p6(down), p7(down), p8(down) | - | - | 双排排针 |
| IC_SOCKET | connector | p1(down), p2(down), p3(down), p4(down), p5(down), p6(down), p7(down), p8(down) | - | - | IC 插座 |
| NC | connector | 1(left) | - | - | 不连接(NC)｜GB/T 4728.2（不连接限定符号） |
| Probe | connector | 1(left) | - | - | 探针｜GB/T 4728.9（探针/测试探针） |
| SMA | connector | 1(left), 2(down) | - | - | SMA 同轴连接器 |
| TEST_LOOP | connector | 1(down) | - | - | 测试环 |
| TP | connector | 1(left) | - | - | 测试点｜GB/T 4728.9（测试点） |
| port | connector | 1(right) | - | - | 端口｜GB/T 4728.13（端口标记） |
| D | diode | 1(left), 2(right) | - | - | 二极管｜GB/T 4728.5（半导体二极管一般符号） |
| DIAC | diode | 1(left), 2(right) | - | - | 双向触发二极管｜GB/T 4728.5（双向触发二极管） |
| D_array | diode | a1(left), a2(left), a3(left), a4(left), k1(right), k2(right), k3(right), k4(right) | - | - | 二极管阵列 |
| D_avalanche | diode | 1(left), 2(right) | - | - | 雪崩二极管 |
| D_bridge | diode | ac1(left), ac2(left), vp(right), vm(right) | - | - | 桥式整流器 |
| D_current_reg | diode | 1(left), 2(right) | - | - | 恒流二极管 |
| D_fast | diode | 1(left), 2(right) | - | - | 快恢复二极管 |
| D_laser | diode | 1(left), 2(right) | - | - | 激光二极管 |
| D_led | diode | 1(left), 2(right) | - | - | 发光二极管｜GB/T 4728.5（发光二极管） |
| D_led_bi | diode | 1(left), 2(right) | - | - | 双色发光二极管 |
| D_photo | diode | 1(left), 2(right) | - | - | 光电二极管｜GB/T 4728.5（光电二极管） |
| D_photovoltaic | diode | 1(left), 2(right) | - | - | 光伏电池 |
| D_pin | diode | 1(left), 2(right) | - | - | PIN 二极管 |
| D_schottky | diode | 1(left), 2(right) | - | - | 肖特基二极管｜GB/T 4728.5（肖特基二极管） |
| D_tunnel | diode | 1(left), 2(right) | - | - | 隧道二极管 |
| D_tvs | diode | 1(left), 2(right) | - | - | 双向稳压(TVS)｜GB/T 4728.5（双向击穿二极管/TVS） |
| D_var | diode | 1(left), 2(right) | - | - | 变容二极管｜GB/T 4728.5（变容二极管） |
| D_zener | diode | 1(left), 2(right) | - | - | 稳压二极管｜GB/T 4728.5（稳压二极管） |
| ADD4 | logic | a0(left), a1(left), a2(left), a3(left), b0(left), b1(left), b2(left), b3(left), cin(down), cout(down), s0(right), s1(right), s2(right), s3(right) | - | - | 四位加法器 |
| AND | logic | in1(left), in2(left), out(right) | ansi, iec | - | 与门 |
| AND3 | logic | in1(left), in2(left), in3(left), out(right) | - | - | 三输入与门 |
| AOI | logic | in1(left), in2(left), in3(left), in4(left), out(right) | - | - | 与或非门 |
| BUFFER | logic | in(left), out(right) | ansi, iec | - | 缓冲器 |
| BUS_XCVR | logic | a0(left), a1(left), a2(left), a3(left), b0(right), b1(right), b2(right), b3(right), dir(down), oe(down) | - | - | 总线收发器 |
| CLK_DIV | logic | clk(left), q(right), rst(down) | - | - | 二分频器 |
| COUNTER | logic | clk(left), clr(left), q0(right), q1(right), q2(right), q3(right) | - | - | 计数器｜GB/T 4728.12（计数器 CTR） |
| DEC | logic | a0(left), a1(left), a2(left), y0(right), y1(right), y2(right), y3(right) | - | - | 译码器｜阎石《数字电子技术基础》译码器 |
| DECODER_3_8 | logic | a0(left), a1(left), a2(left), y0(right), y1(right), y2(right), y3(right), y4(right), y5(right), y6(right), y7(right) | - | - | 三线八线译码器 |
| DEMUX | logic | y0(right), y1(right), y2(right), y3(right), y4(right), y5(right), y6(right), y7(right), s0(down), s1(down), s2(down), x(left) | - | - | 解复用器 |
| DFF | logic | d(left), clk(left), q(right), qn(right) | - | - | D 触发器｜GB/T 4728.12（边沿触发 D） |
| DFF_EN | logic | d(left), en(left), clk(left), q(right), qn(right) | - | - | 带使能 D 触发器 |
| DFF_NEG | logic | d(left), clk(left), q(right), qn(right) | - | - | 下降沿 D 触发器 |
| DLatch | logic | d(left), en(left), q(right), qn(right) | - | - | D 锁存器｜阎石《数字电子技术基础》锁存器 |
| ENC | logic | i0(left), i1(left), i2(left), i3(left), y0(right), y1(right) | - | - | 编码器｜阎石《数字电子技术基础》编码器 |
| ENCODER_8_3 | logic | i0(left), i1(left), i2(left), i3(left), i4(left), i5(left), i6(left), i7(left), y0(right), y1(right), y2(right) | - | - | 八线三线编码器 |
| FA | logic | a(left), b(left), cin(left), s(right), cout(right) | - | - | 全加器｜阎石《数字电子技术基础》全加器 |
| HA | logic | a(left), b(left), s(right), cout(right) | - | - | 半加器｜阎石《数字电子技术基础》半加器 |
| JKFF | logic | j(left), k(left), clk(left), q(right), qn(right) | - | - | JK 触发器｜阎石《数字电子技术基础》JK 触发器 |
| JKFF_NEG | logic | j(left), k(left), clk(left), q(right), qn(right) | - | - | 下降沿 JK 触发器 |
| LEVEL_SHIFTER | logic | in(left), out(right), vcca(up), vccb(down) | - | - | 电平转换器 |
| MEM | logic | addr(left), we(left), din(right), dout(right) | - | - | 存储器｜GB/T 4728.12（存储器一般符号） |
| MUX | logic | d0(left), d1(left), d2(left), d3(left), s0(down), s1(down), y(right) | - | - | 多路选择器｜GB/T 4728.12（多路选择器） |
| MUX8 | logic | d0(left), d1(left), d2(left), d3(left), d4(left), d5(left), d6(left), d7(left), s0(down), s1(down), s2(down), y(right) | - | - | 八选一多路器 |
| NAND | logic | in1(left), in2(left), out(right) | ansi, iec | - | 与非门 |
| NAND3 | logic | in1(left), in2(left), in3(left), out(right) | - | - | 三输入与非门 |
| NOR | logic | in1(left), in2(left), out(right) | ansi, iec | - | 或非门 |
| NOR3 | logic | in1(left), in2(left), in3(left), out(right) | - | - | 三输入或非门 |
| NOT | logic | in(left), out(right) | ansi, iec | - | 非门 |
| OAI | logic | in1(left), in2(left), in3(left), in4(left), out(right) | - | - | 或与非门 |
| OR | logic | in1(left), in2(left), out(right) | ansi, iec | - | 或门 |
| OR3 | logic | in1(left), in2(left), in3(left), out(right) | - | - | 三输入或门 |
| RAM | logic | addr(left), we(left), din(right), dout(right) | - | - | 存储器(SRAM)｜GB/T 4728.12（存储器 RAM） |
| RS | logic | s(left), r(left), q(right), qn(right) | - | - | RS 锁存器｜阎石《数字电子技术基础》基本 RS 锁存 |
| SCHMITT | logic | in(left), out(right) | ansi, iec | - | 施密特触发器 |
| SHIFT_REG | logic | din(left), clk(left), clr(left), q0(right), q1(right), q2(right), q3(right) | - | - | 四位移位寄存器 |
| SRG | logic | ser(left), clk(left), clr(left), qa(right), qb(right) | - | - | 移位寄存器｜GB/T 4728.12（移位寄存器 SRG） |
| TFF | logic | t(left), clk(left), q(right), qn(right) | - | - | T 触发器｜阎石《数字电子技术基础》T 触发器 |
| TFF_NEG | logic | t(left), clk(left), q(right), qn(right) | - | - | 下降沿 T 触发器 |
| TG | logic | 1(left), 2(right) | - | - | 传输门｜阎石《数字电子技术基础》传输门 |
| TRI | logic | in(left), en(down), out(right) | ansi, iec | - | 三态缓冲 |
| XNOR | logic | in1(left), in2(left), out(right) | ansi, iec | - | 同或门 |
| XOR | logic | in1(left), in2(left), out(right) | ansi, iec | - | 异或门 |
| XOR3 | logic | in1(left), in2(left), in3(left), out(right) | - | - | 三输入异或门 |
| ATTENUATOR | passive | 1(left), 2(right) | - | - | 衰减器｜GB/T 4728.10（衰减器） |
| C | passive | 1(left), 2(right) | - | - | 电容｜GB/T 4728.4（电容器一般符号） |
| C_pol | passive | 1(left), 2(right) | - | - | 电解电容｜GB/T 4728.4（极性电容器） |
| C_super | passive | 1(left), 2(right) | - | - | 超级电容 |
| C_trim | passive | 1(left), 2(right) | - | - | 微调电容 |
| C_var | passive | 1(left), 2(right) | - | - | 可变电容 |
| DELAY_LINE | passive | 1(left), 2(right) | - | - | 延迟线｜GB/T 4728.10（延迟线） |
| FERRITE_BEAD | passive | 1(left), 2(right) | - | - | 磁珠 |
| FUSE | passive | 1(left), 2(right) | - | - | 熔断器｜GB/T 4728.7（熔断器） |
| FUSE_PTC | passive | 1(left), 2(right) | - | - | 自恢复保险丝 |
| JACK | passive | 1(left), 2(right) | - | - | 耳机插座 |
| JUMP | passive | 1(left), 2(right) | - | - | 短路跳线｜GB/T 4728.13（跳线/短接） |
| L | passive | 1(left), 2(right) | - | - | 电感｜GB/T 4728.4（电感器） |
| LAMP | passive | 1(left), 2(right) | - | - | 灯｜GB/T 4728.8（灯一般符号） |
| L_core | passive | 1(left), 2(right) | - | - | 铁芯电感｜GB/T 4728.4（带磁芯电感器） |
| L_coupled | passive | p1(left), p2(left), s1(right), s2(right) | - | - | 耦合电感 |
| L_var | passive | 1(left), 2(right) | - | - | 可调电感｜GB/T 4728.4（可变电感器） |
| OSCILLATOR | passive | en(left), vcc(up), gnd(down), out(right) | - | - | 振荡器 |
| PHOTORESISTOR | passive | 1(left), 2(right) | - | - | 光敏电阻｜GB/T 4728.5（光敏电阻器） |
| PLUG | passive | 1(left), 2(right) | - | - | 插头 |
| R | passive | 1(left), 2(right) | - | - | 电阻｜GB/T 4728.4（电阻器一般符号） |
| RESONATOR | passive | 1(left), 2(right) | - | - | 陶瓷谐振器｜GB/T 4728.4（陶瓷谐振器） |
| RES_LC | passive | 1(left), 2(right) | - | - | LC 谐振器｜教材高频章节（LC 谐振回路） |
| RJ45 | passive | p1(down), p2(down), p3(down), p4(down), p5(down), p6(down), p7(down), p8(down) | - | - | 网口 |
| R_array | passive | a1(left), a2(left), a3(left), a4(left), b1(right), b2(right), b3(right), b4(right) | - | r_array | 排阻｜GB/T 4728.4（电阻阵列） |
| R_pot | passive | 1(left), 2(right) | - | - | 电位器｜GB/T 4728.4（电位器） |
| R_shunt | passive | 1(left), 2(right) | - | - | 分流电阻 |
| R_var | passive | 1(left), 2(right) | - | - | 可变电阻 |
| SAW | passive | 1(left), 2(right) | - | - | 声表面波滤波器｜GB/T 4728.10（声表面波滤波器） |
| SPARK_GAP | passive | 1(left), 2(right) | - | - | 放电间隙｜GB/T 4728.7（放电间隙） |
| SW | passive | 1(left), 2(right) | - | - | 开关｜GB/T 4728.7（开关一般符号） |
| SW_DPDT | passive | 1(left), 2(right), 3(right), 4(left), 5(right), 6(right) | - | - | 双刀双掷开关 |
| SW_DPST | passive | 1(left), 2(right), 3(left), 4(right) | - | - | 双刀单掷开关 |
| SW_REED | passive | 1(left), 2(right) | - | - | 干簧管 |
| SW_SPDT | passive | 1(left), 2(right), 3(right) | - | - | 单刀双掷开关 |
| SW_push | passive | 1(left), 2(right) | - | - | 按钮开关｜GB/T 4728.7（按钮开关） |
| TERMINAL | passive | 1(left), 2(right) | - | - | 接线端子 |
| THERMISTOR | passive | 1(left), 2(right) | - | - | 热敏电阻｜GB/T 4728.4（热敏电阻器） |
| USB_CONN | passive | vbus(left), dm(left), dp(right), gnd(right) | - | - | USB 连接器 |
| VARISTOR | passive | 1(left), 2(right) | - | - | 压敏电阻 |
| XTAL | passive | 1(left), 2(right) | - | - | 石英晶体｜GB/T 4728.4（晶体谐振器） |
| XTAL_4P | passive | 1(left), 2(left), 3(right), 4(right) | - | - | 四脚晶振 |
| AGND | power | 1(up) | - | - | 模拟地 |
| DGND | power | 1(up) | - | - | 数字地 |
| EARTH | power | 1(up) | - | - | 保护地 |
| Rail | power | 1(down) | - | - | 电源轨标记｜GB/T 4728.3（电源标记） |
| VCC | power | 1(up) | - | - | 正电源 VCC |
| VDD | power | 1(up) | - | - | 正电源 VDD |
| VEE | power | 1(up) | - | - | 负电源 VEE |
| VSS | power | 1(up) | - | - | 负电源 VSS |
| ground | power | 1(up) | - | - | 接地｜GB/T 4728.2（地/机壳一般符号） |
| BATTERY | source | 1(left), 2(right) | - | - | 电池组｜GB/T 4728.3（电池组） |
| E | source | out1(up), out2(down), ctrl1(left), ctrl2(right) | - | - | 受控电压源(压控 VCVS)｜GB/T 4728.3（受控电压源·压控） |
| F | source | out1(up), out2(down), ctrl1(left), ctrl2(right) | - | - | 受控电流源(流控 CCCS)｜GB/T 4728.3（受控电流源·流控） |
| G | source | 1(left), 2(right) | - | - | 受控电流源(压控 VCCS)｜GB/T 4728.3（受控电流源·压控） |
| H | source | out1(up), out2(down), ctrl1(left), ctrl2(right) | - | - | 受控电压源(流控 CCVS)｜GB/T 4728.3（受控电压源·流控） |
| I | source | 1(left), 2(right) | - | - | 直流电流源｜GB/T 4728.3（理想电流源） |
| IAC | source | 1(left), 2(right) | - | - | 交流电流源 |
| V | source | 1(left), 2(right) | - | - | 直流电压源｜GB/T 4728.3（理想电压源） |
| VAC | source | 1(left), 2(right) | - | - | 交流电压源｜GB/T 4728.3（交流电压源） |
| VREF | source | 1(left), 2(right) | - | - | 电压基准｜GB/T 4728.13（电压基准） |
| V_NOISE | source | 1(left), 2(right) | - | - | 噪声电压源 |
| V_PULSE | source | 1(left), 2(right) | - | - | 脉冲电压源 |
| BUZZER | transducer | 1(left), 2(right) | - | - | 蜂鸣器 |
| HALL | transducer | vcc(left), gnd(left), out+(right), out-(right) | - | - | 霍尔元件｜GB/T 4728.6（霍尔元件） |
| MIC | transducer | 1(left), 2(right) | - | - | 传声器｜GB/T 4728.10（传声器） |
| MOTOR | transducer | +(left), -(right) | - | - | 直流电动机｜GB/T 4728.6（旋转电动机） |
| OPTO | transducer | A(left), K(left), C(right), E(right) | - | - | 光耦合器｜GB/T 4728.5（光耦合器） |
| PHOTOTRANSISTOR | transducer | B(left), C(up), E(down) | - | - | 光电晶体管（受光箭头） |
| RELAY | transducer | coil+(left), coil-(left), com(right), no(right), nc(right) | - | - | 继电器｜GB/T 4728.7（继电器） |
| SOLAR_CELL | transducer | 1(left), 2(right) | - | - | 太阳能电池 |
| SPEAKER | transducer | 1(left), 2(right) | - | - | 扬声器｜GB/T 4728.10（扬声器） |
| STEPPER | transducer | a(left), a'(left), b(right), b'(right) | - | - | 步进电动机｜GB/T 4728.6（步进电动机） |
| STRAIN_GAUGE | transducer | 1(left), 2(right) | - | - | 应变片 |
| THERMOCOUPLE | transducer | 1(left), 2(right) | - | - | 热电偶｜GB/T 4728.6（热电偶） |
| TRANSFORMER | transducer | p1(left), p2(left), s1(right), s2(right) | - | - | 铁芯变压器｜GB/T 4728.6（铁芯变压器） |
| TRANSFORMER_RF | transducer | p1(left), p2(left), s1(right), s2(right) | - | - | 空心变压器/耦合线圈｜GB/T 4728.6（耦合线圈/空心变压器） |
| IGBT | transistor | G(left), C(up), E(down) | - | - | IGBT｜GB/T 4728.5（绝缘栅双极晶体管） |
| J_njfet | transistor | G(left), D(up), S(down) | - | - | 结型场效应管 N |
| J_pjfet | transistor | G(left), D(down), S(up) | - | - | 结型场效应管 P |
| M_dual_n | transistor | g1(left), g2(left), d1(right), d2(right), s1(down), s2(down) | - | - | 双 N 沟道 MOSFET |
| M_dual_p | transistor | g1(left), g2(left), d1(right), d2(right), s1(down), s2(down) | - | - | 双 P 沟道 MOSFET |
| M_gan | transistor | G(left), D(up), S(down) | - | - | GaN HEMT |
| M_nmos | transistor | G(left), D(up), S(down) | - | - | NMOS(增强) |
| M_nmos_d | transistor | G(left), D(up), S(down) | - | - | NMOS(耗尽) |
| M_pmos | transistor | G(left), D(down), S(up) | - | - | PMOS(增强) |
| M_pmos_d | transistor | G(left), D(down), S(up) | - | - | PMOS(耗尽) |
| PUT | transistor | A(left), B2(up), B1(down), G(right) | - | - | 可编程单结晶体管 |
| Q_darlington | transistor | B(left), C(up), E(down) | - | - | 达林顿晶体管（NPN 复合） |
| Q_npn | transistor | B(left), C(up), E(down) | - | - | 三极管 npn |
| Q_npn_array | transistor | b1(left), b2(left), c1(right), c2(right), e1(down), e2(down) | - | - | 双 NPN 晶体管 |
| Q_photo | transistor | B(left), C(up), E(down) | - | - | 光电三极管 |
| Q_pnp | transistor | B(left), C(down), E(up) | - | - | 三极管 pnp |
| Q_pnp_array | transistor | b1(left), b2(left), c1(right), c2(right), e1(down), e2(down) | - | - | 双 PNP 晶体管 |
| SCR | transistor | G(left), A(up), K(down) | - | - | 晶闸管｜GB/T 4728.5（晶闸管） |
| TRIAC | transistor | G(left), MT1(up), MT2(down) | - | - | 双向晶闸管｜GB/T 4728.5（双向晶闸管） |
| UJT | transistor | A(left), B2(up), B1(down) | - | - | 单结晶体管 |
