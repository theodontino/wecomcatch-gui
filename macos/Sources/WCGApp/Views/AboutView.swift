// AboutView.swift - 关于页
// 静态品牌标识与边界说明，无 API 无交互

import SwiftUI

struct AboutView: View {
    private let appMetadata = WCGAppMetadata()

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                // 品牌标识
                HStack(alignment: .top, spacing: 16) {
                    ZStack {
                        RoundedRectangle(cornerRadius: 16)
                            .fill(Color.accentColor.opacity(0.15))
                        Image(systemName: "shield.lefthalf.filled")
                            .font(.system(size: 40))
                            .foregroundColor(.accentColor)
                    }
                    .frame(width: 72, height: 72)

                    VStack(alignment: .leading, spacing: 6) {
                        Text("WeComCatch")
                            .font(.title.bold())
                        Text("非腾讯或企业微信官方产品")
                            .font(.body)
                            .foregroundStyle(.secondary)
                        HStack(spacing: 8) {
                            Pill(text: "Private · Local-first", tone: .green)
                        }
                        .padding(.top, 2)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("版本 \(appMetadata.versionLabel)")
                            Text("编译时间 \(appMetadata.buildTimeLabel)")
                        }
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .padding(.top, 4)
                    }
                    Spacer()
                }
                .padding(24)
                .glassBackground(cornerRadius: 16)

                // 两卡：使用边界 + 下游职责
                HStack(alignment: .top, spacing: 16) {
                    // 使用边界
                    WCGCard {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack(spacing: 8) {
                                Image(systemName: "checkmark.shield")
                                    .foregroundColor(.green)
                                Text("使用边界").font(.headline)
                            }
                            VStack(alignment: .leading, spacing: 8) {
                                BulletLine("只读取本机已加载的会话与消息，整理为本地归档")
                                BulletLine("不破解、注入或读取企业微信内部数据库")
                                BulletLine("除已授权的空白草稿填入外，不发送、不点赞、不回复")
                                BulletLine("默认只监听 127.0.0.1，不与外部服务直接通信")
                            }
                        }
                    }

                    // 下游职责
                    WCGCard {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack(spacing: 8) {
                                Image(systemName: "arrow.triangle.swap")
                                    .foregroundColor(.blue)
                                Text("下游职责").font(.headline)
                            }
                            VStack(alignment: .leading, spacing: 8) {
                                BulletLine("Student Track 负责学生匹配与课次绑定")
                                BulletLine("Student Track 负责二次 LLM 提取与教师复核")
                                BulletLine("WCG 只写中转包，不写回执")
                                BulletLine("包不可变；同一编号不同哈希视为冲突")
                            }
                        }
                    }
                }

                WCGCard {
                    VStack(alignment: .leading, spacing: 10) {
                        Text("Agent 与命令行").font(.headline)
                        Text("归档证据支持只读检索与整理；候选确认、发布和恢复默认预演，明确确认后才执行本地写入。请先打开本应用，再运行命令。")
                            .foregroundStyle(.secondary)
                        Text("\"\(Bundle.main.bundleURL.appendingPathComponent("Contents/MacOS/wcg-agent").path)\" capabilities")
                            .font(.caption.monospaced())
                            .textSelection(.enabled)
                        Text("用 --help 发现全部命令；skill 说明位于应用的 Contents/Resources/AgentSkill/SKILL.md。")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }

                // 第三方工具须知
                AmberBanner(
                    text: "第三方工具须知",
                    description: "WeComCatch 是本地优先的辅助归档工具，不替代企业微信官方客户端，也不对企微后续版本变更承担责任。使用前请确认符合所在组织的数据合规要求。"
                )
            }
            .padding(24)
        }
    }
}

/// 无序列表行：圆点 + 文字
private struct BulletLine: View {
    let text: String

    init(_ text: String) {
        self.text = text
    }

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Text("·")
                .font(.body.bold())
                .foregroundStyle(.secondary)
            Text(text)
                .font(.body)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}
