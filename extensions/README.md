# extensions/

扩展内核目录（extension API v1）。

- `builtin.json`：内置学科/画图内核清单（核心兼容层，不是第三方扩展入口）。
- 子目录中的 `extension.json` 会被自动发现：
  - `kind: "subject"`：新增学科计算内核，自动接入 `mech_analyze` 的 `<namespace>:<op>` 路由；
  - `kind: "drawing"`：新增画图能力（figure preset / series、schematic engine 或独立顶层工具）。
- `_templates/` 是复制用模板（以下划线开头，不会被加载）。

第三方扩展也可以放在任意目录，通过环境变量 `DSH_MECH_EXTENSIONS` 指定
（多个目录用系统路径分隔符连接：Windows 用 `;`，Linux/macOS 用 `:`）。

完整字段、CLI 契约与示例见 [`docs/extension-api-v1.md`](../docs/extension-api-v1.md)。

> 安全边界：扩展入口是可执行的本地 Python 代码，等价于安装本地插件；只加载可信来源。
