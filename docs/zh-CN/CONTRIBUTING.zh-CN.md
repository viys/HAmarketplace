# 为 extensions 做贡献

[English](../../CONTRIBUTING.md) · 简体中文

请在同一次变更中包含扩展定义、设备引用和相关测试。

## 添加设备或匹配规则

1. 在 [`extensions/devices/catalog.yaml`](../../extensions/devices/catalog.yaml) 增加稳定设备 ID，并设置 `model` 与 `integrations`。
2. 核对 Home Assistant 中记录的设备标识。默认规则匹配制造商 `SONOFF`。ZHA 使用 `model`，Zigbee2MQTT 在 `mqtt` 集成下使用 `model_id`。例外情况按共享 schema 定义 `match_rules`。
3. 在设备的 `blueprints` 映射、`quirks` 或 `dashboard` 列表中引用已有扩展 ID。仅新增型号时可省略扩展引用。
4. 若影响用户兼容性，请在 PR 中说明受影响型号、集成与已验证前提。

单型号可写为 `model: TEST-A`，多型号可写为 `model: [TEST-A, TEST-B]`。仅将共用图片、集成和扩展的型号归到同一条目。Supported 每个条目展示一张产品卡片，支持按任一型号搜索。My Devices 保留每台实际设备的型号。

生成的 Catalog 和本地 ZIP 中，`devices[].model` 始终为非空字符串数组，型号不能重复。默认按型号和集成逐一生成匹配规则，每个产品最多 20 条。分组手写匹配规则时，每个平台都要覆盖组内全部型号。共用的 Quirk 必须注册所有 ZHA 型号。

### 可选产品图片

将不超过 1 MiB、尺寸不超过 2048 × 2048 像素的静态 PNG 放入 `extensions/devices/images/`。文件名主体使用小写字母、数字、下划线和连字符，以字母或数字开头。在 `extensions/devices/catalog.yaml` 中填写 `image: images/trv-zbl.png`。相同图片的多个型号共用一个路径。省略该字段时显示占位图。Hub 重启后仍按 URL 复用缓存，替换图片时请使用新文件名。

首批图片来自 Zigbee2MQTT 的 `https://www.zigbee2mqtt.io/images/devices/<MODEL>.png`，例如 [TRV-ZBL](https://www.zigbee2mqtt.io/images/devices/TRV-ZBL.png)。单通道水阀组共用取自 SWV-ZFE 的 `swv-zf.png`。请先核对型号再共用图片。

## 添加或更新 Blueprint

1. 将自动化 YAML 放在 [`extensions/blueprints/automation/sonoff/`](../../extensions/blueprints/automation/sonoff)。以不含 `.yaml` 的文件名作为 Blueprint ID。在 `blueprint.description` 里单独成段写一行 `version: X.Y.Z`，变更时更新版本。
2. 在 YAML 中描述角色与所需设备或实体，并声明最低 Home Assistant 版本。
3. 在每个设备的 `blueprints` 映射下填写蓝图 ID 和平台。例如 TP-WGZBA 填写 `trv_target_temperature_link_tp_wgzba: [zha, mqtt]`，TRV-ZBL 填写 `trv_target_temperature_link_tp_wgzba: [zha]`。根据实际自动化逻辑核实选择器警告。在 [`extensions/blueprints/tests/`](../../extensions/blueprints/tests) 添加或更新匹配的 `test_<filename>.py`，覆盖支持的集成、输入校验，以及变更涉及的状态流转或时序。

正式发布把每个蓝图放到一个固定的 Pages 地址，地址中不包含版本号。Home Assistant 更新时会再次获取已保存的地址。同版本修改会保留生产站原 YAML 文件。

## 注册或更新 ZHA Quirk

1. 在 [`extensions/quirks/catalog.yaml`](../../extensions/quirks/catalog.yaml) 设置 `repository`、`file`、完整 40 位 `commit` 与 SemVer `version`。用 `pr` 或 `branch` 标明提交来源。
2. 将 ID 加入适用设备的 `quirks` 列表。确认上游脚本为所有引用设备明确注册了 ZHA 制造商与型号。
3. 更新来源时记录上游变更，并在已发布脚本变化时提高 `version`。正式发布把脚本放在 `quirks/<id>/quirk.py`，版本号留在目录中。同版本修改会保留生产站原文件。本地生成写入上游固定提交的下载 URL，并且不访问 GitHub。

## 添加或更新 Dashboard 卡片

| 来源 | 注册方式 |
| --- | --- |
| SONOFF 官方卡片 | 将 JS 放在 [`extensions/dashboard/sonoff/`](../../extensions/dashboard/sonoff)。在 [`extensions/dashboard/catalog.yaml`](../../extensions/dashboard/catalog.yaml) 的 `sonoff` 下添加元数据、SemVer `version` 与 `integrations`。 |
| 第三方卡片 | 在 `extensions/dashboard/catalog.yaml` 的 `upstream` 下添加 `repository`、标题、作者、许可与 `integrations`。上游须发布带 JS 资源的稳定 GitHub Release。默认资源名为 `<id>.js`，不同则设置 `asset`。 |

将卡片 ID 加入设备的 `dashboard` 列表，并用卡片的 `integrations` 声明支持的集成。第三方卡片要核对许可、Release 资源和实体要求。无法访问 GitHub 时，离线生成保留卡片条目，下载地址留空。第三方卡片仍使用各自的 GitHub Release 地址。

正式发布把 SONOFF 官方模块放到固定的 `dashboard/sonoff/<file>.js` 地址。模块变化时提高目录里的 `version`。同版本修改会保留生产站原文件。每个 SONOFF 官方模块都要在 [`extensions/dashboard/tests/`](../../extensions/dashboard/tests) 保留一个专用的 `<stem>.test.mjs`。公共检查放在 `extensions/dashboard/tests/common/`。Dashboard 测试会查找每个目录卡片和专用测试对应的模块；模块或专用测试缺少、多余时失败。

## 提交前校验

在仓库根目录运行：

```sh
python -m pip install -r config/testing/requirements.txt
python -m tools.blueprints.run_coverage
npm ci --prefix extensions/dashboard
node tools/dashboard/run_coverage.mjs
python -B -m unittest discover -s tools/catalog/tests
```
