# AGENTS.md — Sonoff Device Hub

[English](../../AGENTS.md) · 简体中文

从仓库根目录开始工作。

## 文档语言

部分文档同时有英文和中文。文档开头的语言链接就是另一份。修改其中一份时，必须在同一次变更里同步另一份。两份文档必须描述相同的行为、路径、命令和限制，不能只改一种语言。

## 仓库

- 集成、管理面板、设备匹配、目录客户端和共享目录契约在 `custom_components/sonoff_device_hub`。面板源码在 `frontend/`。Hub 测试在 `tests/`。
- 设备匹配数据、自动化蓝图、ZHA Quirk 来源和 Dashboard 卡片在 `extensions/`。离线工具在 `tools/`。
- 目录 `schema_version` 为 1。Hub 读取一个目录 URL。1.0.0 之前，不要兼容更早的目录协议、文件布局、缓存形态或未发布快照，包括本协议的草稿。1.0.0 及之后视为已发布。
- 已发布目录地址是 `https://viys.github.io/HAmarketplace/catalog.json`。已停用的预览地址是 `https://viys.github.io/HAmarketplace/preview/catalog.json`。
- 托管默认值在 `custom_components/sonoff_device_hub/runtime/const.py`。修改 `DEFAULT_HUB_REPOSITORY` 和 `DEFAULT_EXTENSIONS_REPOSITORY` 时一起改。集成 domain 保持 `sonoff_device_hub`。显示名称是 Sonoff Device Hub。制造商匹配保持 `SONOFF`。
- README 只写当前检出可以执行的安装、使用和命令。

## 目录

```text
custom_components/sonoff_device_hub/    集成与共享目录契约
frontend/                               面板源码
tests/                                  Hub 单元、浏览器和隔离 HA 测试
extensions/devices/catalog.yaml
extensions/devices/images/*.png
extensions/blueprints/automation/sonoff/*.yaml
extensions/blueprints/tests/test_<stem>.py
extensions/quirks/catalog.yaml
extensions/dashboard/catalog.yaml
extensions/dashboard/sonoff/<id>.js
extensions/dashboard/tests/<stem>.test.mjs
config/testing/                         覆盖率门槛和 Python 测试依赖
tools/catalog/generate_catalog.py
tools/blueprints/
tools/dashboard/run_coverage.mjs
tools/package/package_local.py
```

设备的 `blueprints` 映射及 `quirks` 和 `dashboard` 列表使用稳定 ID。卡片声明 `integrations`。Zigbee2MQTT 匹配 `model_id`。ZHA 匹配 `model`。

我的设备列表、Supported 网格、设备详情页和型号详情页使用设备可选字段 `image: images/<name>.png`。多个型号可共用同一路径，换图时使用新文件名。正式环境托管 `devices/images/<name>.png`，预览环境链接到 master 的原始文件，Local ZIP 只包含被引用的图片。Hub 按来源和 URL 私有缓存，换图不需要提升扩展版本。

## Dashboard 卡片

- 第三方来源写在 `extensions/dashboard/catalog.yaml` 的 `upstream` 下。生成器记录当前为 Hub 选定的稳定 Release 资源。
- SONOFF 官方模块写在 `sonoff` 下，并在条目上写 SemVer `version`。JavaScript 文件不携带版本号。这些条目不需要许可字段。
- 设备列出卡片 ID。可选字段是 `element` 和 `asset`。少用的屏蔽列表是 `blocked_tags` 和 `blocked_sha256`。
- 上游卡片必须来自带 JavaScript 资源的稳定 GitHub Release。不支持用分支加提交分发。默认资源名是 `<id>.js`，文件名不同则设置 `asset`。第三方卡片仍使用各自的 GitHub Release 地址。
- 正式发布从固定的 Pages 路径提供 SONOFF 官方模块。预览使用 `master` 上的 raw 地址，并且不复制文件。地址和相同版本检查见目录生成。
- SONOFF 官方协议辅助函数用 `extensions/dashboard/tests/` 下的 Node 测试覆盖。每个官方模块主干保留一个专用的 `<stem>.test.mjs`。公共检查放在 `extensions/dashboard/tests/common/`。运行 Dashboard 测试时，会查找每个目录卡片对应的模块，以及每个专用测试对应的模块。模块缺失、未登记，或专用测试缺少、多余，都会使测试失败。

## 蓝图

同版本例外规则仅适用于已有蓝图关联。制品内容一致时允许修正平台标注，逻辑变更须提升蓝图版本。

目录生成和 CI 会检查设备选择器及分组输入。明确排除已声明平台时构建失败。看到候选平台或无法确定平台的警告时，请按输入路径核对选择器和实际动作。警告不会自动添加平台。

自动化 YAML 放在 `extensions/blueprints/automation/sonoff/`。去掉 `.yaml` 的文件名就是蓝图 ID。在 `blueprint.description` 里单独成段写一行 `version: X.Y.Z`，蓝图变更时更新版本。在 `extensions/devices/catalog.yaml` 中按设备填写 `blueprints` 映射，显式列出支持的平台。例如 TP-WGZBA 填写 `trv_target_temperature_link_tp_wgzba: [zha, mqtt]`，TRV-ZBL 填写 `trv_target_temperature_link_tp_wgzba: [zha]`。无蓝图时可省略该映射。每个文件名在 `extensions/blueprints/tests/` 下保留一个专用测试。

面板把现有 `source_url` 交给 Home Assistant 的原生蓝图导入页。不要新增 Hub 下载代理，不要改写 YAML 注释，也不要替换用户文件。正式导入地址是固定的 Pages 路径。预览导入地址是本仓库的 `master` blob 链接，不带 commit SHA。Home Assistant 更新蓝图时会再次获取这个已保存的地址。

Hub 根据当前目录里该条目的导入地址定位已安装蓝图，并且只检查目录中列出的蓝图。GitHub 地址对应 `blueprints/automation/<所有者>/<id>.yaml`，所有者来自该地址。其他地址，包括 GitHub Pages，对应 `blueprints/automation/<主机名>/<id>.yaml`。

## Quirk

在 `extensions/quirks/catalog.yaml` 记录 `repository`、`file`、完整 40 位 `commit`、`pr` 或 `branch` 之一，以及 SemVer `version`。上游脚本必须为每个被引用的设备明确注册 ZHA 制造商和型号，多个型号共用一个 Quirk 时也一样。

本地生成把 `version` 和上游固定提交的下载 URL 写入目录，并且不访问 GitHub。正式发布把当前脚本放在 `quirks/<id>/quirk.py`。版本号留在目录条目中。预览保持上游固定提交。更新来源时记录上游变更。

Hub 从 ZHA quirks 目录中的模块文件名读取已安装版本：`sonoff_hub_<id>_<major>_<minor>_<patch>.py`。id 里的连字符写成下划线，点号写成两个下划线。同一个 Quirk 留下多个模块时，已安装版本取文件名里最高的 SemVer。ZHA 把后注册的条目插到该厂商和型号列表的最前面，设备从数据库恢复或重新入网时只保留第一条过滤器也通过的记录。这些脚本没有过滤器，也没有固件版本界限，所以设备使用的是最高版本。

## 目录生成

以下命令从仓库根目录运行。把 `OWNER/REPO` 换成目录要引用的仓库。

```sh
python -m pip install -r config/testing/requirements.txt
python tools/catalog/generate_catalog.py --repository OWNER/REPO --ref master --output build/catalog.json
python -B -m unittest discover -s tools/catalog/tests
```

本地生成读取当前工作树。访问不到 GitHub 时，第三方卡片仍留在目录中，下载 URL 和版本留空。这条命令不发布 Pages 文件。它的蓝图和 SONOFF 官方 Dashboard 链接使用仓库引用，Quirk 链接使用上游固定提交。

正式发布和预览使用不同地址。版本号留在目录条目中，不写进路径。生产站把选中的文件复制到 `catalog.json` 旁边的固定路径：

- `blueprints/automation/sonoff/<id>.yaml`
- `dashboard/sonoff/<file>.js`
- `quirks/<id>/quirk.py`

预览站已暂停自动更新。正式发布和回滚均不读取或保留预览目录。下次实际部署后，`preview/catalog.json` 将不再可用。预览蓝图使用本仓库的 `blob/master` 链接。预览的 SONOFF 官方 Dashboard 使用 `master` 上的 raw 文件。预览 Quirk 保持上游固定提交。这些预览链接不包含本仓库的 commit SHA。

新资源合并前先在 GitLab 个人分支验证。master CI 通过后，生产站逐项发布新增和升版资源。同版或降版保留线上文件、元数据和设备关联，降版还会告警。已有蓝图关联在同版本且源文件与发布文件一致时允许修正平台标注。移除源声明和关联后，生产站自动下架该资源并删除站内文件。更名等同于删除旧 ID 并发布新 ID。第三方卡片按本次运行查到的有效上游 Release 升版，网络异常或历史标签无法比较时保留原条目。空条目可在获取有效版本后恢复。若 `blocked_tags` 禁用了线上标签，且没有可用的升级版本，清空该卡片的版本和下载地址，保留设备关联。各项结果见发布日志。

## 面板

Hub 在载入或刷新目录时比较已安装蓝图、Quirk 和 Dashboard 的版本，安装、更新或移除之后再比较一次，每次显示 Hub 路由时再比较一次，回到设备列表时再比较一次。不刷新浏览器、只是地址回到 Hub，也算再次显示。这次比较读取已安装文件和内存中的目录，不重新下载目录。设备页面自己读取这些文件。

面板使用 Node.js 24。修改 TypeScript 后，先重新构建，再跑浏览器测试或打包。

```sh
npm --prefix frontend ci
npm --prefix frontend run typecheck
npm --prefix frontend run lint
npm --prefix frontend run build
python tools/package/package_local.py
```

Vite 把 `panel.js` 和 `THIRD_PARTY_LICENSES.md` 写到 `custom_components/sonoff_device_hub/frontend/`。本地打包脚本写出 `dist/<version>/sonoff_device_hub.zip` 和 `SHA256SUMS.txt`。ZIP 包含集成，不包含 `extensions/` 源码。

## 变更

- 用最小改动处理根因。先复用已有代码，再考虑新增辅助函数。为新函数和重要步骤写注释。涉及时间、状态流转、并发和超时时要核对。
- 保留许可、Quirk 出处、Home Assistant 授权检查、用户文件和自动化引用。目录刷新失败时保留最后一份有效目录。
- 无人值守测试使用隔离的 Home Assistant 实例和模拟设备。
- 发布、更改生产目录、破坏性操作或写入真实设备之前，先取得明确批准。
- 流程、发布路径、命令或其他行为发生变化时，在同一次变更里更新描述该行为的文档。检查 README、AGENTS.md、贡献指南、开发指南和使用指南。

## 提交

使用简短的祈使句 Conventional Commit 主题：

```text
type: what the change does
```

每次提交只包含一件事。主题写结果，不写文件清单。只使用这些类型：

- `feat`：新功能
- `fix`：缺陷修复
- `docs`：仅文档
- `style`：不改变代码含义的格式调整
- `refactor`：既不修复缺陷也不新增功能
- `perf`：性能改进
- `test`：补充缺失测试或修正现有测试
- `build`：构建系统或外部依赖
- `ci`：持续集成配置和脚本
- `chore`：不改产品代码和测试的其他维护
- `revert`：撤销先前的提交

主题已经说明结果时，正文留空。否则空一行，再用完整句子说明行为变化。

## 测试

- 公共单元测试、浏览器测试和隔离 HA 测试使用虚拟型号和资源 ID。样例文件放在 `tests/fixtures/`。公共检查所需的设备能力由用例显式传入。
- 校验真实资源时，从源清单和文件目录获取预期的 ID、关联关系、支持平台和文件，检查遗漏、多余和重复项。固定数量断言仅用于受控样例和协议规则。
- 验收测试需要真实资源时，从源清单或安装包中选择兼容资源。没有符合条件的资源时，明确报告缺少的前提条件。
- 真实型号、资源 ID 和设备特有行为的预期保留在设备、蓝图或 Dashboard 专属测试中。新增资源时应无需修改公共断言。
- 测试、夹具和运行器按行为命名。例如 `test_quirk_config.py`、`test_blueprint_import.py`。蓝图测试的文件名主干与 YAML 主干一致。Dashboard 测试的文件名主干与官方模块主干一致。读者应能从名称和源码看出测试覆盖什么。
- 移动测试时保留功能和回归覆盖。同时更新导入、夹具路径和发现入口。只有在确认行为已退役或已有其他测试覆盖后，才删除检查。
- 覆盖率门槛是 `config/testing/coverage_thresholds.json` 和 `config/testing/dashboard_coverage_thresholds.json`。不要降低门槛。

从仓库根目录运行的本地检查：

```sh
python -B -m unittest discover -s extensions/blueprints/tests -t extensions/blueprints
python -m tools.blueprints.run_coverage
npm ci --prefix extensions/dashboard
node tools/dashboard/run_coverage.mjs
python -B -m unittest discover -s tests
npm --prefix frontend test
```

Hub 的 Python 测试需要能导入 Home Assistant 和 ZHA 的环境。浏览器测试需要 Playwright Chromium。两个隔离验收脚本都需要 Docker 和脚本指定的本地 HA 镜像。运行 `pwsh -File tests/ha/run-quirk-restart.ps1` 验证安装、更新和卸载后的重启效果。运行 `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage`，再用 `-Mode yaml` 验证两种 Dashboard 资源模式。两个脚本均可通过 `-HubZip` 复用本地包，Dashboard 脚本还支持 `-ExtensionsZip`。

仅 Hub 使用发布标签。`vX.Y.Z` 必须指向当前 master 顶端，用于发布该提交已构建的安装包。Pages 会核验部署并支持恢复上一份快照。资源选择规则见目录生成。工作流还没运行时，执行上面的本地检查。

CI 同时运行隔离 HA 镜像中的完整 Hub Python 测试及面板类型、规范和 Chromium 检查。手动验收要求当前 master 顶端提交的最新 CI 成功。Pages 与 Hub 发布分别排队。恢复后再次验证，并保留原运行的失败状态。详见[发布检查](development.zh-CN.md#ci-与发布检查)。

Pages 部署前备份线上生产目录及其托管文件。跳过过期的生产提交。只有线上内容持续不一致或文件持续缺失才触发自动回滚。运行环境或网络故障只报告失败，保留当前部署。
