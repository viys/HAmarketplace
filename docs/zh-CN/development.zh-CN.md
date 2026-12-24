# Sonoff Device Hub 开发指南

[English](../development.md) · 简体中文

Hub 负责 Home Assistant 集成、管理面板、设备匹配、目录读取和扩展生命周期。设备匹配数据、蓝图、Quirk 来源和 Dashboard 卡片在 `extensions/`。在隔离的 Home Assistant 中验证。 [extensions 贡献指南](CONTRIBUTING.zh-CN.md)

## 本地构建

以下命令均从 Hub 仓库根目录执行。前端使用 **Node.js 24** 和 npm，本地打包使用 Python。Python 单元测试需要能导入 Home Assistant 及 ZHA 依赖的环境。浏览器测试使用 Playwright Chromium。 [前端脚本](../../frontend/package.json) · [测试入口](../../tests/README.md)

### 构建管理面板

```sh
npm --prefix frontend ci
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
```

前端入口是 [`frontend/src/panel.ts`](../../frontend/src/panel.ts)。Vite 把 `panel.js` 和 `THIRD_PARTY_LICENSES.md` 写到 `custom_components/sonoff_device_hub/frontend/`。修改 TypeScript 后重新构建，再运行浏览器测试或打包。 [Vite 配置](../../frontend/vite.config.ts)

### 构建本地 ZIP

```sh
python tools/package/package_local.py
```

脚本构建面板，从 [`manifest.json`](../../custom_components/sonoff_device_hub/manifest.json) 读取版本，并在 `dist/<version>/` 写出 `sonoff_device_hub.zip` 和 `SHA256SUMS.txt`。缺少前端依赖目录时脚本会执行 `npm ci`。若锁文件有变更，先手动执行上面的依赖安装命令。

将 ZIP 内容解压到隔离 HA 配置目录下的 `custom_components/sonoff_device_hub/`，确认其中包含 `manifest.json` 和 `frontend/panel.js`。重启 HA，添加 **Sonoff Device Hub** 集成，再用管理员账户打开侧边栏面板。若面板加载失败，优先核对 HA 日志和实际安装目录中的构建文件。 [打包脚本](../../tools/package/package_local.py) · [安装说明](README.zh-CN.md)

发布或导出 ZIP 时，生成器复用 Hub 的 Quirk 静态校验。如果多个脚本注册了相同厂商和型号（包括附加型号），构建将失败。每个注册组合应只归属一个脚本。

### 构建本地扩展源

在仓库根目录运行。第一条命令打包全部声明资源。运行第二条前，将已编辑的脚本放在示例位置或替换为实际路径。

```sh
python -m tools.package.package_extensions
python -m tools.package.package_extensions --quirk snzb-02dr2-quirk=build/local-extensions/snzb02dr2.py
python -m tools.package.package_extensions --refresh
python -m tools.package.package_extensions --offline
```

将 `build/local-extensions/` 下的 ZIP 用作 Hub 来源，与集成安装包分开使用。打包后安装所需文件均在 ZIP 内。请仅分享有权分发的资源。

本地打包将通过校验的上游 Quirk 和第三方 Dashboard 文件缓存在 `.cache/extensions/`，Git 会忽略该目录。默认只下载缓存缺失、损坏、被禁用或来源发生变化的资源。缓存完整时不会请求 GitHub，也不会检查 Dashboard 是否有新版本。命令会打印固定提交或发布标签，并标明使用缓存还是下载。匿名请求受限时可设置 `GH_TOKEN`。

- `--refresh` 重新校验 Quirk 固定提交，并下载第三方 Dashboard 最新的合规稳定版。各项资源下载成功后分别更新缓存，刷新失败则停止打包。
- `--offline` 禁止联网。缓存缺失或不可用时停止打包并提示资源 ID。首次使用前先联网执行一次默认打包。两个参数不能同时使用。
- 蓝图、SONOFF Dashboard 和 `--quirk` 指定的覆盖文件始终读取本地文件。覆盖文件不会写入上游缓存。预览和正式发布都不使用此缓存。

ZIP 内和输出目录中的 `catalog.json` 内容一致，都使用 UTF-8 编码和两空格缩进。输出目录中的文件始终对应最近一次成功打包。本地每次生成都写入 UTC 构建时间 `built_at`，例如 `2026-12-18T07:30:42Z` 对应 `sonoff-extensions-local-20261218T073042Z.zip`。同秒冲突依次追加 `-1`、`-2`。正式与预览各自在目录内容变化时更新时间。先升级 Hub 读取端，再发布新字段。旧版严格校验会拒绝该字段，新版可读缺少时间的旧目录。

管理员在 **More actions → Catalog source → Local ZIP** 上传这个 ZIP。上传只生成预览，不会安装扩展。确认后，只有蓝图 YAML 会公开到 `config/www/sonoff_device_hub/blueprints/<id>.yaml`，Home Assistant 以 `/local/sonoff_device_hub/blueprints/<id>.yaml` 提供该文件，访问不需要登录。Quirk 和 Dashboard 文件留在 Hub 私有目录。导入地址是实例的内部地址加上该路径，例如 `http://127.0.0.1:8123/local/sonoff_device_hub/blueprints/door_window_link_tp_wgzba.yaml`。第一次创建 `www` 后，如果静态文件还读不到，先重启 Home Assistant，再重新上传 ZIP。切换到 Official、Custom URL 或 Paste JSON 会删除这些公开副本。已经安装的蓝图、Quirk 和卡片会保留。请先关闭已打开的蓝图导入弹窗，再从 Hub 重新打开；旧弹窗仍可能显示上一次的预览。Paste JSON 会拒绝资源地址是包内相对路径的目录。

### Supported 产品图片

远程和粘贴的目录使用可选字符串 `devices[].image` 指向公网 HTTPS PNG。正式环境在目录旁发布 `devices/images/<name>.png`。预览使用 `master` 分支 `extensions/devices/images/` 下的原始文件，本地生成采用指定的 ref。Local ZIP 使用精确的包内路径 `devices/images/<name>.png`，离线私有读取。每张被引用的图片只打包一次，保持压缩包 32 MiB、解压后 128 MiB 的限制。参见[图片维护规则](CONTRIBUTING.zh-CN.md#可选产品图片)。

我的设备列表、Supported 网格、设备详情页和型号详情页共用管理员接口 `/api/sonoff_device_hub/images/{image_id}` 请求图片。Hub 按目录来源和 URL 将校验后的 PNG 存入 `.storage/sonoff_device_hub.images/`。同时最多下载三张，10 秒超时，失败后等待五分钟再按需重试。达到 50 MiB 时优先清理不再引用的图片。面板在内存中保留已解码的图片，离开 Hub 后仍然有效，直到浏览器页面重新加载；目录不再引用某张图片时会释放它。换图必须使用新 URL，扩展版本和设备关联保持不变。旧版 Hub 会拒绝未知字段，线上目录启用图片前需先部署支持图片的 Hub。

## 运行测试

| 测试 | 运行方式和覆盖范围 |
| --- | --- |
| 前端静态检查 | `npm --prefix frontend run typecheck` 和 `npm --prefix frontend run lint`，分别检查类型和 lint。 |
| 面板浏览器测试 | 构建后运行 `npm --prefix frontend test`。通过 Playwright Chromium 和模拟 HA 响应验证设备列表、目录来源和面板操作。 |
| Python 单元测试 | 在有 HA 和 ZHA 依赖的环境中运行 `python -B -m unittest discover -s tests`。覆盖目录刷新与缓存、设备匹配、Blueprint、Quirk、Dashboard 卡片和诊断。 |
| Quirk 隔离 HA 验收 | 运行 `pwsh -File tests/ha/run-quirk-restart.ps1`。脚本使用本机回环端口 `18130`，验证权限、操作确认以及安装、更新和卸载后每次重启时 ZHA 原生集群的变化。设备为模拟设备，无需无线硬件。 |
| Dashboard 隔离 HA 验收 | 运行 `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage`，再用 `-Mode yaml` 运行。两者分别使用本机回环端口 `18155` 和 `18156`，从工作区或可信的 `-ExtensionsZip <path>` 中选择一个已关联兼容设备的 SONOFF 自有模块，使用两台模拟设备验证 Hub 资源管理。两种模式都会传入损坏的模块内容，确认原资源仍可用后重新尝试更新。storage 模式另检查 Hub 的 Supported 页面刷新，YAML 模式重新加载引用的资源文件。测试不操作卡片内部控件。 |

请准备 PowerShell 7、Node.js 24、前端依赖、Playwright Chromium、Docker 和脚本固定的 Home Assistant 2026.11.1 本地镜像。两个脚本默认构建 Hub ZIP，传入 `-HubZip <路径>` 可复用已有包。Dashboard 脚本默认读取工作区中的 SONOFF 自有模块，传入 `-ExtensionsZip <路径>` 可改用可信 ZIP 中的同一模块。无需下载第三方卡片。每个脚本使用独立的临时容器和专用卷。

Python 测试数据和断言主要在 [`tests/support/`](../../tests/support) 与 [`tests/unit/`](../../tests/unit)，隔离 HA 脚本和测试夹具在 [`tests/ha/`](../../tests/ha)。面板模拟测试、隔离 HA 验收和真机试用应分别记录结果。

## 扩展检查

目录契约在 [`custom_components/sonoff_device_hub/catalog/`](../../custom_components/sonoff_device_hub/catalog)。覆盖率门槛和 Python 测试依赖在 [`config/testing/`](../../config/testing)。

从仓库根目录生成目录。把 `OWNER/REPO` 换成目录要引用的仓库。

```sh
python -m pip install -r config/testing/requirements.txt
python tools/catalog/generate_catalog.py --repository OWNER/REPO --ref master --output build/catalog.json
```

这条命令读取当前工作树，不发布 Pages 文件。访问不到 GitHub 时，第三方卡片仍保留条目，下载地址和版本留空。蓝图和 SONOFF 官方 Dashboard 使用命令里的仓库引用，Quirk 使用上游固定提交。在 Hub 中打开 **More actions → Catalog source → Paste JSON**，粘贴 `build/catalog.json`，再选择 **Validate and save**，可以预览设备匹配。要从该来源安装，目录中的扩展地址必须能从 Home Assistant 访问。

正式站点和预览站点的地址不同，版本号留在目录条目中，不写进路径。生产站把选中的文件复制到 `catalog.json` 旁边：`blueprints/automation/sonoff/<id>.yaml`、`dashboard/sonoff/<file>.js`、`quirks/<id>/quirk.py`。Home Assistant 更新蓝图时会再次获取导入时保存的地址，所以正式地址保持不变。Hub 根据该目录条目定位已安装副本：GitHub 地址是 `blueprints/automation/<所有者>/<id>.yaml`，其他地址，包括 GitHub Pages，是 `blueprints/automation/<主机名>/<id>.yaml`。预览站已暂停自动更新。正式发布和回滚均不读取或保留预览目录。下次实际部署后，`preview/catalog.json` 将不再可用。预览蓝图使用本仓库的 `blob/master` 链接，预览的 SONOFF 官方 Dashboard 使用 `master` 上的 raw 文件，预览 Quirk 保持上游固定提交。这些预览链接不包含本仓库的 commit SHA。第三方 Dashboard 卡片仍使用各自的 GitHub Release 地址。

新资源合并前先在 GitLab 个人分支验证。master CI 通过后，生产站逐项发布新增和升版资源。同版或降版保留线上文件、元数据和设备关联，降版还会告警。已有蓝图关联在同版本且源文件与发布文件一致时允许修正平台标注。移除源声明和关联后，生产站自动下架该资源并删除站内文件。更名等同于删除旧 ID 并发布新 ID。第三方卡片按本次运行查到的有效上游 Release 升版，网络异常或历史标签无法比较时保留原条目。空条目可在获取有效版本后恢复。若 `blocked_tags` 禁用了线上标签，且没有可用的升级版本，清空该卡片的版本和下载地址，保留设备关联。各项结果见发布日志。

首次切换前备份完整的生产站目录、摘要及对应 Hub 构建。重建本地 ZIP，协调发布 Hub 和目录后刷新缓存。旧客户端和数组格式的 ZIP 与新协议不兼容。生产仅为已知型号且文件与线上一致的旧关联转换平台。遇到未知关联先核实清单，文件不同则先恢复发布版 YAML。失败时成套恢复站点快照和配套 Hub。迁移后常规回退使用映射格式快照。

蓝图覆盖率、Dashboard 覆盖率和 Catalog 测试从仓库根目录运行，命令见[贡献指南](CONTRIBUTING.zh-CN.md)。

## GitLab 开发与合并请求

从 GitLab 最新的 `master` 创建个人分支。分支推送及目标为 `master` 的 MR 由 `commit-info` 记录提交并生成测试子流水线。仅当变更非空且全部位于 `extensions/` 时，只运行 Blueprint 测试与覆盖率、Dashboard 测试与覆盖率和 Catalog 测试。其他情况（含仅改文档）加跑 Hub Python、前端和发布保护测试。测试通过后才可同步 master，GitHub Actions 仍执行全量检查。

普通推送与推送前的提交比较，新分支首次推送与 `master` 的共同祖先比较，MR 使用 GitLab 提供的差异基准。无法确定基准时运行全量测试，仅检查整体覆盖率。使用允许个人分支和保护分支运行无标签任务的 Docker Runner，需能拉取 Node、Python 和 HA 镜像并安装测试依赖，无需挂载 Docker 套接字。

提交 MR 前，在隔离的 HA 环境验证源分支当前 SHA。在 [MR 模板](../../.gitlab/merge_request_templates/Default.md) 中填写测试来源、结果和 SHA。没有测试地址时记录本地验证方式，不填写凭据。负责人核对源分支最新 SHA、验收记录和流水线记录的提交。追加提交或变基后重新测试并审批。

维护者应保护 `master`，将直接推送设为**无人**，禁用强推，仅指定负责人可合并。要求流水线成功、仅快进合并和强制压缩提交。实例支持时要求负责人批准并在新推送后重置审批，否则由指定负责人在合并前人工核对并记录批准。YAML 无法独立强制这些设置或判断人工验收结果。用测试项目验证禁止直接推送、检查失败和过期审批阻止合并、通过审核的 MR 只新增一个单父提交。合并后核对新 master 流水线，失败时通知负责人。

### 单向同步至 GitHub

同步默认关闭。先使用隔离的 GitHub 测试仓库。保护 GitLab 的 `master`，将 `v*` 的创建权限限制给发布负责人。Tag 使用其指向提交中的 CI 配置，负责人只应为经过审核且 CI 配置可信的提交打标签。确认目标仓库允许同步身份推送 master 和创建标签。

| 受保护的 GitLab CI/CD 变量 | 环境范围 | 值 |
| --- | --- | --- |
| `GITHUB_SYNC_REPOSITORY` | `github-sync` | GitHub 的 `owner/repository`，不带网址或 .git 后缀 |
| `GITHUB_SYNC_TOKEN` | `github-sync` | 设置为掩码变量，令牌仅授权目标仓库并允许推送相应分支和标签 |
| `GITHUB_SYNC_ENABLED` | `*` | 最后设为 `true`，让流水线规则能够读取 |

- 受保护的 master 推送通过测试后，仅将当前最新提交快进同步至 GitHub master。两端相同则跳过，目标分支不存在、领先或分叉则失败。GitLab Pages 上线后再增加根站验证。
- 推送受保护的 `vX.Y.Z` 时仅运行标签任务。即使标签指向旧提交，也只同步原始标签对象。发布校验和正式发布由 GitHub 负责。同名同对象跳过，同名不同对象报错。不要通过移动或删除标签重新触发发布。
- 先核对同步任务记录的两端对象 ID，再单独查看 GitHub Actions 结果。同步成功不代表发布成功。失败时先检查历史和权限再重试。停用时关闭开关、取消待执行的同步任务并撤销令牌。没有反向同步。

## CI 与发布检查

CI 执行 TypeScript 类型检查、Oxlint、面板构建和 Playwright Chromium 测试，并在固定版本的断网 Home Assistant 镜像中运行完整 Hub Python 测试。发布保护、蓝图测试与覆盖率、Dashboard 覆盖率和 Catalog 测试也会执行。

需要重试 Pages 时，在 master 上运行 **CI**。手动重建 Hub 时，在 **Accept Hub package** 中选择 `master`，输入当前分支顶端的完整 40 位 SHA。该提交在 master 上最新一次由推送或手动触发的 CI 必须成功。缺少记录、检查未完成、检查失败或查询失败都会阻止重建。必要时先在 master 上运行 **CI**。

仅首次部署空站时，在仓库 Actions 变量中将 `PAGES_INITIALIZE_SHA` 设为当前 master 完整的 40 位提交 SHA，手动在 master 运行 **CI**，完成后删除该变量。此时直接初始化生产站。普通推送和其他提交仍需已有站点。已有站点异常时请勿开启初始化。

Pages 按队列串行部署生产站。Hub 发布使用独立队列。每个队列最多等待 100 次运行。生成各站点前和部署前分别核对 CI 提交与 master 最新提交。过期任务跳过部署和验证，无法查询时任务失败。

部署前，Pages 将线上生产目录、托管文件及元数据保存到独立的工作流工件，并记录 SHA256。快照不完整时阻止部署。某个环境首次部署时没有可恢复的上一版。

线上检查最多执行 30 次。仅当最后连续两次确认内容不一致或文件缺失时，才允许恢复。检出、依赖安装、工件下载、网络超时或服务器故障会让任务失败并保留当前部署。重试前请查看验证日志。恢复时先校验文件清单和摘要，按备份还原站点，排除仅新版存在的文件，再在线验证受影响的环境。恢复成功后，原工作流仍标记为失败。
