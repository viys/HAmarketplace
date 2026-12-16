# Sonoff Device Hub 开发指南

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

## 运行测试

| 测试 | 运行方式和覆盖范围 |
| --- | --- |
| 前端静态检查 | `npm --prefix frontend run typecheck` 和 `npm --prefix frontend run lint`，分别检查类型和 lint。 |
| 面板浏览器测试 | 构建后运行 `npm --prefix frontend test`。通过 Playwright Chromium 和模拟 HA 响应验证设备列表、目录来源和面板操作。 |
| Python 单元测试 | 在有 HA 和 ZHA 依赖的环境中运行 `python -B -m unittest discover -s tests`。覆盖目录刷新与缓存、设备匹配、Blueprint、Quirk、Dashboard 卡片和诊断。 |
| Quirk 隔离 HA 验收 | 运行 `pwsh -File tests/ha/run-quirk-restart.ps1`。需要 PowerShell、Chrome、可用的 Docker 和脚本指定的本地 HA 镜像。脚本在本机端口 `18130` 启动测试容器，覆盖 Quirk 跨 HA 重启的流程。 |
| Dashboard 隔离 HA 验收 | 脚本入口为 `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage` 和 `-Mode yaml`。当前脚本仍读取 `extensions/dashboard/upstream/trv-schedule-card.json` 与 `extensions/devices/trv-zbl.json`，这两个文件不在当前目录中。两种模式都需等测试夹具迁移后再作为验收入口。 |

Python 测试数据和断言主要在 [`tests/support/`](../../tests/support) 与 [`tests/unit/`](../../tests/unit)，隔离 HA 脚本和测试夹具在 [`tests/ha/`](../../tests/ha)。面板模拟测试、隔离 HA 验收和真机试用应分别记录结果。

## 扩展检查

目录契约在 [`custom_components/sonoff_device_hub/catalog/`](../../custom_components/sonoff_device_hub/catalog)。覆盖率门槛和 Python 测试依赖在 [`config/testing/`](../../config/testing)。

从仓库根目录生成目录。把 `OWNER/REPO` 换成目录要引用的仓库。

```sh
python -m pip install -r config/testing/requirements.txt
python tools/catalog/generate_catalog.py --repository OWNER/REPO --ref master --output build/catalog.json
```

这条命令读取当前工作树。访问不到 GitHub 时，第三方卡片仍保留条目，下载地址和版本留空。在 Hub 中打开 **More actions → Catalog source → Paste JSON**，粘贴 `build/catalog.json`，再选择 **Validate and save**，可以预览设备匹配。要从该来源安装，目录中的扩展地址必须能从 Home Assistant 访问。

蓝图覆盖率、Dashboard 覆盖率和 Catalog 测试从仓库根目录运行，命令见[贡献指南](CONTRIBUTING.zh-CN.md)。
