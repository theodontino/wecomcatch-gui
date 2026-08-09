# WCG Fake WeCom

仅供 WCG Accessibility、`draft-fill-v1` 与 `restore-unread-v1` 合成烟测使用。它使用
唯一进程名 `WCGFakeWeCom`、虚构会话、可恢复的合成未读标记和空白输入框；没有发送
按钮、回车发送逻辑、网络访问或持久化。

```bash
swift run --package-path tests/fixtures/fake_wecom WCGFakeWeCom
```

测试配置必须把 `application_names` 设为 `["WCGFakeWeCom"]`，避免接触真实企业微信。

默认烟测覆盖前缀扫描、草稿保护和未读恢复；设置 `WCG_FAKE_REORDER_ONCE=1` 会额外
触发一次同数量会话重排，验证原生扫描在快照不一致时拒绝写入混合结果。
