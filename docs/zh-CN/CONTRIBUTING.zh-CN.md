# 为 extensions 做贡献

[English](../../CONTRIBUTING.md) · 简体中文

请在同一次变更中包含扩展定义、设备引用和相关测试。

## 添加设备或匹配规则

1. 新增 [`extensions/devices/<device-id>.yaml`](../../extensions/devices)，并设置 `model` 与 `integrations`。去掉 `.yaml` 的文件名就是设备 ID。
2. 核对 Home Assistant 中记录的设备标识。默认规则匹配制造商 `SONOFF`。ZHA 使用 `model`，Zigbee2MQTT 在 `mqtt` 集成下使用 `model_id`。例外情况按共享 schema 定义 `match_rules`。
3. 在 `blueprints` 中填写蓝图绑定，在 `quirks` 中填写一份 Quirk 来源，在 `dashboard` 中填写卡片绑定。仅新增型号时可省略这些字段。
4. 若影响用户兼容性，请在 PR 中说明受影响型号、集成与已验证前提。

单型号可写为 `model: TEST-A`，多型号可写为 `model: [TEST-A, TEST-B]`。仅将共用图片、集成和扩展的型号归到同一条目。支持的设备每个条目展示一张产品卡片，支持按任一型号搜索。产品标题使用其中一个型号，详情可列出其余型号。我的设备保留每台实际设备的型号。

生成的 Catalog 和本地 ZIP 中，`devices[].model` 始终为非空字符串数组，型号不能重复。默认按型号和集成逐一生成匹配规则，每个产品最多 20 条。分组手写匹配规则时，每个平台都要覆盖组内全部型号。共用的 Quirk 必须注册所有 ZHA 型号。

### 可选产品图片

将不超过 1 MiB、尺寸不超过 2048 × 2048 像素的静态 PNG 放入 `extensions/devices/images/`。文件名主体使用小写字母、数字、下划线和连字符，以字母或数字开头。在设备文件中填写 `image: images/trv-zbl.png`。相同图片的多个型号共用一个路径。省略该字段时显示占位图。面板在浏览器页面重新加载前保留已解码的图片，替换图片时请使用新文件名。

首批图片来自 Zigbee2MQTT 的 `https://www.zigbee2mqtt.io/images/devices/<MODEL>.png`，例如 [TRV-ZBL](https://www.zigbee2mqtt.io/images/devices/TRV-ZBL.png)。单通道水阀组共用取自 SWV-ZFE 的 `swv-zf.png`。请先核对型号再共用图片。

## 添加或更新 Blueprint

1. 将自动化 YAML 放在 [`extensions/blueprints/automation/sonoff/`](../../extensions/blueprints/automation/sonoff)。以不含 `.yaml` 的文件名作为 Blueprint ID。在 `blueprint.description` 里单独成段写一行 `version: X.Y.Z`，变更时更新版本。
2. 在 YAML 中描述角色与所需设备或实体，并声明最低 Home Assistant 版本。
3. 在每个设备的 `blueprints` 映射下填写蓝图 ID 和平台。例如 TP-WGZBA 填写 `trv_target_temperature_link_tp_wgzba: [zha, mqtt]`，TRV-ZBL 填写 `trv_target_temperature_link_tp_wgzba: [zha]`。根据实际自动化逻辑核实选择器警告。在 [`extensions/blueprints/tests/`](../../extensions/blueprints/tests) 添加或更新匹配的 `test_<filename>.py`，覆盖支持的集成、输入校验，以及变更涉及的状态流转或时序。

Hub 打包会把每个蓝图放进随包 extensions ZIP。Hub 把该 YAML 发布到实例的 `/local/sonoff_device_hub/blueprints/<id>.yaml` 地址。Home Assistant 更新时会再次获取已保存的 `/local/` 地址。YAML 逻辑变化时提高蓝图版本。

## 注册或更新 ZHA Quirk

1. 在设备文件的 `quirks` 映射中设置 `repository`、`file`、完整 40 位 `commit` 与 SemVer `version`。用 `pr` 或 `branch` 标明提交来源。Quirk ID 默认为 `<device-id>-quirk`；不同时设置 `id`，例如 `swv1c-quirk`。
2. 确认上游脚本为所有引用设备明确注册了 ZHA 制造商与型号。两台设备共用一个 Quirk 时，重复同一份来源和 ID。
3. 更新来源时记录上游变更，并在已发布脚本变化时提高 `version`。Hub 打包会把脚本放进 `quirks/<id>/quirk.py`，版本号留在目录中。打包会把固定提交的脚本写入 ZIP。Hub 安装这份打包脚本。

## 添加或更新 Dashboard 卡片

| 来源 | 注册方式 |
| --- | --- |
| SONOFF 官方卡片 | 将 JS 放在 [`extensions/dashboard/sonoff/`](../../extensions/dashboard/sonoff)。在文件开头的一个 `/** … */` 块中填写 `@name` 和 `@version`。`@description` 可选。在每台适用设备上写成 `dashboard: { <id>: [平台] }`。 |

Dashboard 只收录 SONOFF 官方模块。本地卡片的平台列表不能为空，且必须属于该设备平台。同一张本地卡片出现在两台设备上时，平台列表必须一致。Hub 会拒绝 Dashboard 下载路径不是打包模块的目录。

Hub 打包把 SONOFF 官方模块放进随包 ZIP 的 `dashboard/sonoff/<file>.js`。模块变化时提高 `@version`。每个 SONOFF 官方模块都要在 [`extensions/dashboard/tests/`](../../extensions/dashboard/tests) 保留一个专用的 `<stem>.test.mjs`。公共检查放在 `extensions/dashboard/tests/common/`。Dashboard 测试会查找每个本地模块和专用测试对应的模块；模块或专用测试缺少、多余时失败。

## 提交前校验

在仓库根目录运行：

```sh
python -m pip install -r config/testing/requirements.txt
python -m tools.blueprints.run_coverage
npm ci --prefix extensions/dashboard
node tools/dashboard/run_coverage.mjs
python -B -m unittest discover -s tools/catalog/tests
python -B -m unittest discover -s tools/pr_bot/tests -t .
```

GitHub 拉取请求在允许打包时还会发布可下载的 Local ZIP。参见[开发指南](development.zh-CN.md#github-开发与拉取请求)。
