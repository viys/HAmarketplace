# Hub tests

Run these commands from the Hub repository root. Catalog projection tests build a schema 1 sample in `support/catalog_sample.py`. Unit tests live in `unit/`.

| Coverage | Command |
| --- | --- |
| Catalog load, Blueprint import, Quirk configuration and lifecycle | `python -B -m unittest discover -s tests` in a Home Assistant environment with ZHA dependencies |
| Hub UI | `npm --prefix frontend ci`, `npm --prefix frontend run build`, then `npm --prefix frontend test`. The command discovers `tests/browser/**/*.test.mjs`. Shared launch helpers live in `tests/browser/common/`. The browser tests use Playwright Chromium. |
| Hub Dashboard resource management | Run `pwsh -File tests/ha/run-dashboard-cards.ps1 -Mode storage` and repeat with `-Mode yaml`. Both select a SONOFF module with a compatible device binding from the working tree or a trusted `-ExtensionsZip <path>`. Only Hub operations and HA resources are tested. |
| Quirk installation, update and removal | Run `pwsh -File tests/ha/run-quirk-restart.ps1` to check native cluster changes across three Home Assistant restarts. |

Both runners accept `-HubZip <path>` to test an existing build. See the [development guide](../docs/development.md) for the required Docker image and browser setup. The runners in `ha/` start isolated Home Assistant containers. Blueprint, Dashboard, and catalog packaging checks are listed in [Contributing](../CONTRIBUTING.md), not in this file.
