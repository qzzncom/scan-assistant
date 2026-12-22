import SwiftUI

/// The app, not the MCP client, owns the camera and chooses which file may be read.
@MainActor
final class AgentControl: ObservableObject {
    @Published private(set) var enabled = false
    @Published var allowImages = false
    @Published var problem = ""
    private var handle: OpaquePointer?

    func setEnabled(_ value: Bool) {
        problem = ""
        if !value {
            if let handle { scanner_agent_stop(handle) }
            handle = nil
            allowImages = false
        } else if handle == nil {
            handle = scanner_agent_start()
            if handle == nil { problem = L("无法启用，请检查其他扫描窗口是否已开启 MCP。") }
        }
        enabled = handle != nil
    }
    deinit { if let handle { scanner_agent_stop(handle) } }

    func poll(state: (Int) -> [String: Any], perform: (String, Any) -> Void) {
        guard let handle else { return }
        let page = Int(scanner_agent_pending(handle))
        guard page >= 0 else { return }
        defer { scanner_agent_finish(handle) }
        var snapshot = state(page)
        snapshot["allowImages"] = allowImages
        let data = (try? JSONSerialization.data(withJSONObject: snapshot)) ?? Data("null".utf8)
        guard let raw = String(decoding: data, as: UTF8.self).withCString({ scanner_agent_prepare(handle, $0) })
        else { return }
        defer { scanner_free_string(raw) }
        guard let actions = try? JSONSerialization.jsonObject(with: Data(String(cString: raw).utf8)) as? [[Any]]
        else { return }
        for action in actions {
            if action.count == 2, let key = action[0] as? String { perform(key, action[1]) }
        }
    }
}

struct AgentAccessView: View {
    @ObservedObject var agent: AgentControl
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(L("智能体控制")).font(.headline)
            Toggle(L("允许本机 MCP 控制扫描"), isOn: Binding(get: { agent.enabled }, set: agent.setEnabled))
            Text(L("本机同一用户的智能体可拍摄、调整设置、检查成片和导出 PDF。关闭窗口后权限失效。"))
                .foregroundStyle(.secondary)
            Divider()
            Toggle(L("允许查看成片缩略图"), isOn: $agent.allowImages).disabled(!agent.enabled)
            Text(L("默认仅返回质量指标。开启后，智能体可按页请求图片，图片可能随对话发送给模型服务商。"))
                .foregroundStyle(.secondary)
            if !agent.problem.isEmpty { Text(agent.problem).foregroundStyle(.red) }
        }
        .fixedSize(horizontal: false, vertical: true).padding(16).frame(width: 326)
    }
}
