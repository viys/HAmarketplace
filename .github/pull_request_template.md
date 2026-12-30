The PR bot comment posts the Blueprint and Dashboard coverage reports, and a Local ZIP link when a package is built. 机器人评论会贴出蓝图和 Dashboard 覆盖率报告，以及在已打包时给出 Local ZIP 链接。

## Change / 变更内容

- Scope and reason / 范围与原因
- Risk and rollback / 风险及回退方式

## Acceptance / 验收记录

- Full source SHA / 源分支完整 SHA
- CI run / CI 运行链接
- HA version and test device / HA 版本及测试设备
- Test URL or local setup, no secrets / 测试地址或本地配置，不含凭据
- Steps, expected and observed results / 步骤、预期及实际结果
- Tester and date / 验收人及日期

## Maintainer review / 负责人审核

- [ ] Evidence matches the current source SHA. 验收记录对应最新源提交。
- [ ] Review the recorded SHA and separately confirm test evidence. 核对 CI 记录的 SHA，并单独确认测试结果。
- [ ] Approval recorded for this SHA. 已记录本次 SHA 的负责人批准。

Repeat acceptance and review after a push or rebase. 追加提交或变基后重新验收和审核。
