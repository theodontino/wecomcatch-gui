# WCG Fake WeCom

仅供 WCG Accessibility 与 `draft-fill-v1` 合成烟测使用。它使用唯一进程名
`WCGFakeWeCom`、虚构会话和空白输入框；没有发送按钮、回车发送逻辑、网络访问或持久化。

```bash
swift run --package-path tests/fixtures/fake_wecom WCGFakeWeCom
```

测试配置必须把 `application_names` 设为 `["WCGFakeWeCom"]`，避免接触真实企业微信。
