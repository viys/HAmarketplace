# Sonoff Device Hub 使用指南

[English](../user-guide.md) · 简体中文

先按 [README](README.zh-CN.md) 安装集成，再用 Home Assistant 管理员账户从侧边栏打开 **Sonoff Device Hub**。下文保留 Hub 当前显示的英文按钮名称。目录的来源和维护方式见 [extensions](README.zh-CN.md#extensions)。

## 查找设备和扩展

- **My Devices** 显示至少有一项匹配扩展的 SONOFF 设备。可组合使用搜索、**All**、**Updates** 或 **New** 和接入方式筛选。数量按设备统计，同一设备可以同时属于 **Updates** 和 **New**。只有 ZHA 设备会在详情和计数中包含 Quirk。选择设备详情中的 **View in Home Assistant** 可打开原生设备设置。
- **Supported** 有独立的搜索条件。汇总显示匹配的型号数和其中有更新的型号数。**In home** 显示本地匹配数。刷新时，如果同一型号 ID 仍存在，会保留型号详情。型号移除后会回到保留搜索条件的网格。

详情页按 **Recommended Automations**、**Device Enhancements** 和 **Dashboard Cards** 展示适用扩展。**Preview mode** 下不能安装或更新，请先在 **Catalog source** 中核实来源，再允许安装。

**New** 按型号和接入方式识别新增的可用扩展。首份目录建立基线。首次切换到另一来源时，与切换前的目录比较。再次使用已知来源时，与该来源自己的历史记录比较。单纯的版本变化不会产生 **NEW** 徽标。

在设备详情中，徽标至少一半进入可视区域后即标记为已读，当前页面仍保留徽标，返回列表时更新数量。同型号、同接入方式的设备共享该扩展的已读状态。各管理员独立记录，重启 Home Assistant 后保留。浏览 **Supported** 不会标记已读。

如果 Zigbee2MQTT 设备的型号只有 ZHA Quirk，**Supported** 仍会标记该型号为 **In home**。如果预期还有其他扩展，请在 Home Assistant 中核对设备型号、厂商和接入方式，随后在 Hub 菜单选择 **Refresh catalog**。各扩展还可能要求特定实体或设备功能。

**My Devices** 列表、**Supported** 网格、设备详情页和型号详情页共用产品图片。Hub 按当前目录提供的地址获取产品图片并缓存在 Home Assistant 中，重启后仍可复用。多个型号共用的图片只需下载一次。Local ZIP 中的图片可以离线使用。图片加载中或不可用时显示方块占位图，仍可打开型号并管理扩展。

## 扩展通知

Hub 在启动时检查官方目录，之后每 24 小时检查一次。Home Assistant 用一条通知汇总 **我的设备** 适用的扩展，同一扩展适用于多台设备时只计一次。**可更新** 包括已安装的蓝图、Dashboard 卡片和 ZHA Quirk。**新增** 仅包括新适用的蓝图和 Dashboard 卡片。首次检查会跳过历史新增项。

关闭通知后，Hub 不再重复提醒这些新增项和版本。面板中的 **新增** 标记仍由各管理员独立查看和清除。

## 导入蓝图并创建自动化

1. 在设备或型号详情的 **Recommended Automations** 中，找到所需模板并点击 **Import**。Hub 会打开 Home Assistant 的蓝图导入界面，并填入来源地址。
2. 导入后，在 Hub 中点击蓝图名称链接，打开 Home Assistant 的 **设置 → 自动化与场景 → 蓝图**，选择对应蓝图创建自动化。如果列表未定位到蓝图，可按提示搜索。若 Hub 显示 **Status unavailable**，可点击该行的 **Retry** 单独重试。
3. 按模板说明选择设备和实体，保存自动化。先确认模板需要的角色和前置条件，例如 TP-WGZBA 门窗联动需要 ZHA 和支持外部触点的 Quirk。

出现 **Update** 时，Hub 会重新打开 Home Assistant 的导入界面，由你确认覆盖。在 Hub 中选择 **Delete** 时，如果仍有自动化引用该蓝图，Hub 会阻止删除。先在 Home Assistant 处理引用它的自动化，再删除蓝图。

## 管理 ZHA Quirk

1. 打开已匹配的 ZHA 设备，或在 **Supported** 中打开有相应 Quirk 的型号。
2. 在 **Device Enhancements** 中选择 **Install**、**Update** 或 **Uninstall**，按界面提示确认。Quirk 按匹配型号生效，同型号设备可能共用。
3. 若 Hub 提示已将自定义 Quirk 路径写入 `configuration.yaml`，先重启 Home Assistant，再回到 Hub 点击 **Install**。若提示无法写入配置，检查现有 `zha:` 配置和 `custom_quirks_path`，按当前 HA 的配置结构补充路径后重启。
4. 安装、更新或卸载实际改变 Quirk 文件后，请重启 Home Assistant，再到 ZHA 核对实体。刷新目录后仍会显示重启提醒，离开当前详情页后提醒消失。如果已有同型号 Quirk，按 Hub 提示处理备份或冲突。

## 安装 Dashboard 卡片

1. 在适用设备或型号详情的 **Dashboard Cards** 中选择卡片并点击 **Install**。按钮是否可用取决于当前目录来源、下载资产和已有资源状态。
2. 完成资源注册。
   - **界面管理资源**：Hub 会为它管理的卡片注册 Dashboard 资源。若显示卡片由外部管理，到 Home Assistant 的 Dashboard 资源设置核对已有条目。
   - **YAML 管理资源**：按 Hub 给出的实际 URL，将模块加入 `lovelace.resources`，设为 `type: module`，再重新加载 Dashboard 资源并点击 **Retry**。更新时按提示移除旧 URL，添加新 URL。
3. 刷新浏览器，进入目标 Dashboard 的编辑界面添加卡片，再按卡片的配置要求选择设备或实体。

卡片出现 **Update** 时，在设备或型号详情发起更新，并按当前资源模式完成切换。卸载前，先从 Dashboard 移除使用该模块的卡片，再在 Hub 选择 **Uninstall**。YAML 管理的资源按提示移除并重新加载。即使设备已移除，也可以用 **More actions → Manage installed cards** 管理 Hub 安装的卡片。

请确认 Home Assistant 中已具备卡片所需的实体。

## 刷新或切换目录

Hub 在扩展变更期间会禁用 **Refresh catalog**。刷新完成后才能继续变更扩展。手动刷新在线目录的间隔为 10 秒。过早重试时，Hub 会提示稍后再试，并保留上次的目录状态。

在 **More actions → Catalog source** 中选择来源。

| 来源 | 使用方式 |
| --- | --- |
| **Official** | 使用默认发布目录。选择 **Refresh catalog** 可重新检查。 |
| **Custom URL** | 使用公开的 HTTPS 目录 URL，适合跟踪可访问的测试目录。 |
| **Paste JSON** | 粘贴生成的目录内容进行预览。要更新，需要在此粘贴新内容。 |
| **Local ZIP** | 上传从工作区构建的 Extensions ZIP。需要刷新目录时，在 **Catalog source** 上传新的 ZIP。 |

Official、Custom URL 和 Paste JSON 用 **Validate and save** 保存。要从自定义网址或粘贴目录安装扩展，先保存并核对内容，再打开设置，勾选 **Allow installation from this source** 并保存。更换来源、URL 或粘贴内容后，需要重新确认。这些目录里的扩展地址仍须能从 Home Assistant 访问。粘贴内容如果使用包内相对路径，会被拒绝，应改用 **Local ZIP** 上传。

**Allow Fake-IP DNS** 默认关闭。仅当你信任将域名解析到 `198.18.0.0/15` 的代理时，才在 **Custom URL** 下开启。它只影响 Hub 获取自定义目录、Quirk 和 Dashboard 卡片，不改变官方源、粘贴 JSON、本地 ZIP、HA 原生蓝图导入及其他私网地址的校验。修改开关后需重新校验目录并确认安装授权。

切换到其他来源时，Hub 保留最近一次启用的 ZIP。替换成功并经过短暂的恢复期后，会清理旧的受管压缩包。如果其他管理员已替换保存的包，请重新打开来源设置，核对后再启用。

使用 **Local ZIP** 时，先选择 ZIP 并阅读预览。预览包含 UTC 构建时间、资源数量，以及蓝图 YAML 会公开、安装后的 Python 和 JavaScript 会执行的提示。**Activate package** 只切换目录，不会安装扩展。启用后，面板同时显示该构建时间和单独的 UTC 导入时间。这两个时间不决定当前是哪一个包。

蓝图、Quirk 和 Dashboard 卡片仅在 ZIP 中的扩展版本更高时才会显示 **Update**。替换 ZIP 后，版本相同的扩展不会出现 **Update** 或 **Reinstall** 按钮。如需重新导入同版本蓝图，请保持目标 ZIP 为当前来源，在 Home Assistant 的蓝图设置中选择 **Re-import**。

Quirk 安装会提示重启 Home Assistant，以便 ZHA 加载文件。蓝图导入打开的是 Home Assistant 自己的导入弹窗。如果弹窗已经打开，替换包之后先关闭它，再从 Hub 重新打开，预览才会是当前 YAML。

如果启用时提示读不到静态文件，在创建 `www` 后重启 Home Assistant，再重新上传 ZIP。上传失败或替换失败时，上一份可用的包保持不变。重启后如果已保存的包丢失，面板会说明包不可用，并仍允许重新上传或改选其他来源。离开 **Local ZIP** 会删除公开的蓝图副本。已经安装到 Home Assistant 的文件会保留，原来的本地导入链接会失效。

## 诊断常见问题

| 现象 | 先检查 |
| --- | --- |
| 找不到侧边栏入口 | 确认已安装并添加集成，使用管理员账户，然后刷新浏览器。 |
| 找到设备但缺少某个扩展 | 检查接入方式、扩展前置条件、所选目录和目录更新时间。 |
| 目录刷新失败 | 已有验证过的目录时，Hub 会继续显示它。如果还没有可用目录，页面会说明这一点。启动时如果访问不到目录，Hub 会在短时间内重试。检查 Home Assistant 能否访问目录来源，再重试。 |
| 安装或更新按钮不可用 | 检查是否处于目录预览、是否有可下载资产、是否已由外部管理，以及页面是否提示目录过期或存在冲突。 |

需要记录问题时，在 **More actions** 选择 **Download diagnostics**，保存诊断 JSON。反馈时附上 Home Assistant 和 Hub 版本、型号、接入方式、操作步骤和页面提示。
