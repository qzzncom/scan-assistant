// Test-only endpoint. No hardware or user settings. The driver provides a
// private SCANNER_HOME with a generated JPEG, then toggles image access.
import Foundation

@main struct AgentTests {
    @MainActor static func main() async {
        let root = URL(fileURLWithPath: ProcessInfo.processInfo.environment["SCANNER_HOME"]!)
        let agent = AgentControl()
        let shell = NativeShell()
        shell.organize("organizeFolder",root.path)
        agent.setEnabled(true)
        precondition(agent.enabled)
        let until = Date().addingTimeInterval(150)
        while Date() < until {
            if FileManager.default.fileExists(atPath: root.appendingPathComponent("stop").path) { break }
            agent.allowImages = FileManager.default.fileExists(atPath: root.appendingPathComponent("images").path)
            shell.organize("poll")
            agent.poll(state: { page in
                var state: [String: Any] = ["ready": true, "folder": "fixture", "phase": "idle",
                    "settings": [String:Any](), "count": 1, "organizer":shell.organizer]
                if page == 1 { state["reviewFile"] = root.appendingPathComponent("page.jpg").path }
                return state
            }, perform: { key, value in
                if key == "organize" { shell.organize(key,value) }
                if key == "organizeApply" { FileManager.default.createFile(atPath: root.appendingPathComponent("applied").path, contents:nil) }
                if key == "primary" { FileManager.default.createFile(atPath: root.appendingPathComponent("accepted").path, contents: nil) }
            })
            try? await Task.sleep(for: .milliseconds(30))
        }
        agent.setEnabled(false)
    }
}
