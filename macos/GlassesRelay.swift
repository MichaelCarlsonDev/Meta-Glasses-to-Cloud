import AppKit
import CryptoKit
import Foundation
import Photos
import ServiceManagement
import SwiftUI

private let formats: Set<String> = ["jpg", "jpeg", "heic", "heif", "png", "dng", "mov", "mp4", "m4v"]

private func identifier(_ text: String) -> String {
    SHA256.hash(data: Data(text.utf8)).map { String(format: "%02x", Int($0)) }.joined()
}

private struct Album: Identifiable {
    let id: String
    let name: String
}

private struct Feed {
    let album: String
    let remote: String
}

private struct RuntimePaths: Decodable {
    let python: String
    let rclone: String
}

private struct RelayError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

@MainActor
private final class RelayModel: ObservableObject {
    @Published var albums: [Album] = []
    @Published var selection = ""
    @Published var remote = ""
    @Published var status = "Choose a Photos album and a cloud destination."
    @Published var running = false
    @Published var busy = false
    @Published var loginStatus = ""
    private var feed: Feed?
    private var timer: Task<Void, Never>?
    private var exportRetryAt: [String: Date] = [:]
    private let defaults = UserDefaults.standard
    private let files = FileManager.default

    init() {
        if let data = defaults.dictionary(forKey: "feed") as? [String: String] {
            selection = data["album"] ?? ""
            remote = data["remote"] ?? ""
        }
        updateLoginStatus()
    }

    func load() {
        if defaults.bool(forKey: "running"), timer == nil,
           let saved = defaults.dictionary(forKey: "feed") as? [String: String],
           let album = saved["album"], let destination = saved["remote"] {
            activate(Feed(album: album, remote: destination))
        }
        reloadAlbums()
    }

    func authorize() async {
        let result = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
        if result == .authorized {
            reloadAlbums()
        } else {
            status = "Allow full Photos access for Glasses Relay in System Settings."
        }
    }

    func reloadAlbums() {
        guard PHPhotoLibrary.authorizationStatus(for: .readWrite) == .authorized else {
            status = "Grant Photos access to view your albums."
            return
        }
        let result = PHAssetCollection.fetchAssetCollections(with: .album, subtype: .any, options: nil)
        albums = (0..<result.count).map { index in
            let collection = result.object(at: index)
            return Album(id: collection.localIdentifier, name: collection.localizedTitle ?? "Untitled album")
        }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        if !running && !selection.isEmpty && !albums.contains(where: { $0.id == selection }) {
            selection = ""
        }
        if !running {
            status = albums.isEmpty ? "No Photos albums found. Check iCloud Photos on this Mac." :
                "Choose the album that received both your test photo and video."
        }
    }

    func updateLoginStatus() {
        switch SMAppService.mainApp.status {
        case .enabled: loginStatus = "Enabled"
        case .requiresApproval: loginStatus = "Approve in System Settings → Login Items"
        default: loginStatus = "Off"
        }
    }

    func toggleLogin() {
        do {
            let service = SMAppService.mainApp
            if service.status == .enabled || service.status == .requiresApproval {
                try service.unregister()
            } else {
                try service.register()
            }
            updateLoginStatus()
        } catch {
            loginStatus = error.localizedDescription
        }
    }

    func start() {
        guard timer == nil else { return }
        guard albums.contains(where: { $0.id == selection }) else {
            status = "Choose a Photos album before starting."
            return
        }
        let value = remote.trimmingCharacters(in: .whitespacesAndNewlines)
        let parts = value.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
        guard parts.count == 2,
              parts[0].range(of: "^[A-Za-z0-9][A-Za-z0-9_. -]*$", options: .regularExpression) != nil,
              !parts[1].hasPrefix("/"), !parts[1].contains("\\"),
              parts[1].rangeOfCharacter(from: .newlines) == nil,
              !parts[1].split(separator: "/").contains(where: { $0 == "." || $0 == ".." }) else {
            status = "Enter an rclone destination such as archive:Meta Glasses."
            return
        }
        var folder = String(parts[1])
        while folder.hasSuffix("/") { folder.removeLast() }
        let destination = "\(parts[0]):\(folder)"
        remote = destination
        defaults.set(["album": selection, "remote": destination], forKey: "feed")
        defaults.set(true, forKey: "running")
        activate(Feed(album: selection, remote: destination))
    }

    private func activate(_ settings: Feed) {
        feed = settings
        exportRetryAt.removeAll()
        running = true
        timer = Task { [weak self] in
            while let self, self.running, !Task.isCancelled {
                await self.pass()
                if self.running {
                    try? await Task.sleep(nanoseconds: 30_000_000_000)
                }
            }
            self?.timer = nil
        }
    }

    func pause() {
        defaults.set(false, forKey: "running")
        running = false
        if !busy { timer?.cancel() }
        status = busy ? "Pausing after the current pass…" : "Paused."
    }

    private func pass() async {
        guard let feed else { return }
        busy = true
        defer {
            busy = false
            if !running { status = "Paused." }
        }
        do {
            guard PHPhotoLibrary.authorizationStatus(for: .readWrite) == .authorized else {
                throw RelayError(message: "Photos access has been revoked.")
            }
            let collections = PHAssetCollection.fetchAssetCollections(withLocalIdentifiers: [feed.album], options: nil)
            guard let collection = collections.firstObject else {
                throw RelayError(message: "The selected Photos album is no longer available. Pause and select another album.")
            }
            let applicationSupport = try files.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                                   appropriateFor: nil, create: true)
            let feedRoot = applicationSupport.appendingPathComponent("GlassesRelay/" + identifier(feed.album + "\n" + feed.remote))
            let inbox = feedRoot.appendingPathComponent("inbox", isDirectory: true)
            let receipts = feedRoot.appendingPathComponent("exports", isDirectory: true)
            for folder in [inbox, receipts] {
                try files.createDirectory(at: folder, withIntermediateDirectories: true,
                                          attributes: [.posixPermissions: 0o700])
            }
            try Data().write(to: inbox.appendingPathComponent(".glasses-relay-spool"), options: .atomic)
            status = "Checking the selected Photos album…"
            let prepared = try await export(collection: collection, to: inbox, receipts: receipts)
            status = "Uploading queued media…"
            let report = try await upload(feed: feed, from: inbox, root: feedRoot)
            let summary = "Prepared: \(prepared.count) | \(report)"
            status = prepared.errors == 0 ? summary : "\(summary) | Photos items to retry: \(prepared.errors)"
        } catch {
            status = error.localizedDescription
        }
    }

    private func export(collection: PHAssetCollection, to inbox: URL, receipts: URL) async throws
        -> (count: Int, errors: Int) {
        let inboxItems = try files.contentsOfDirectory(at: inbox, includingPropertiesForKeys: nil)
        for temporary in inboxItems where temporary.lastPathComponent.hasPrefix(".export-") {
            try files.removeItem(at: temporary)
        }
        let capacity = min(10, max(0, 32 - inboxItems.filter { !$0.lastPathComponent.hasPrefix(".") }.count))
        let options = PHFetchOptions()
        options.includeAssetSourceTypes = [.typeUserLibrary, .typeCloudShared]
        let assets = PHAsset.fetchAssets(in: collection, options: options)
        let request = PHAssetResourceRequestOptions()
        request.isNetworkAccessAllowed = true
        var count = 0
        var errors = 0
        for index in 0..<assets.count {
            if count >= capacity { break }
            let asset = assets.object(at: index)
            let resources = PHAssetResource.assetResources(for: asset)
            for (position, resource) in resources.enumerated() {
                if count >= capacity { break }
                guard [.photo, .video, .pairedVideo, .alternatePhoto].contains(resource.type) else { continue }
                let filename = URL(fileURLWithPath: resource.originalFilename).lastPathComponent
                guard formats.contains((filename as NSString).pathExtension.lowercased()) else { continue }
                let key = identifier("\(asset.localIdentifier)\n\(position)\n\(resource.type.rawValue)\n\(filename)")
                let receipt = receipts.appendingPathComponent(key)
                if files.fileExists(atPath: receipt.path) { continue }
                if let retry = exportRetryAt[key], retry > Date() { continue }
                let stem = (filename as NSString).deletingPathExtension
                let extensionName = (filename as NSString).pathExtension
                let safeStem = stem.replacingOccurrences(of: "[^A-Za-z0-9._-]+", with: "-", options: .regularExpression)
                let output = inbox.appendingPathComponent(key + "--" + String(safeStem.prefix(96)) + "." + extensionName.lowercased())
                let temporary = inbox.appendingPathComponent(".export-" + UUID().uuidString)
                defer { try? files.removeItem(at: temporary) }
                do {
                    if !files.fileExists(atPath: output.path) {
                        try await PHAssetResourceManager.default().writeData(for: resource, toFile: temporary, options: request)
                        let size = try temporary.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
                        guard size > 0 else { throw RelayError(message: "Photos returned an empty file.") }
                        try files.moveItem(at: temporary, to: output)
                    }
                    try Data().write(to: receipt, options: .atomic)
                    exportRetryAt.removeValue(forKey: key)
                    count += 1
                } catch {
                    NSLog("Photos export failed for %@: %@", key, error.localizedDescription)
                    exportRetryAt[key] = Date().addingTimeInterval(300)
                    errors += 1
                    if errors >= 3 { return (count, errors) }
                }
            }
        }
        return (count, errors)
    }

    private func upload(feed: Feed, from inbox: URL, root: URL) async throws -> String {
        guard let script = Bundle.main.url(forResource: "relay", withExtension: "py"),
              let paths = Bundle.main.url(forResource: "runtime", withExtension: "json") else {
            throw RelayError(message: "The app bundle is incomplete. Rebuild with the installer.")
        }
        let runtime = try JSONDecoder().decode(RuntimePaths.self, from: Data(contentsOf: paths))
        let uploadLog = root.appendingPathComponent("last-upload.log")
        try Data().write(to: uploadLog, options: .atomic)
        let output = try FileHandle(forWritingTo: uploadLog)
        defer { try? output.close() }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: runtime.python)
        process.arguments = [script.path, "once", "--source", inbox.path, "--state",
                             root.appendingPathComponent("state").path, "--remote", feed.remote,
                             "--rclone", runtime.rclone, "--consume-spool", "--settle-seconds", "0"]
        process.standardOutput = output
        process.standardError = output
        let code: Int32 = try await withCheckedThrowingContinuation { continuation in
            process.terminationHandler = { child in continuation.resume(returning: child.terminationStatus) }
            do { try process.run() } catch { continuation.resume(throwing: error) }
        }
        let log = try String(contentsOf: uploadLog, encoding: .utf8)
        let lastLine = log.split(whereSeparator: \.isNewline).last.map(String.init) ?? "See last-upload.log for details."
        if code == 0 { return lastLine }
        try Data(log.utf8).write(to: root.appendingPathComponent("last-error.log"), options: .atomic)
        if lastLine.hasPrefix("Uploaded this pass:") { return lastLine + " | Retrying automatically" }
        throw RelayError(message: "Uploader needs attention. See last-error.log in Application Support → GlassesRelay.")
    }
}

private final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }
}

@main
@MainActor
struct GlassesRelayApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = RelayModel()

    var body: some Scene {
        WindowGroup("Glasses Relay") {
            VStack(alignment: .leading, spacing: 16) {
                Text("Glasses Relay").font(.largeTitle.bold())
                Picker("Photos album", selection: $model.selection) {
                    Text("Choose an album").tag("")
                    ForEach(model.albums) { album in Text(album.name).tag(album.id) }
                }
                .disabled(model.running || model.busy)
                TextField("Cloud destination", text: $model.remote, prompt: Text("archive:Meta Glasses"))
                    .disabled(model.running || model.busy)
                HStack {
                    Button("Allow Photos Access") { Task { await model.authorize() } }
                    Button("Refresh Albums") { model.reloadAlbums() }
                    Spacer()
                    if model.running {
                        Button("Pause") { model.pause() }
                    } else {
                        Button("Start Uploading") { model.start() }
                            .buttonStyle(.borderedProminent)
                            .disabled(model.busy || model.selection.isEmpty)
                    }
                }
                Divider()
                Text(model.status).textSelection(.enabled)
                HStack {
                    Text("Open at login").foregroundStyle(.secondary)
                    Text(model.loginStatus)
                    Spacer()
                    Button("Change") { model.toggleLogin() }
                }
            }
            .padding(24)
            .frame(minWidth: 540)
            .onAppear { model.load() }
        }
        .defaultSize(width: 570, height: 300)
    }
}
