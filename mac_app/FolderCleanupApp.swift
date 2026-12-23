import AppKit
import Combine
import Foundation
import SwiftUI

// MARK: - Codable Models

struct LLMConfigModel: Codable {
    var provider: String
    var model: String
    var apiKeyEnv: String?
    var baseUrl: String?
    var enabled: Bool
    var hasApiKey: Bool
    var apiKeyMasked: String

    enum CodingKeys: String, CodingKey {
        case provider
        case model
        case apiKeyEnv = "api_key_env"
        case baseUrl = "base_url"
        case enabled
        case hasApiKey = "has_api_key"
        case apiKeyMasked = "api_key_masked"
    }
}

struct AppConfigModel: Codable {
    var profile: String
    var smartsortCategories: [String]
    var watchedFolders: [String]
    var readFileContents: Bool
    var organizeExistingFolders: Bool
    var duplicateAction: String
    var autoCleanupEnabled: Bool
    var launchAtLogin: Bool
    var llm: LLMConfigModel

    enum CodingKeys: String, CodingKey {
        case profile
        case smartsortCategories = "smartsort_categories"
        case watchedFolders = "watched_folders"
        case readFileContents = "read_file_contents"
        case organizeExistingFolders = "organize_existing_folders"
        case duplicateAction = "duplicate_action"
        case autoCleanupEnabled = "auto_cleanup_enabled"
        case launchAtLogin = "launch_at_login"
        case llm
    }
}

struct LastRunModel: Codable {
    var ranAt: String
    var moves: Int
    var trashes: Int
    var warnings: [String]?

    enum CodingKeys: String, CodingKey {
        case ranAt = "ran_at"
        case moves
        case trashes
        case warnings
    }
}

struct ManifestItemModel: Codable, Identifiable {
    var id: String { "\(source)->\(destination)" }
    var action: String
    var name: String
    var source: String
    var destination: String
    var targetFolder: String
    var existsAtDest: Bool

    enum CodingKeys: String, CodingKey {
        case action
        case name
        case source
        case destination
        case targetFolder = "target_folder"
        case existsAtDest = "exists_at_dest"
    }
}

struct ManifestSummaryModel: Codable, Identifiable {
    var id: String { manifestPath }
    var manifestPath: String
    var filename: String
    var root: String
    var mode: String
    var appliedAt: String
    var movesCount: Int
    var trashesCount: Int
    var canUndo: Bool
    var items: [ManifestItemModel]

    enum CodingKeys: String, CodingKey {
        case manifestPath = "manifest_path"
        case filename
        case root
        case mode
        case appliedAt = "applied_at"
        case movesCount = "moves_count"
        case trashesCount = "trashes_count"
        case canUndo = "can_undo"
        case items
    }
}

struct RunHistoryTargetResult: Codable {
    var target: String
    var mode: String
    var moves: Int
    var trashes: Int
    var manifest: String?
}

struct RunHistoryEntry: Codable, Identifiable {
    var id: String { ranAt }
    var ranAt: String
    var moves: Int
    var trashes: Int
    var warnings: [String]?
    var results: [RunHistoryTargetResult]?

    enum CodingKeys: String, CodingKey {
        case ranAt = "ran_at"
        case moves
        case trashes
        case warnings
        case results
    }
}

struct StatusPayload: Codable {
    var dataDir: String
    var configPath: String
    var config: AppConfigModel
    var launchAgentInstalled: Bool
    var lastRun: LastRunModel?
    var manifests: [ManifestSummaryModel]
    var runHistory: [RunHistoryEntry]?

    enum CodingKeys: String, CodingKey {
        case dataDir = "data_dir"
        case configPath = "config_path"
        case config
        case launchAgentInstalled = "launch_agent_installed"
        case lastRun = "last_run"
        case manifests
        case runHistory = "run_history"
    }
}

struct RunNowResponse: Codable {
    var status: String
    var ranAt: String
    var moves: Int
    var trashes: Int
    var warnings: [String]

    enum CodingKeys: String, CodingKey {
        case status
        case ranAt = "ran_at"
        case moves
        case trashes
        case warnings
    }
}

struct UndoResponse: Codable {
    var status: String
    var restored: Int
}

// MARK: - LaunchAgent Management

enum LaunchAgentManager {
    static let dailyLabel = "com.foldercleanup.app"
    static let loginLabel = "com.foldercleanup.ui"

    static var launchAgentsDir: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/LaunchAgents", isDirectory: true)
    }

    static var dailyPlistURL: URL {
        launchAgentsDir.appendingPathComponent("\(dailyLabel).plist")
    }

    static var loginPlistURL: URL {
        launchAgentsDir.appendingPathComponent("\(loginLabel).plist")
    }

    static func setDailyAutoCleanup(enabled: Bool, enginePath: String, dataDir: String) throws {
        try FileManager.default.createDirectory(at: launchAgentsDir, withIntermediateDirectories: true)
        let uid = getuid()
        if !enabled {
            _ = runLaunchctl(["bootout", "gui/\(uid)", dailyPlistURL.path])
            if FileManager.default.fileExists(atPath: dailyPlistURL.path) {
                try FileManager.default.removeItem(at: dailyPlistURL)
            }
            return
        }

        let logDir = URL(fileURLWithPath: dataDir).appendingPathComponent("logs", isDirectory: true)
        try FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let plist: [String: Any] = [
            "Label": dailyLabel,
            "ProgramArguments": [
                enginePath,
                "schedule-run",
                "--data-dir", dataDir,
                "--delay-minutes", "15",
            ],
            "RunAtLoad": true,
            "StartInterval": 900,
            "StandardOutPath": logDir.appendingPathComponent("cleanup.log").path,
            "StandardErrorPath": logDir.appendingPathComponent("cleanup.err.log").path,
        ]
        let data = try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
        try data.write(to: dailyPlistURL, options: .atomic)
        _ = runLaunchctl(["bootout", "gui/\(uid)", dailyPlistURL.path])
        _ = runLaunchctl(["bootstrap", "gui/\(uid)", dailyPlistURL.path])
    }

    static func setLaunchAtLogin(enabled: Bool) throws {
        try FileManager.default.createDirectory(at: launchAgentsDir, withIntermediateDirectories: true)
        let uid = getuid()
        if !enabled {
            _ = runLaunchctl(["bootout", "gui/\(uid)", loginPlistURL.path])
            if FileManager.default.fileExists(atPath: loginPlistURL.path) {
                try FileManager.default.removeItem(at: loginPlistURL)
            }
            return
        }
        guard let execPath = Bundle.main.executablePath else { return }
        let plist: [String: Any] = [
            "Label": loginLabel,
            "ProgramArguments": [execPath],
            "RunAtLoad": true,
        ]
        let data = try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0)
        try data.write(to: loginPlistURL, options: .atomic)
    }

    private static func runLaunchctl(_ args: [String]) -> Int32 {
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        proc.arguments = args
        proc.standardOutput = Pipe()
        proc.standardError = Pipe()
        do {
            try proc.run()
            proc.waitUntilExit()
            return proc.terminationStatus
        } catch {
            return -1
        }
    }
}

// MARK: - Engine Bridge & ViewModel

final class FolderCleanupViewModel: ObservableObject {
    @Published var status: StatusPayload?
    @Published var isBusy = false
    @Published var busyMessage = ""
    @Published var bannerMessage: String?
    @Published var bannerIsError = false
    @Published var selectedTab: AppTab = .status
    @Published var menuBarStatusText: String?

    var onUserInteraction: (() -> Void)?
    private var menuBarResetWorkItem: DispatchWorkItem?
    private var lastKnownRunAt: String?

    // Editable settings state
    @Published var categories: [String] = []
    @Published var watchedDownloads = true
    @Published var watchedDesktop = true
    @Published var readFileContents = true
    @Published var organizeExistingFolders = false
    @Published var duplicateAction = "review"
    @Published var autoCleanupEnabled = false
    @Published var launchAtLogin = true
    @Published var aiEnabled = true
    @Published var llmProvider = "gemini"
    @Published var llmModel = "gemini-3.8-flash"
    @Published var llmBaseUrl = ""
    @Published var newApiKeyInput = ""
    @Published var hasApiKey = false
    @Published var apiKeyMasked = ""

    enum AppTab: String, CaseIterable {
        case status = "Status"
        case history = "History"
        case settings = "Settings"
    }

    var engineURL: URL {
        Bundle.main.bundleURL
            .appendingPathComponent("Contents/Resources/engine/cleanup-engine")
    }

    var seedConfigURL: URL? {
        let url = Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/seed_config.json")
        return FileManager.default.fileExists(atPath: url.path) ? url : nil
    }

    var dataDirURL: URL {
        let appSup = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        return appSup.appendingPathComponent("FolderCleanup", isDirectory: true)
    }

    init() {
        refreshStatus()
    }

    func refreshStatus() {
        var args = ["status-json", "--data-dir", dataDirURL.path]
        if let seed = seedConfigURL {
            args += ["--seed-config", seed.path]
        }
        runEngine(args: args, stdinData: nil) { result in
            switch result {
            case .success(let data):
                do {
                    let payload = try JSONDecoder().decode(StatusPayload.self, from: data)
                    self.applyPayload(payload)
                } catch {
                    self.showBanner("Failed to read status: \(error.localizedDescription)", isError: true)
                }
            case .failure(let err):
                self.showBanner(err.localizedDescription, isError: true)
            }
        }
    }

    private func applyPayload(_ payload: StatusPayload) {
        let previousRunAt = self.lastKnownRunAt
        if let newRun = payload.lastRun {
            self.lastKnownRunAt = newRun.ranAt
            if let prev = previousRunAt, prev != newRun.ranAt, !self.isBusy {
                let total = newRun.moves + newRun.trashes
                self.showMenuBarSuccess(total > 0 ? " ✓ Cleaned \(total)" : " ✓ Tidy")
            }
        }
        self.status = payload
        let cfg = payload.config
        self.categories = cfg.smartsortCategories
        self.watchedDownloads = cfg.watchedFolders.contains { $0.caseInsensitiveCompare("Downloads") == .orderedSame }
        self.watchedDesktop = cfg.watchedFolders.contains { $0.caseInsensitiveCompare("Desktop") == .orderedSame }
        self.readFileContents = cfg.readFileContents
        self.organizeExistingFolders = cfg.organizeExistingFolders
        self.duplicateAction = cfg.duplicateAction
        self.autoCleanupEnabled = payload.launchAgentInstalled || cfg.autoCleanupEnabled
        self.launchAtLogin = cfg.launchAtLogin
        self.aiEnabled = cfg.llm.enabled
        self.llmProvider = cfg.llm.provider
        self.llmModel = cfg.llm.model
        self.llmBaseUrl = cfg.llm.baseUrl ?? ""
        self.hasApiKey = cfg.llm.hasApiKey
        self.apiKeyMasked = cfg.llm.apiKeyMasked
    }

    func toggleAutoCleanup(_ newValue: Bool) {
        autoCleanupEnabled = newValue
        do {
            try LaunchAgentManager.setDailyAutoCleanup(
                enabled: newValue,
                enginePath: engineURL.path,
                dataDir: dataDirURL.path
            )
            savePatch(["auto_cleanup_enabled": newValue])
            showBanner(newValue ? "Daily auto-cleanup enabled (runs 15 min after wake)." : "Daily auto-cleanup paused.", isError: false)
        } catch {
            autoCleanupEnabled = !newValue
            showBanner("Could not update schedule: \(error.localizedDescription)", isError: true)
        }
    }

    func toggleWatchedFolders() {
        var folders: [String] = []
        if watchedDownloads { folders.append("Downloads") }
        if watchedDesktop { folders.append("Desktop") }
        savePatch(["watched_folders": folders])
    }

    func cleanNow() {
        guard !isBusy else { return }
        isBusy = true
        busyMessage = "Reading files & organizing..."
        var args = ["run-now-json", "--data-dir", dataDirURL.path]
        if let seed = seedConfigURL {
            args += ["--seed-config", seed.path]
        }
        runEngine(args: args, stdinData: nil) { result in
            self.isBusy = false
            self.busyMessage = ""
            switch result {
            case .success(let data):
                if let resp = try? JSONDecoder().decode(RunNowResponse.self, from: data) {
                    self.lastKnownRunAt = resp.ranAt
                    let total = resp.moves + resp.trashes
                    self.showMenuBarSuccess(total > 0 ? " ✓ Cleaned \(total)" : " ✓ Tidy")
                    if let warn = resp.warnings.first {
                        self.showBanner("Cleaned \(resp.moves) moved, \(resp.trashes) trashed (\(warn))", isError: false)
                    } else {
                        self.showBanner("Cleaned \(resp.moves) moved, \(resp.trashes) duplicates trashed.", isError: false)
                    }
                }
                self.refreshStatus()
            case .failure(let err):
                self.showBanner("Cleanup failed: \(err.localizedDescription)", isError: true)
            }
        }
    }

    func undoManifest(_ manifestPath: String) {
        guard !isBusy else { return }
        isBusy = true
        busyMessage = "Restoring files..."
        runEngine(args: ["undo-json", "--manifest", manifestPath], stdinData: nil) { result in
            self.isBusy = false
            self.busyMessage = ""
            switch result {
            case .success(let data):
                let count = (try? JSONDecoder().decode(UndoResponse.self, from: data))?.restored ?? 0
                self.showBanner("Restored \(count) item(s) to their original spot.", isError: false)
                self.refreshStatus()
            case .failure(let err):
                self.showBanner("Undo failed: \(err.localizedDescription)", isError: true)
            }
        }
    }

    func fixItemFolder(item: ManifestItemModel, rootDir: String, newFolder: String) {
        let trimmed = newFolder.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        var args = [
            "learn",
            "--file", item.name,
            "--folder", trimmed,
            "--data-dir", dataDirURL.path,
            "--json",
        ]
        if item.existsAtDest {
            args += ["--current-path", item.destination, "--root-dir", rootDir]
        }
        runEngine(args: args, stdinData: nil) { result in
            switch result {
            case .success:
                self.showBanner("Learned: \(item.name) → \(trimmed)/", isError: false)
                self.refreshStatus()
            case .failure(let err):
                self.showBanner("Could not save rule: \(err.localizedDescription)", isError: true)
            }
        }
    }

    func saveAllSettings(clearApiKey: Bool = false) {
        var folders: [String] = []
        if watchedDownloads { folders.append("Downloads") }
        if watchedDesktop { folders.append("Desktop") }

        var llmPatch: [String: Any] = [
            "provider": llmProvider,
            "model": llmModel.trimmingCharacters(in: .whitespacesAndNewlines),
            "base_url": llmBaseUrl.trimmingCharacters(in: .whitespacesAndNewlines),
            "enabled": aiEnabled,
        ]
        if clearApiKey {
            llmPatch["clear_api_key"] = true
        } else {
            let trimmedKey = newApiKeyInput.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmedKey.isEmpty {
                llmPatch["api_key"] = trimmedKey
            }
        }

        do {
            try LaunchAgentManager.setLaunchAtLogin(enabled: launchAtLogin)
        } catch {
            showBanner("Login setting warning: \(error.localizedDescription)", isError: true)
        }

        savePatch([
            "smartsort_categories": categories,
            "watched_folders": folders,
            "read_file_contents": readFileContents,
            "organize_existing_folders": organizeExistingFolders,
            "duplicate_action": duplicateAction,
            "launch_at_login": launchAtLogin,
            "llm": llmPatch,
        ]) {
            self.newApiKeyInput = ""
            self.showBanner("Settings saved.", isError: false)
        }
    }

    func savePatch(_ patch: [String: Any], onSuccess: (() -> Void)? = nil) {
        guard let body = try? JSONSerialization.data(withJSONObject: patch) else { return }
        var args = ["save-config-json", "--data-dir", dataDirURL.path]
        if let seed = seedConfigURL {
            args += ["--seed-config", seed.path]
        }
        runEngine(args: args, stdinData: body) { result in
            switch result {
            case .success(let data):
                if let payload = try? JSONDecoder().decode(StatusPayload.self, from: data) {
                    self.applyPayload(payload)
                }
                onSuccess?()
            case .failure(let err):
                self.showBanner("Failed saving settings: \(err.localizedDescription)", isError: true)
            }
        }
    }

    func showMenuBarSuccess(_ text: String, duration: TimeInterval = 15) {
        menuBarResetWorkItem?.cancel()
        menuBarStatusText = text
        let work = DispatchWorkItem { [weak self] in
            self?.menuBarStatusText = nil
        }
        menuBarResetWorkItem = work
        DispatchQueue.main.asyncAfter(deadline: .now() + duration, execute: work)
    }

    func clearMenuBarSuccess() {
        menuBarResetWorkItem?.cancel()
        menuBarStatusText = nil
    }

    func showBanner(_ msg: String, isError: Bool) {
        bannerMessage = msg
        bannerIsError = isError
    }

    private func runEngine(
        args: [String],
        stdinData: Data?,
        completion: @escaping (Result<Data, Error>) -> Void
    ) {
        let exec = engineURL
        DispatchQueue.global(qos: .userInitiated).async {
            guard FileManager.default.isExecutableFile(atPath: exec.path) else {
                DispatchQueue.main.async {
                    completion(.failure(NSError(domain: "FolderCleanup", code: 1, userInfo: [
                        NSLocalizedDescriptionKey: "Bundled engine not found at \(exec.path)"
                    ])))
                }
                return
            }

            let proc = Process()
            proc.executableURL = exec
            proc.arguments = args
            let outPipe = Pipe()
            let errPipe = Pipe()
            proc.standardOutput = outPipe
            proc.standardError = errPipe

            if let stdinData = stdinData {
                let inPipe = Pipe()
                proc.standardInput = inPipe
                do {
                    try proc.run()
                    inPipe.fileHandleForWriting.write(stdinData)
                    try inPipe.fileHandleForWriting.close()
                } catch {
                    DispatchQueue.main.async { completion(.failure(error)) }
                    return
                }
            } else {
                do {
                    try proc.run()
                } catch {
                    DispatchQueue.main.async { completion(.failure(error)) }
                    return
                }
            }

            let outData = outPipe.fileHandleForReading.readDataToEndOfFile()
            let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
            proc.waitUntilExit()

            DispatchQueue.main.async {
                if proc.terminationStatus == 0 {
                    completion(.success(outData))
                } else {
                    let errStr = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "Unknown engine error"
                    completion(.failure(NSError(domain: "FolderCleanup", code: Int(proc.terminationStatus), userInfo: [
                        NSLocalizedDescriptionKey: errStr.isEmpty ? "Engine exited with code \(proc.terminationStatus)" : errStr
                    ])))
                }
            }
        }
    }
}

// MARK: - SwiftUI Popover Views

struct PopoverRootView: View {
    @ObservedObject var vm: FolderCleanupViewModel

    var body: some View {
        VStack(spacing: 0) {
            // Header
            VStack(spacing: 10) {
                HStack(spacing: 10) {
                    Image(systemName: "folder.badge.gearshape")
                        .font(.system(size: 20, weight: .semibold))
                        .foregroundStyle(.white)
                        .frame(width: 36, height: 36)
                        .background(Color.accentColor, in: RoundedRectangle(cornerRadius: 8))

                    VStack(alignment: .leading, spacing: 2) {
                        Text("Folder Cleanup")
                            .font(.title3.weight(.semibold))
                        Text(vm.autoCleanupEnabled ? "Daily auto-cleanup is ON" : "Auto-cleanup is OFF")
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }

                    Spacer()

                    Text(vm.hasApiKey && vm.aiEnabled ? "AI Ready" : "Offline Rules")
                        .font(.callout.weight(.medium))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4)
                        .background(
                            (vm.hasApiKey && vm.aiEnabled ? Color.green : Color.orange).opacity(0.15),
                            in: Capsule()
                        )
                        .foregroundStyle(vm.hasApiKey && vm.aiEnabled ? .green : .orange)
                }

                Picker("", selection: $vm.selectedTab) {
                    ForEach(FolderCleanupViewModel.AppTab.allCases, id: \.self) { tab in
                        Text(tab.rawValue).tag(tab)
                    }
                }
                .pickerStyle(.segmented)
                .controlSize(.large)
            }
            .padding(16)

            Divider()

            if let msg = vm.bannerMessage {
                HStack(spacing: 8) {
                    Image(systemName: vm.bannerIsError ? "exclamationmark.triangle.fill" : "checkmark.circle.fill")
                        .foregroundStyle(vm.bannerIsError ? .red : .green)
                    Text(msg)
                        .font(.callout)
                        .lineLimit(3)
                    Spacer()
                    Button {
                        vm.bannerMessage = nil
                    } label: {
                        Image(systemName: "xmark")
                            .font(.callout)
                    }
                    .buttonStyle(.plain)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 10)
                .background((vm.bannerIsError ? Color.red : Color.green).opacity(0.08))
                Divider()
            }

            // Tab Body
            ScrollView {
                switch vm.selectedTab {
                case .status:
                    StatusTabView(vm: vm)
                case .history:
                    HistoryTabView(vm: vm)
                case .settings:
                    SettingsTabView(vm: vm)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            Divider()

            // Footer
            HStack {
                Text("Runs locally on this Mac")
                    .font(.callout)
                    .foregroundStyle(.secondary)
                Spacer()
                Button("Refresh") { vm.refreshStatus() }
                    .buttonStyle(.plain)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                Text("•").foregroundStyle(.quaternary)
                Button("Quit") { NSApplication.shared.terminate(nil) }
                    .buttonStyle(.plain)
                    .font(.callout)
                    .foregroundStyle(.secondary)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)
        }
        .frame(width: 440, height: 560)
        .simultaneousGesture(
            TapGesture().onEnded {
                vm.onUserInteraction?()
            }
        )
    }
}

struct StatusTabView: View {
    @ObservedObject var vm: FolderCleanupViewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            // Auto-Cleanup Master Toggle
            Toggle(isOn: Binding(
                get: { vm.autoCleanupEnabled },
                set: { vm.toggleAutoCleanup($0) }
            )) {
                VStack(alignment: .leading, spacing: 3) {
                    Text("Auto-Cleanup Daily")
                        .font(.headline)
                    Text("Runs once per day, 15 min after Mac wakes")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            .toggleStyle(.switch)
            .padding(14)
            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))

            // Watched Folders
            VStack(alignment: .leading, spacing: 8) {
                Text("FOLDERS TO KEEP TIDY")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(.secondary)

                HStack(spacing: 10) {
                    Toggle("Downloads", isOn: Binding(
                        get: { vm.watchedDownloads },
                        set: { vm.watchedDownloads = $0; vm.toggleWatchedFolders() }
                    ))
                    .toggleStyle(.checkbox)
                    .font(.body)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
                    .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 8))

                    Toggle("Desktop", isOn: Binding(
                        get: { vm.watchedDesktop },
                        set: { vm.watchedDesktop = $0; vm.toggleWatchedFolders() }
                    ))
                    .toggleStyle(.checkbox)
                    .font(.body)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(12)
                    .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
                }
            }

            // Last Cleanup Summary
            VStack(alignment: .leading, spacing: 5) {
                if let last = vm.status?.lastRun {
                    HStack {
                        Text("Last cleaned \(formatISO(last.ranAt))")
                            .font(.headline)
                        Spacer()
                        Text("Done")
                            .font(.callout.weight(.semibold))
                            .foregroundStyle(.green)
                    }
                    Text("\(last.moves) organized into folders • \(last.trashes) exact duplicates → Trash")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                } else {
                    Text("No cleanups run yet")
                        .font(.headline)
                    Text("Click Clean Now below to preview & organize with 1-click Undo.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))

            // Primary Actions
            HStack(spacing: 10) {
                Button {
                    vm.cleanNow()
                } label: {
                    HStack(spacing: 8) {
                        if vm.isBusy {
                            ProgressView().controlSize(.small)
                        }
                        Text(vm.isBusy ? vm.busyMessage : "Clean Now")
                            .font(.body.weight(.semibold))
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 7)
                }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .disabled(vm.isBusy || (!vm.watchedDownloads && !vm.watchedDesktop))

                if let latestUndoable = vm.status?.manifests.first(where: { $0.canUndo }) {
                    Button("Undo Last") {
                        vm.undoManifest(latestUndoable.manifestPath)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.large)
                    .disabled(vm.isBusy)
                }
            }
        }
        .padding(16)
    }

    private func formatISO(_ raw: String) -> String {
        let parser = ISO8601DateFormatter()
        parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let date = parser.date(from: raw) ?? ISO8601DateFormatter().date(from: raw)
        guard let date else { return raw }
        let rel = RelativeDateTimeFormatter()
        rel.unitsStyle = .short
        return rel.localizedString(for: date, relativeTo: Date())
    }
}

struct HistoryTabView: View {
    @ObservedObject var vm: FolderCleanupViewModel
    @State private var expandedManifests: Set<String> = []
    @State private var customFolderPromptItem: ManifestItemModel?
    @State private var customFolderRoot = ""
    @State private var customFolderName = ""

    var body: some View {
        let manifests = vm.status?.manifests ?? []
        let emptyRuns = (vm.status?.runHistory ?? []).filter { $0.moves == 0 && $0.trashes == 0 }

        VStack(alignment: .leading, spacing: 12) {
            if !manifests.isEmpty || !emptyRuns.isEmpty {
                ForEach(manifests) { manifest in
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            VStack(alignment: .leading, spacing: 3) {
                                Text("\(URL(fileURLWithPath: manifest.root).lastPathComponent) — \(shortDate(manifest.appliedAt))")
                                    .font(.headline)
                                Text("\(manifest.movesCount) moved • \(manifest.trashesCount) duplicates trashed")
                                    .font(.callout)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button(manifest.canUndo ? "Undo" : "Restored") {
                                vm.undoManifest(manifest.manifestPath)
                            }
                            .buttonStyle(.bordered)
                            .disabled(!manifest.canUndo || vm.isBusy)
                        }

                        if !manifest.items.isEmpty {
                            Button {
                                if expandedManifests.contains(manifest.id) {
                                    expandedManifests.remove(manifest.id)
                                } else {
                                    expandedManifests.insert(manifest.id)
                                }
                            } label: {
                                Label(
                                    expandedManifests.contains(manifest.id) ? "Hide files" : "Review / Fix folders (\(manifest.items.count))",
                                    systemImage: expandedManifests.contains(manifest.id) ? "chevron.up" : "chevron.down"
                                )
                                .font(.callout)
                                .foregroundStyle(Color.accentColor)
                            }
                            .buttonStyle(.plain)

                            if expandedManifests.contains(manifest.id) {
                                Divider()
                                ForEach(manifest.items) { item in
                                    HStack(spacing: 8) {
                                        Text(item.name)
                                            .font(.callout)
                                            .lineLimit(1)
                                            .truncationMode(.middle)
                                        Spacer()
                                        if item.action == "move" {
                                            Menu(item.targetFolder.isEmpty ? "Move" : item.targetFolder) {
                                                ForEach(vm.categories, id: \.self) { cat in
                                                    Button(cat) {
                                                        vm.fixItemFolder(item: item, rootDir: manifest.root, newFolder: cat)
                                                    }
                                                }
                                                Divider()
                                                Button("Custom Folder...") {
                                                    customFolderPromptItem = item
                                                    customFolderRoot = manifest.root
                                                    customFolderName = ""
                                                }
                                            }
                                            .menuStyle(.borderlessButton)
                                            .font(.callout)
                                            .frame(maxWidth: 165, alignment: .trailing)
                                        } else {
                                            Text("Trash")
                                                .font(.callout)
                                                .foregroundStyle(.secondary)
                                        }
                                    }
                                }
                            }
                        }
                    }
                    .padding(12)
                    .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                }

                ForEach(emptyRuns) { run in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("Cleanup check — \(shortDate(run.ranAt))")
                                .font(.headline)
                            Text("Already tidy (0 loose files to move)")
                                .font(.callout)
                                .foregroundStyle(.secondary)
                        }
                        Spacer()
                        Text("Tidy")
                            .font(.callout)
                            .foregroundStyle(.green)
                    }
                    .padding(12)
                    .background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 10))
                }
            } else {
                VStack(spacing: 8) {
                    Image(systemName: "clock.arrow.circlepath")
                        .font(.title)
                        .foregroundStyle(.secondary)
                    Text("No cleanup history yet")
                        .font(.headline)
                    Text("Every cleanup saves an undo manifest so you can restore anything in 1 click.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .multilineTextAlignment(.center)
                }
                .frame(maxWidth: .infinity)
                .padding(.vertical, 40)
            }
        }
        .padding(16)
        .alert("Move to Custom Folder", isPresented: Binding(
            get: { customFolderPromptItem != nil },
            set: { if !$0 { customFolderPromptItem = nil } }
        )) {
            TextField("Folder name (e.g. Recipes)", text: $customFolderName)
            Button("Save & Move") {
                if let item = customFolderPromptItem {
                    vm.fixItemFolder(item: item, rootDir: customFolderRoot, newFolder: customFolderName)
                }
                customFolderPromptItem = nil
            }
            Button("Cancel", role: .cancel) {
                customFolderPromptItem = nil
            }
        } message: {
            Text("Future files with this name will also go to this folder.")
        }
    }

    private func shortDate(_ raw: String) -> String {
        let parser = ISO8601DateFormatter()
        parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let date = parser.date(from: raw) ?? ISO8601DateFormatter().date(from: raw)
        guard let date else { return raw }
        let df = DateFormatter()
        df.dateStyle = .short
        df.timeStyle = .short
        return df.string(from: date)
    }
}

struct SettingsTabView: View {
    @ObservedObject var vm: FolderCleanupViewModel
    @State private var newCategory = ""
    @State private var showExistingFoldersPermission = false

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            // SmartSort Categories
            VStack(alignment: .leading, spacing: 8) {
                Text("SmartSort Categories")
                    .font(.headline)
                Text("SmartSort prefers these folders and creates clear new ones automatically when a file doesn't match.")
                    .font(.callout)
                    .foregroundStyle(.secondary)

                FlowLayout(spacing: 6) {
                    ForEach(vm.categories, id: \.self) { cat in
                        HStack(spacing: 5) {
                            Text(cat).font(.callout)
                            Button {
                                vm.categories.removeAll { $0 == cat }
                                vm.saveAllSettings()
                            } label: {
                                Image(systemName: "xmark.circle.fill")
                                    .font(.callout)
                                    .foregroundStyle(.secondary)
                            }
                            .buttonStyle(.plain)
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 5)
                        .background(Color(nsColor: .controlBackgroundColor), in: Capsule())
                    }
                }

                HStack(spacing: 8) {
                    TextField("Add category (e.g. Recipes, Kids_School)", text: $newCategory)
                        .textFieldStyle(.roundedBorder)
                        .font(.body)
                    Button("Add") {
                        let cleaned = newCategory.trimmingCharacters(in: .whitespacesAndNewlines)
                            .replacingOccurrences(of: " ", with: "_")
                        if !cleaned.isEmpty && !vm.categories.contains(cleaned) {
                            vm.categories.append(cleaned)
                            newCategory = ""
                            vm.saveAllSettings()
                        }
                    }
                }
            }

            Divider()

            // Content Reading & Folder Safety
            Toggle("Read file contents for SmartSort", isOn: Binding(
                get: { vm.readFileContents },
                set: { vm.readFileContents = $0; vm.saveAllSettings() }
            ))
            .font(.body)

            Toggle(isOn: Binding(
                get: { vm.organizeExistingFolders },
                set: { newVal in
                    if newVal && !vm.organizeExistingFolders {
                        showExistingFoldersPermission = true
                    } else {
                        vm.organizeExistingFolders = false
                        vm.saveAllSettings()
                    }
                }
            )) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Sort existing user folders in Downloads")
                        .font(.body)
                    Text("Off by default — keeps your existing folders untouched")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
            }

            // Duplicates
            Picker("Exact Duplicates", selection: Binding(
                get: { vm.duplicateAction },
                set: { vm.duplicateAction = $0; vm.saveAllSettings() }
            )) {
                Text("Move to _Duplicates_To_Review (never deleted)").tag("review")
                Text("Move to Mac Trash (reversible)").tag("trash")
            }
            .font(.body)

            Divider()

            // Multi-LLM Provider Settings
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Text("AI SmartSort Provider")
                        .font(.headline)
                    Spacer()
                    Toggle("", isOn: $vm.aiEnabled)
                        .labelsHidden()
                        .toggleStyle(.switch)
                }

                Picker("Provider", selection: Binding(
                    get: { vm.llmProvider },
                    set: { newProv in
                        vm.llmProvider = newProv
                        switch newProv {
                        case "gemini": vm.llmModel = "gemini-3.8-flash"
                        case "openai": vm.llmModel = "gpt-4o-mini"
                        case "anthropic": vm.llmModel = "claude-haiku-4-5"
                        default: break
                        }
                    }
                )) {
                    Text("Google Gemini").tag("gemini")
                    Text("OpenAI").tag("openai")
                    Text("Anthropic Claude").tag("anthropic")
                    Text("OpenAI-Compatible").tag("openai_compatible")
                }
                .font(.body)

                TextField("Model (e.g. gemini-3.8-flash)", text: $vm.llmModel)
                    .textFieldStyle(.roundedBorder)
                    .font(.body)

                if vm.llmProvider == "openai_compatible" {
                    TextField("Base URL (e.g. http://localhost:11434/v1)", text: $vm.llmBaseUrl)
                        .textFieldStyle(.roundedBorder)
                        .font(.body)
                }

                HStack(spacing: 8) {
                    SecureField(
                        vm.hasApiKey ? "Configured (\(vm.apiKeyMasked)) — enter to replace" : "Paste API Key",
                        text: $vm.newApiKeyInput
                    )
                    .textFieldStyle(.roundedBorder)
                    .font(.body)

                    if vm.hasApiKey {
                        Button("Clear") {
                            vm.saveAllSettings(clearApiKey: true)
                        }
                    }
                }

                Button("Save AI Settings") {
                    vm.saveAllSettings()
                }
                .buttonStyle(.borderedProminent)
            }

            Divider()

            Toggle("Start Menu Bar App at Login", isOn: Binding(
                get: { vm.launchAtLogin },
                set: { vm.launchAtLogin = $0; vm.saveAllSettings() }
            ))
            .font(.body)
        }
        .padding(16)
        .alert("Allow Sorting Existing Folders?", isPresented: $showExistingFoldersPermission) {
            Button("Allow", role: .destructive) {
                vm.organizeExistingFolders = true
                vm.saveAllSettings()
            }
            Button("Keep Untouched", role: .cancel) {
                vm.organizeExistingFolders = false
            }
        } message: {
            Text("By default, folders you already created are left as is. Allowing this lets SmartSort organize top-level folders in Downloads into categories (Desktop folders stay untouched).")
        }
    }
}

struct FlowLayout: Layout {
    var spacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? 340
        var x: CGFloat = 0
        var y: CGFloat = 0
        var rowHeight: CGFloat = 0
        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if x + size.width > maxWidth && x > 0 {
                x = 0
                y += rowHeight + spacing
                rowHeight = 0
            }
            x += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
        return CGSize(width: maxWidth, height: y + rowHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX
        var y = bounds.minY
        var rowHeight: CGFloat = 0
        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if x + size.width > bounds.maxX && x > bounds.minX {
                x = bounds.minX
                y += rowHeight + spacing
                rowHeight = 0
            }
            subview.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(size))
            x += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
    }
}

// MARK: - AppDelegate & Entry Point

final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem!
    private var popover: NSPopover!
    private let viewModel = FolderCleanupViewModel()
    private var cancellables: Set<AnyCancellable> = []
    private var onboardingCloseWorkItem: DispatchWorkItem?
    private var backgroundPollTimer: Timer?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)

        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let button = statusItem.button {
            button.image = NSImage(
                systemSymbolName: "folder.badge.gearshape",
                accessibilityDescription: "Folder Cleanup"
            )
            button.imagePosition = .imageLeading
            button.action = #selector(togglePopover(_:))
            button.target = self
        }

        popover = NSPopover()
        popover.contentSize = NSSize(width: 440, height: 560)
        popover.behavior = .transient
        popover.contentViewController = NSHostingController(rootView: PopoverRootView(vm: viewModel))

        viewModel.onUserInteraction = { [weak self] in
            self?.onboardingCloseWorkItem?.cancel()
            self?.onboardingCloseWorkItem = nil
        }

        viewModel.$menuBarStatusText
            .receive(on: DispatchQueue.main)
            .sink { [weak self] text in
                self?.statusItem.button?.title = text ?? ""
            }
            .store(in: &cancellables)

        backgroundPollTimer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
            self?.viewModel.refreshStatus()
        }

        // Show temporary 10-second onboarding popup on first install/launch
        let configExists = FileManager.default.fileExists(
            atPath: viewModel.dataDirURL.appendingPathComponent("config.json").path
        )
        if !UserDefaults.standard.bool(forKey: "hasShownInstallPopover") || !configExists {
            UserDefaults.standard.set(true, forKey: "hasShownInstallPopover")
            viewModel.showBanner("Folder Cleanup lives here in your menu bar — click anytime!", isError: false)
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { [weak self] in
                guard let self, let button = self.statusItem.button else { return }
                self.popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
                NSApp.activate(ignoringOtherApps: true)
                let closeWork = DispatchWorkItem { [weak self] in
                    if let self, self.popover.isShown {
                        self.popover.performClose(nil)
                    }
                }
                self.onboardingCloseWorkItem = closeWork
                DispatchQueue.main.asyncAfter(deadline: .now() + 10.0, execute: closeWork)
            }
        }
    }

    @objc private func togglePopover(_ sender: AnyObject?) {
        guard let button = statusItem.button else { return }
        onboardingCloseWorkItem?.cancel()
        onboardingCloseWorkItem = nil
        viewModel.clearMenuBarSuccess()
        if popover.isShown {
            popover.performClose(sender)
        } else {
            viewModel.refreshStatus()
            popover.show(relativeTo: button.bounds, of: button, preferredEdge: .minY)
            NSApp.activate(ignoringOtherApps: true)
        }
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
