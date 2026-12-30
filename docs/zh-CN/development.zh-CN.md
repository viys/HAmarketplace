# Sonoff Device Hub 开发指南

[English](../development.md) · 简体中文

Hub 负责 Home Assistant 集成、管理面板、设备匹配、目录读取和扩展生命周期。设备匹配数据、蓝图、Quirk 来源和 Dashboard 卡片在 `extensions/`。在隔离的 Home Assistant 中验证。 [extensions 贡献指南](CONTRIBUTING.zh-CN.md)

## 面板加载

每次加载时，`get_overview` 只扫描和匹配一次设备，从同一份结果生成“我的设备”和“支持的设备”，两类合计每页最多 100 条。多页结果按管理员和加载请求隔离。Hub 最多保留 8 份未完成的结果，读完即释放，空闲 30 秒后过期。目录、设备匹配、更新或已读状态变化导致游标失效时，面板从第一页重试一次。

面板无需等待 `compare_extension_updates` 完成本地文件检查即可显示列表。每次检查将蓝图读取合并到一个后台任务中。目录切换或可更新扩展集合变化时，面板重新读取列表。详情页返回列表时还会刷新设备和用户已读状态。

## 本地构建

以下命令均从 Hub 仓库根目录执行。前端使用 **Node.js 24** 和 npm，本地打包使用 Python。Python 单元测试需要能导入 Home Assistant 及 ZHA 依赖的环境。浏览器测试使用 Playwright Chromium。 [前端脚本](../../frontend/package.json) · [测试入口](../../tests/README.md)

### 构建管理面板

```sh
npm --prefix frontend ci
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
```

前端入口是 [`frontend/src/panel.ts`](../../frontend/src/panel.ts)。Home Assistant 仍然只注册 `sonoff-device-hub`。内部页面组件在 [`frontend/src/hub-app-bar.ts`](../../frontend/src/hub-app-bar.ts)、[`frontend/src/hub-device-list.ts`](../../frontend/src/hub-device-list.ts)、[`frontend/src/hub-device-detail.ts`](../../frontend/src/hub-device-detail.ts)、[`frontend/src/hub-installed-cards.ts`](../../frontend/src/hub-installed-cards.ts) 和 [`frontend/src/hub-catalog-source.ts`](../../frontend/src/hub-catalog-source.ts)。共用控件回退在 [`frontend/src/panel-controls.ts`](../../frontend/src/panel-controls.ts)。共用 Dashboard 卡片标记在 [`frontend/src/hub-cards.ts`](../../frontend/src/hub-cards.ts)。面板样式在 [`frontend/src/panel-styles.ts`](../../frontend/src/panel-styles.ts)。Hub 页面使用 `/sonoff-device-hub`，查询参数为 `device`、`model` 或 `view=supported|source|cards` 之一。历史记录在 `history.state.sonoffDeviceHub` 中保存列表筛选和滚动位置。Vite 把 `panel.js` 和 `THIRD_PARTY_LICENSES.md` 写到 `custom_components/sonoff_device_hub/frontend/`。修改 TypeScript 后重新构建，再运行浏览器测试或打包。 [Vite 配置](../../frontend/vite.config.ts)

面板通过 HA 主题变量设置排版、颜色、圆角和阴影。模块加载时选用已注册的 `ha-icon-button`、`ha-input` 和 `ha-button`，缺失时使用 HTML 按钮和搜索框。详情摘要使用 `ha-card`。更多操作菜单使用 `ha-dropdown` 和 `ha-dropdown-item`。鼠标和键盘操作统一通过 `wa-select` 处理一次。任一组件缺失时，菜单使用浏览器的 HTML 弹出层。顶栏在已注册时使用 `ha-icon-button-arrow-prev` 作为返回按钮，使用 `ha-menu-button` 作为侧栏开关。否则回退到 `ha-icon-button` 或 HTML 按钮，并使用相同的 Material Design 图标。

我的设备使用 `ha-input` 和 `ha-select`，通过 `selected` 事件读取所选集成。任一组件缺失时，两者都使用 HTML 控件。状态筛选使用 `ha-tab-group` 和 `ha-tab-group-tab`，显示数量并用下划线标识当前选项。通过 `wa-tab-show` 事件切换筛选项，缺少任一组件时使用 HTML 按钮。窄屏下，清除筛选使用带无障碍名称的图标按钮，详情页操作放在说明下方。扩展类型和状态标识使用 `ha-icon`。文字操作通常使用 plain 样式的 `ha-button`。型号列表的展开按钮使用 HTML 按钮，让可聚焦元素直接提供 `aria-expanded` 状态。工具栏为三位数的统计值预留空间。筛选标签译文较长时，搜索框和集成选择框一起移到单独一行。预览、重启提醒和错误提示使用 `ha-alert`。加载和重连保留简短的状态文字。目录来源使用两个带图标的等宽 HA 标签页，缺少组件时回退到 HTML 单选按钮。切换标签会丢弃待确认的 ZIP 预览，不会自动保存。保留 HTML 文件选择器，显示警告并由用户明确提交后才激活。支持设备中，扩展数量旁的圆形向上箭头表示有可用更新。除独立浏览器测试外，还应在隔离 HA 中验证直达和刷新。ZHA 和 Zigbee2MQTT 圆点颜色不随主题变化。支持设备网格在容器宽度不超过 41rem 时隐藏圆点，详情始终显示。

面板和配置流程支持 18 种语言。面板跟随当前 Home Assistant 用户语言，未匹配时使用英语。请在 [`frontend/src/locales/`](../../frontend/src/locales/) 中为每种语言维护一个 JSON 文件，保持键名和占位符一致。配置流翻译在 [`translations/`](../../custom_components/sonoff_device_hub/translations)。蓝图名称、卡片标题、型号和设备名保持原文。`runtime/extension_notifications.py` 中的实例级通知应与面板支持相同的语言，仅在汇总内容变化、需要生成通知时读取实例语言。

在 `frontend/src/strings.ts` 注册语言，并在 `tools/package/package_marketplace.py` 的打包清单中加入对应的配置流 JSON。数量文案必须保留 `{count}`，提供 `one` 和 `other`，波兰语、俄语和捷克语还需提供 `few`。面板按语言的整数复数规则选择词形，其他类别使用 `other`。

### 构建本地 ZIP

```sh
python tools/package/package_local.py
```

脚本构建面板，从 [`manifest.json`](../../custom_components/sonoff_device_hub/manifest.json) 读取版本，并在 `dist/<version>/` 写出 `sonoff_device_hub.zip` 和 `SHA256SUMS.txt`。缺少前端依赖目录时脚本会执行 `npm ci`。若锁文件有变更，先手动执行上面的依赖安装命令。

将 ZIP 内容解压到隔离 HA 配置目录下的 `custom_components/sonoff_device_hub/`，确认其中包含 `manifest.json`、`frontend/panel.js` 和 `bundled/extensions.zip`。重启 HA，添加 **Sonoff Device Hub** 集成，再用管理员账户打开侧边栏面板。若面板加载失败，优先核对 HA 日志和实际安装目录中的构建文件。 [打包脚本](../../tools/package/package_local.py) · [安装说明](README.zh-CN.md)

打包固定提交的 Quirk 脚本时，生成器复用 Hub 的 Quirk 静态校验。如果多个脚本注册了相同厂商和型号（包括附加型号），构建将失败。每个注册组合应只归属一个脚本。

### 构建本地扩展源

在仓库根目录运行。第一条命令打包全部声明资源。运行第二条前，将已编辑的脚本放在示例位置或替换为实际路径。

```sh
python -m tools.package.package_extensions
python -m tools.package.package_extensions --quirk snzb-02dr2-quirk=build/local-extensions/snzb02dr2.py
python -m tools.package.package_extensions --refresh
python -m tools.package.package_extensions --offline
```

启用开发者模式后，才能把 `build/local-extensions/` 下的 ZIP 用作 Hub 来源，并与集成安装包分开使用。打包后安装所需文件均在 ZIP 内。请仅分享有权分发的资源。

本地打包将通过校验的上游 Quirk 缓存在 `.cache/extensions/`，Git 会忽略该目录。默认只下载缓存缺失、损坏或来源发生变化的 Quirk。缓存完整时不会请求 GitHub。命令会打印固定提交，并标明使用缓存还是下载。匿名请求受限时可设置 `GH_TOKEN`。

- `--refresh` 重新校验 Quirk 固定提交。各项资源下载成功后分别更新缓存，刷新失败则停止打包。
- `--offline` 禁止联网。缓存缺失或不可用时停止打包并提示资源 ID。首次使用前先联网执行一次默认打包。两个参数不能同时使用。
- 蓝图、SONOFF Dashboard 和 `--quirk` 指定的覆盖文件始终读取本地文件。覆盖文件不会写入上游缓存。

ZIP 内和输出目录中的 `catalog.json` 内容一致，都使用 UTF-8 编码和两空格缩进。输出目录中的文件始终对应最近一次成功打包。本地每次生成都写入 UTC 构建时间 `built_at`，例如 `2026-12-18T07:30:42Z` 对应 `sonoff-extensions-local-20261218T073042Z.zip`。同秒冲突依次追加 `-1`、`-2`。Hub 忽略它不认识的目录字段。schema 1 目录可以省略 `built_at`，打包始终写入该字段。目录生成和 CI 拒绝未知字段。

Hub 打包会生成相同格式的 ZIP，并放到 `sonoff_device_hub.zip` 内的 `custom_components/sonoff_device_hub/bundled/extensions.zip`。普通安装读取该压缩包。随包目录和本地 ZIP 都会把蓝图 YAML 发布到 `config/www/sonoff_device_hub/blueprints/<id>.yaml`，Home Assistant 以 `/local/sonoff_device_hub/blueprints/<id>.yaml` 提供该文件，访问不需要登录。Quirk、Dashboard 和图片文件留在 Hub 私有目录。导入地址是实例的内部地址加上该路径，例如 `http://127.0.0.1:8123/local/sonoff_device_hub/blueprints/door_window_link_tp_wgzba.yaml`。Hub 从当前软件包读取蓝图、Quirk、Dashboard 模块和图片，运行时不从 GitHub 下载这些文件。

开发者模式可在 `configuration.yaml` 设置 `sonoff_device_hub: developer: true`，或设置 `SONOFF_DEVICE_HUB_DEVELOPER=1` 后，从 **更多操作 → 目录来源 → 本地 ZIP** 安装工作区 ZIP。上传只生成预览，不会安装扩展。确认后会切换目录并重新发布蓝图 YAML。第一次创建 `www` 后，如果静态文件还读不到，先重启 Home Assistant。本地 ZIP 需要在这次重启后再上传一次。回到随包目录会重新发布随包蓝图 YAML。已经安装的蓝图、Quirk 和卡片会保留。请先关闭已打开的蓝图导入弹窗，再从 Hub 重新打开；旧弹窗仍可能显示上一次的预览。要替换本地 ZIP，请在目录来源中上传新的 ZIP。

### 支持的设备产品图片

Hub 打包把每张被引用的图片放在 extensions ZIP 的 `devices/images/<name>.png`，并离线私有读取。每张被引用的图片只打包一次，保持压缩包 32 MiB、解压后 128 MiB 的限制。参见[图片维护规则](CONTRIBUTING.zh-CN.md#可选产品图片)。

我的设备列表、支持的设备网格、设备详情页和型号详情页共用管理员接口 `/api/sonoff_device_hub/images/{image_id}` 请求图片。Hub 从当前软件包读取校验后的 PNG。面板在内存中保留已解码的图片，离开 Hub 后仍然有效，直到浏览器页面重新加载；目录不再引用某张图片时会释放它。换图必须使用新路径，扩展版本和设备关联保持不变。

## 运行测试

| 测试 | 运行方式和覆盖范围 |
| --- | --- |
| 前端静态检查 | `npm --prefix frontend run typecheck` 和 `npm --prefix frontend run lint`，分别检查类型和 lint。 |
| 面板浏览器测试 | 构建后运行 `npm --prefix frontend test`。该命令发现 `tests/browser/**/*.test.mjs`。共用启动辅助函数在 `tests/browser/common/`。通过 Playwright Chromium 和模拟 HA 响应验证设备列表、目录来源、面板操作、Hub 地址和浏览器历史。 |
| Python 单元测试 | 在有 HA 和 ZHA 依赖的环境中运行 `python -B -m unittest discover -s tests`。覆盖目录载入、设备匹配、Blueprint、Quirk、Dashboard 卡片和诊断。 |
| Quirk 隔离 HA 验收 | 运行 `pwsh -File tests/ha/run-quirk-restart.ps1`。脚本使用本机回环端口 `18130`，验证权限、操作确认以及安装、更新和卸载后每次重启时 ZHA 原生集群的变化。设备为模拟设备，无需无线硬件。 |
| Dashboard 隔离 HA 验收 | 运行 `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage`，再用 `-Mode yaml` 运行。两者分别使用本机回环端口 `18155` 和 `18156`，从工作区或可信的 `-ExtensionsZip <path>` 中选择一个已关联兼容设备的 SONOFF 自有模块，使用两台模拟设备验证 Hub 资源管理。两种模式都会传入损坏的模块内容，确认原资源仍可用后重新尝试更新。storage 模式另在目录变化后重新加载当前打开的支持的设备型号页，YAML 模式重新加载引用的资源文件。测试不操作卡片内部控件。 |

请准备 PowerShell 7、Node.js 24、前端依赖、Playwright Chromium、Docker 和脚本固定的 Home Assistant 2026.11.1 本地镜像。两个脚本默认构建 Hub ZIP，传入 `-HubZip <路径>` 可复用已有包。Dashboard 脚本默认读取工作区中的 SONOFF 自有模块，传入 `-ExtensionsZip <路径>` 可改用可信 ZIP 中的同一模块。每个脚本使用独立的临时容器和专用卷。

Python 测试数据和断言主要在 [`tests/support/`](../../tests/support) 与 [`tests/unit/`](../../tests/unit)，隔离 HA 脚本和测试夹具在 [`tests/ha/`](../../tests/ha)。面板模拟测试、隔离 HA 验收和真机试用应分别记录结果。

## 扩展检查

目录契约在 [`custom_components/sonoff_device_hub/catalog/`](../../custom_components/sonoff_device_hub/catalog)。覆盖率门槛和 Python 测试依赖在 [`config/testing/`](../../config/testing)。

从仓库根目录打包工作树目录。

```sh
python -m pip install -r config/testing/requirements.txt
python -m tools.package.package_extensions
```

这条命令读取当前工作树，不发布 Hub 目录。Hub 打包会把工作树转成 `bundled/extensions.zip`。普通 Hub 安装读取该压缩包。开发者模式可以用本地 ZIP 加载相同格式的压缩包。

Hub 发版会随集成一起发布目录。

蓝图覆盖率、Dashboard 覆盖率和 Catalog 测试从仓库根目录运行，命令见[贡献指南](CONTRIBUTING.zh-CN.md)。

## GitHub 开发与拉取请求

从 GitHub 最新的 `master` 创建个人分支，并向 `master` 提交拉取请求。Fork 仓库使用同一条拉取请求路径。分支推送和拉取请求都会运行 GitHub Actions CI。检查包括发布保护、Hub Python 测试、面板检查、蓝图测试与覆盖率、Dashboard 覆盖率和 Catalog 测试。测试通过后才可合并。

覆盖率任务与拉取请求的基准提交或推送前的提交比较。无法确定基准时，只检查整体覆盖率。

拉取请求的 CI 完成后，PR 机器人会更新一条评审评论，贴出蓝图覆盖率报告、Dashboard 覆盖率报告，以及在已打包时给出 Local ZIP 链接。评论任务从默认分支运行，不执行拉取请求中的代码。首次从 fork 贡献的作者仍需维护者批准工作流运行。

[`.github/workflows/ci.yml`](../../.github/workflows/ci.yml) 中的 `PR_PACKAGE_ALL` 在前期为 `"true"`，因此每个拉取请求都会发布 Local ZIP。后期把它改成 `"false"`，或注释掉该开关。开关关闭或未设置时，仅当每一个变更路径都位于 `extensions/` 下时才打包。ZIP 沿用本地打包文件名，并带上 UTC 构建时间，例如 `sonoff-extensions-local-20261218T073042Z.zip`。从机器人评论或 `extensions-package` 产物下载 ZIP。启用 Hub 开发者模式后，从目录来源上传。下载产物需要已登录且具备仓库读取权限的 GitHub 账号。

提交拉取请求前，在隔离的 HA 环境验证源分支当前 SHA。在[拉取请求模板](../../.github/pull_request_template.md)中填写测试来源、结果和 SHA。没有测试地址时记录本地验证方式，不填写凭据。负责人核对源分支最新 SHA、验收记录和 CI 记录的提交。追加提交或变基后重新测试并审批。

维护者应保护 `master`，限制直接推送，禁用强推，仅指定负责人可合并，并要求 CI 成功。仓库支持时要求负责人批准并在新推送后取消过期审批，否则由指定负责人在合并前人工核对并记录批准。合并后核对新 master 的 CI，失败时通知负责人。

## CI 与发布检查

CI 执行 TypeScript 类型检查、Oxlint、面板构建和 Playwright Chromium 测试，并在固定版本的断网 Home Assistant 镜像中运行完整 Hub Python 测试。发布保护、蓝图测试与覆盖率、Dashboard 覆盖率和 Catalog 测试也会执行。拉取请求 CI 会上传覆盖率报告，并在该 diff 允许打包时上传 extensions Local ZIP。

手动重建 Hub 时，在 **Accept Hub package** 中选择 `master`，输入当前分支顶端的完整 40 位 SHA。该提交在 master 上最新一次由推送或手动触发的 CI 必须成功。缺少记录、检查未完成、检查失败或查询失败都会阻止重建。必要时先在 master 上运行 **CI**。

Hub 发布使用独立队列。验收通过的安装包包含 `bundled/extensions.zip`。
