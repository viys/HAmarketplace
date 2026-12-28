# Sonoff Device Hub

[English](../../README.md) · 简体中文

Sonoff Device Hub 是一个 Home Assistant 集成，帮助你为通过 ZHA 或 Zigbee2MQTT 接入的 SONOFF 设备查找适用的自动化蓝图、ZHA Quirk 和 Dashboard 卡片。面板和配置流程跟随当前用户的 Home Assistant 语言，支持英语、德语、意大利语、法语、西班牙语、巴西葡萄牙语和简体中文。在 **我的设备** 查看已匹配的本地设备，在 **支持的设备** 浏览当前目录中的型号。

**我的设备** 按当前设备的接入平台筛选蓝图。**支持的设备** 列出该型号的全部蓝图，并标注 ZHA 或 Z2M（Zigbee2MQTT）。Hub 不检查其他联动设备是否已配对，具体要求请查看蓝图说明。

## 使用要求

- Home Assistant **2026.11.0** 或更新版本，最低版本见 [`hacs.json`](../../hacs.json)。
- 使用 Home Assistant 管理员账户打开和管理 Hub。
- 请先通过 ZHA 或 Zigbee2MQTT 将设备接入 Home Assistant。当前目录中至少有一项扩展匹配设备的型号和接入方式时，设备才会出现在 **我的设备**。

## 通过 Marketplace 安装

[![在 Home Assistant 中打开 Sonoff Device Hub](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=viys&repository=HAmarketplace&category=integration)

点击上方按钮，在你的 Home Assistant 中打开 Hub 的 Marketplace 页面。按提示添加仓库后，从第 3 步继续安装。手动添加仓库时，从第 1 步开始。

1. 在 Home Assistant 中打开 **设置 → Marketplace**，选择 **Add from link**。如果系统提示连接 GitHub 账号，按提示完成授权。
2. 在 **Add from a GitHub link** 对话框中粘贴 [Sonoff Device Hub 仓库链接](https://github.com/viys/HAmarketplace)，点击 **Add**。
3. 在 Marketplace 中打开 **Sonoff Device Hub**，点击 **Install**。如有重启提示，按提示重启 Home Assistant。
4. 完成集成配置。如果系统没有自动打开配置页面，进入 **设置 → 设备与服务 → 添加集成**，搜索并添加 **Sonoff Device Hub**，然后从侧边栏打开。

## 使用 ZIP 手动安装

1. 打开 GitHub Releases，选择要安装的版本，在 **Assets** 中下载 `sonoff_device_hub.zip`。 [GitHub Releases](https://github.com/viys/HAmarketplace/releases)
2. 将 ZIP 内容解压到 Home Assistant 配置目录下的 `custom_components/sonoff_device_hub/`，确认集成清单位于 `custom_components/sonoff_device_hub/manifest.json`，随包目录位于 `custom_components/sonoff_device_hub/bundled/extensions.zip`。
3. 重启 Home Assistant，进入 **设置 → 设备与服务 → 添加集成**，搜索并添加 **Sonoff Device Hub**。
4. 从侧边栏打开 **Sonoff Device Hub**。

### 其他分发渠道

| 渠道 | 验证状态 |
| --- | --- |
| HACS | 仓库已有 ZIP 元数据，HACS 安装流程和默认目录收录状态尚未验证。 |
| Marketplace | **Add from link** 安装流程和官方目录上架状态尚未验证。 |

## extensions

[`extensions/`](../../extensions/) 包含设备匹配规则、产品图片、自动化蓝图、Quirk 来源和 Dashboard 卡片。参见[贡献指南](CONTRIBUTING.zh-CN.md)。

## 使用 Hub

- [使用指南](user-guide.zh-CN.md) · 查找设备、管理扩展和下载诊断。Hub 使用当前已安装 Hub 版本随包发布的目录。

## 开发

本地构建、测试和目录检查见[开发指南](development.zh-CN.md)。Hub 测试入口见[测试索引](../../tests/README.md)。扩展检查见[贡献指南](CONTRIBUTING.zh-CN.md)。

## 许可证

[Apache License 2.0](../../LICENSE)。
