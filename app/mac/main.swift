// CaDence for Mac: the program in its own window. No Terminal, no browser.
//
// What it does, in order:
//   1. First open: shows a welcome page (setup.html) and, when the person agrees, runs the
//      bundled installer (code/install/install_mac.sh) with a progress bar. That downloads
//      the program's tools into ~/CaDence, exactly as the one-line install does.
//   2. Every open: copies its bundled code over ~/CaDence/code if the app is newer,
//      starts the app's local server (code/app/server.py) and shows it in this window.
//   3. Closing the window stops the server. An analysis that is running is asked about.
//
// Build: app/mac/build_mac.sh.   Testing knobs (environment): CNP_BASE = another install
// folder; CNP_TEST_SETUP=1 presses "Set up" by itself; CNP_TEST_PICTURE=<file.png> saves a
// picture of the window a few seconds after the app is ready, then quits; CNP_TEST_HOME =
// the home folder the installer is given; CNP_TEST_JS = a line of page script to run first.
import Cocoa
import WebKit

let env = ProcessInfo.processInfo.environment
let fm = FileManager.default
// A Mac that was set up under the program's old name (until 2026-12-27) keeps that folder:
// the tools in it, about 4 GB, cannot be moved and should not be downloaded twice.
func usualBase() -> String {
    let now = NSHomeDirectory() + "/CaDence", before = NSHomeDirectory() + "/iNeuron-NetSync"
    if !fm.fileExists(atPath: now + "/conda") && fm.fileExists(atPath: before + "/conda/envs") { return before }
    return now
}
let base = env["CNP_BASE"] ?? (Bundle.main.object(forInfoDictionaryKey: "CNPBase") as? String) ?? usualBase()
let bundledCode = Bundle.main.resourcePath! + "/code"
let build = (Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String) ?? "dev"
let envNames = ["suite2p", "cascade", "analysis", "gui"]

func freePort() -> Int {
    let s = socket(AF_INET, SOCK_STREAM, 0); defer { close(s) }
    var a = sockaddr_in(); a.sin_family = sa_family_t(AF_INET); a.sin_addr.s_addr = inet_addr("127.0.0.1"); a.sin_port = 0
    var n = socklen_t(MemoryLayout<sockaddr_in>.size)
    _ = withUnsafeMutablePointer(to: &a) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { p -> Int32 in
        _ = Darwin.bind(s, p, n); return getsockname(s, p, &n) } }
    return Int(UInt16(bigEndian: a.sin_port))
}
func jsString(_ s: String?) -> String {
    guard let s = s, let d = try? JSONSerialization.data(withJSONObject: [s]), let t = String(data: d, encoding: .utf8) else { return "null" }
    return String(t.dropFirst().dropLast())
}
func installed() -> Bool {
    envNames.allSatisfy { fm.fileExists(atPath: "\(base)/conda/envs/\($0)/.cnp_ok") }
        && fm.fileExists(atPath: "\(base)/conda/envs/gui/bin/python")
        && fm.fileExists(atPath: "\(base)/.app_ready")
}

// Where the progress bar stands when each installer step begins (they take very different times).
let stepStart: [Int: Double] = [1: 0.0, 2: 0.01, 3: 0.04, 4: 0.69, 5: 0.74, 6: 0.88, 7: 0.89, 8: 1.0]
let stepWords: [Int: String] = [
    1: "Checking this Mac", 2: "Getting a private copy of Python", 3: "Building the tools (the longest part)",
    4: "Getting the firing models", 5: "Getting the cell-finding model (1.2 GB)",
    6: "Putting the program in place", 7: "Testing that everything works"]
let envStart: [String: Double] = ["suite2p": 0.04, "cascade": 0.29, "analysis": 0.49, "gui": 0.59]
let envWords: [String: String] = ["suite2p": "cell finding (1 of 4)", "cascade": "the firing model (2 of 4)",
                                  "analysis": "the measurements (3 of 4)", "gui": "the app's own pages (4 of 4)"]

/// The page view, plus: a folder (or a file in it) dragged onto the window opens that folder.
final class DropWeb: WKWebView {
    var onDrop: ((String) -> Void)?
    private func folder(_ s: NSDraggingInfo) -> String? {
        guard let urls = s.draggingPasteboard.readObjects(forClasses: [NSURL.self],
                  options: [.urlReadingFileURLsOnly: true]) as? [URL], let u = urls.first else { return nil }
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: u.path, isDirectory: &isDir) else { return nil }
        return isDir.boolValue ? u.path : u.deletingLastPathComponent().path
    }
    override func draggingEntered(_ s: NSDraggingInfo) -> NSDragOperation { folder(s) != nil ? .copy : super.draggingEntered(s) }
    override func draggingUpdated(_ s: NSDraggingInfo) -> NSDragOperation { folder(s) != nil ? .copy : super.draggingUpdated(s) }
    override func performDragOperation(_ s: NSDraggingInfo) -> Bool {
        if let p = folder(s) { onDrop?(p); return true }
        return super.performDragOperation(s)
    }
}

class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, NSWindowDelegate {
    var win: NSWindow!, web: DropWeb!
    var server: Process?, setup: Process?
    var port = 0
    let key = UUID().uuidString + UUID().uuidString
    var started = Date()
    var awake: NSObjectProtocol?
    // setup progress
    var step = 0, floor = 0.0, ceiling = 0.01, stepBegan = Date(), shown = 0.0, words = "", lastLines: [String] = []
    var stopped: String? = nil, timer: Timer?, setupDone = false
    var quitting = false

    func applicationDidFinishLaunching(_ n: Notification) {
        buildMenu()
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(self, name: "cnp")
        win = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1240, height: 860),
                       styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        win.title = "CaDence"; win.delegate = self; win.minSize = NSSize(width: 940, height: 620)
        win.center(); win.setFrameAutosaveName("CaDenceMain")
        web = DropWeb(frame: win.contentView!.bounds, configuration: cfg)
        web.autoresizingMask = [.width, .height]; web.navigationDelegate = self; web.uiDelegate = self
        web.registerForDraggedTypes([.fileURL])
        web.onDrop = { [weak self] path in
            guard let me = self, me.server != nil else { return }       // not during first-time setup
            me.say("window.cnpDropped && window.cnpDropped(\(jsString(path)))")
        }
        win.contentView!.addSubview(web)
        win.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
        if installed() { startProgram() } else { showSetup() }
    }

    func buildMenu() {
        let bar = NSMenu()
        func menu(_ title: String, _ items: [(String, Selector?, String)]) {
            let item = NSMenuItem(), m = NSMenu(title: title)
            for (t, a, k) in items {
                if t == "-" { m.addItem(.separator()) } else { m.addItem(withTitle: t, action: a, keyEquivalent: k) }
            }
            item.submenu = m; bar.addItem(item)
        }
        menu("CaDence", [("About CaDence", #selector(about), ""), ("-", nil, ""),
                                 ("Hide CaDence", #selector(NSApplication.hide(_:)), "h"), ("-", nil, ""),
                                 ("Quit CaDence", #selector(NSApplication.terminate(_:)), "q")])
        menu("File", [("Open Movie Folder…", #selector(openFolder), "o"), ("-", nil, ""),
                      ("Close Window", #selector(NSWindow.performClose(_:)), "w")])
        menu("Edit", [("Undo", Selector(("undo:")), "z"), ("Redo", Selector(("redo:")), "Z"), ("-", nil, ""),
                      ("Cut", #selector(NSText.cut(_:)), "x"), ("Copy", #selector(NSText.copy(_:)), "c"),
                      ("Paste", #selector(NSText.paste(_:)), "v"), ("Select All", #selector(NSText.selectAll(_:)), "a")])
        menu("Window", [("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"), ("Zoom", #selector(NSWindow.performZoom(_:)), "")])
        NSApp.mainMenu = bar
    }
    @objc func about() {
        let a = NSAlert(); a.messageText = "CaDence"
        a.informativeText = "Turns calcium movies of neurons into numbers.\nBuild \(build)\n\nIts tools are in:\n\(base)"
        a.runModal()
    }
    @objc func openFolder() { if server != nil { web.evaluateJavaScript("chooseFolder()", completionHandler: nil) } }

    func fail(_ m: String) { let a = NSAlert(); a.messageText = "CaDence could not start"; a.informativeText = m; a.runModal(); NSApp.terminate(nil) }

    // ── The program itself ────────────────────────────────────────────────
    func startProgram() {
        web.loadHTMLString("<body style='font:17px -apple-system;display:grid;place-items:center;height:95vh;color:#667;background:Canvas'><div>Starting CaDence…</div><style>:root{color-scheme:light dark}</style></body>", baseURL: nil)
        // A newer app brings newer code; the tools (environments) stay as they are.
        let stamp = "\(base)/.app_code_build"
        if (try? String(contentsOfFile: stamp, encoding: .utf8)) != build || !fm.fileExists(atPath: "\(base)/code/app/server.py") {
            let r = Process(); r.executableURL = URL(fileURLWithPath: "/usr/bin/rsync")
            r.arguments = ["-a", "--delete", "--exclude", "__pycache__", "--exclude", "gui/settings.local.json", bundledCode + "/", base + "/code/"]
            try? r.run(); r.waitUntilExit()
            if r.terminationStatus == 0 { try? build.write(toFile: stamp, atomically: true, encoding: .utf8) }
        }
        port = freePort(); started = Date()
        let p = Process()
        p.executableURL = URL(fileURLWithPath: base + "/conda/envs/gui/bin/python")
        p.arguments = [base + "/code/app/server.py", "--port", "\(port)"]
        var v = env
        v["CNP_CONDA_BASE"] = base + "/conda"; v["CNP_APP_KEY"] = key
        v["PYTHONUTF8"] = "1"; v["PYTHONDONTWRITEBYTECODE"] = "1"
        p.environment = v
        let log = base + "/app_log.txt"
        fm.createFile(atPath: log, contents: nil)
        if let h = FileHandle(forWritingAtPath: log) { p.standardOutput = h; p.standardError = h }
        do { try p.run() } catch { fail("The program's own Python did not start: \(error.localizedDescription)"); return }
        server = p
        waitForServer()
    }
    func waitForServer() {
        var req = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/alive")!); req.timeoutInterval = 2
        URLSession.shared.dataTask(with: req) { _, r, _ in
            DispatchQueue.main.async {
                if (r as? HTTPURLResponse)?.statusCode == 200 {
                    self.web.load(URLRequest(url: URL(string: "http://127.0.0.1:\(self.port)/?key=\(self.key)")!))
                    self.testPicture(after: Double(env["CNP_TEST_WAIT"] ?? "") ?? 7)
                } else if !(self.server?.isRunning ?? false) || Date().timeIntervalSince(self.started) > 90 {
                    self.fail("The program did not start. Details are in \(base)/app_log.txt")
                } else { DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) { self.waitForServer() } }
            } }.resume()
    }
    func ask(_ name: String, _ body: [String: Any], timeout: TimeInterval = 4) -> Any? {
        // A short, blocking question to our own server (only used while quitting).
        var req = URLRequest(url: URL(string: "http://127.0.0.1:\(port)/call/\(name)")!)
        req.httpMethod = "POST"; req.timeoutInterval = timeout
        req.setValue("application/json", forHTTPHeaderField: "Content-Type"); req.setValue("1", forHTTPHeaderField: "X-CNP")
        req.setValue("cnp_key=\(key)", forHTTPHeaderField: "Cookie")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        var out: Any? = nil
        let sem = DispatchSemaphore(value: 0)
        let cfg = URLSessionConfiguration.ephemeral
        cfg.httpShouldSetCookies = false          // keep the Cookie header written above
        URLSession(configuration: cfg).dataTask(with: req) { d, _, _ in
            if let d = d, let j = try? JSONSerialization.jsonObject(with: d) as? [String: Any] { out = j["result"] }
            sem.signal() }.resume()
        _ = sem.wait(timeout: .now() + timeout + 1)
        return out
    }

    // ── First open: the setup ─────────────────────────────────────────────
    func showSetup() {
        let page = Bundle.main.url(forResource: "setup", withExtension: "html")!
        web.loadFileURL(page, allowingReadAccessTo: page.deletingLastPathComponent())
    }
    func say(_ js: String) { web.evaluateJavaScript(js, completionHandler: nil) }
    func startSetup() {
        guard setup == nil else { return }
        stopped = nil; step = 0; floor = 0; ceiling = 0.01; shown = 0; lastLines = []; setupDone = false
        words = "Getting ready"
        awake = ProcessInfo.processInfo.beginActivity(options: [.idleSystemSleepDisabled, .userInitiated],
                                                      reason: "Setting up CaDence")
        let p = Process(), pipe = Pipe()
        // Its own process group, so that quitting stops everything the installer started.
        p.executableURL = URL(fileURLWithPath: "/usr/bin/perl")
        p.arguments = ["-e", "setpgrp(0,0); exec @ARGV", "/bin/bash", bundledCode + "/install/install_mac.sh"]
        var v = env; v["CNP_BASE"] = base; v["CNP_APP"] = "1"; v["PYTHONDONTWRITEBYTECODE"] = "1"
        if let h = env["CNP_TEST_HOME"] { v["HOME"] = h }
        p.environment = v; p.standardOutput = pipe; p.standardError = pipe
        var buffer = Data()
        pipe.fileHandleForReading.readabilityHandler = { h in
            let d = h.availableData
            if d.isEmpty { return }
            buffer.append(d)
            while let nl = buffer.firstIndex(of: 10) {
                let line = String(data: buffer.subdata(in: buffer.startIndex..<nl), encoding: .utf8) ?? ""
                buffer.removeSubrange(buffer.startIndex...nl)
                DispatchQueue.main.async { self.setupLine(line) }
            }
        }
        p.terminationHandler = { proc in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self.setupEnded(proc.terminationStatus) }
        }
        do { try p.run() } catch { say("setupFailed(\(jsString("The installer could not start: \(error.localizedDescription)")))"); return }
        setup = p
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { _ in self.tick() }
        tick()
    }
    func setupLine(_ raw: String) {
        // Colours off; of a line that redraws itself (a download meter) only the last state.
        let line = (raw.components(separatedBy: "\r").last ?? raw)
            .replacingOccurrences(of: "\u{1B}\\[[0-9;]*m", with: "", options: .regularExpression)
        if line.trimmingCharacters(in: .whitespaces).isEmpty { return }
        if line.range(of: "^\\s*(% Total|Dload|\\d+\\s+\\S+\\s+\\d+\\s+\\S+\\s+\\d+\\s)", options: .regularExpression) != nil { return }
        lastLines.append(line); if lastLines.count > 400 { lastLines.removeFirst(100) }
        if let m = line.range(of: "^==> ([1-7])/7", options: .regularExpression) {
            let n = Int(String(line[m]).dropFirst(4).prefix(1))!
            begin(n, stepStart[n]!, stepStart[n + 1]!, stepWords[n]!)
        }
        for name in envNames {
            if line.contains("building \(name) ") {
                let next = name == "gui" ? 0.69 : envStart[envNames[envNames.firstIndex(of: name)! + 1]]!
                begin(3, envStart[name]!, next, "Building the tools: " + envWords[name]!)
            }
        }
        if line.contains("STOPPED") { stopped = line.replacingOccurrences(of: "STOPPED", with: "").trimmingCharacters(in: .whitespaces) }
        else if stopped != nil && !line.contains("The full log is in") && line.hasPrefix("       ") { stopped! += " " + line.trimmingCharacters(in: .whitespaces) }
        if line.contains("INSTALLATION COMPLETE") { setupDone = true }
        say("setupLog(\(jsString(line)))")
    }
    func begin(_ n: Int, _ from: Double, _ to: Double, _ text: String) {
        step = n; floor = max(from, shown); ceiling = to; stepBegan = Date(); words = text
    }
    func tick() {
        // Creep towards the end of the current step, so the bar never looks frozen.
        let span: [Int: Double] = [1: 6, 2: 60, 3: 420, 4: 90, 5: 240, 6: 8, 7: 240]
        let t = Date().timeIntervalSince(stepBegan), tau = span[step] ?? 10
        shown = max(shown, floor + (ceiling - floor) * 0.92 * (1 - exp(-t / tau)))
        say("setupProgress(\(shown), \(step), \(jsString(words)))")
    }
    func setupEnded(_ code: Int32) {
        timer?.invalidate(); timer = nil; setup = nil
        if let a = awake { ProcessInfo.processInfo.endActivity(a); awake = nil }
        if quitting { return }
        if code == 0 && setupDone {
            fm.createFile(atPath: "\(base)/.app_ready", contents: nil)
            try? build.write(toFile: "\(base)/.app_code_build", atomically: true, encoding: .utf8)
            say("setupProgress(1, 8, 'Ready'); setupFinished()")
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) { self.startProgram() }
        } else {
            let why = stopped ?? "The setup stopped before the end."
            say("setupFailed(\(jsString(why)), \(jsString(base + "/install_log.txt")))")
        }
    }

    // ── Messages from the pages ───────────────────────────────────────────
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        guard let body = m.body as? [String: Any], let cmd = body["cmd"] as? String else { return }
        switch cmd {
        case "pickFolder":
            let panel = NSOpenPanel()
            panel.canChooseDirectories = true; panel.canChooseFiles = false; panel.allowsMultipleSelection = false
            panel.message = "Choose the folder that holds your .tif movies"; panel.prompt = "Choose"
            panel.beginSheetModal(for: win) { r in
                self.say("window.cnpPicked(\(r == .OK ? jsString(panel.url?.path) : "null"))")
            }
        case "startSetup": startSetup()
        case "setupReady":
            if env["CNP_TEST_SETUP"] == "1" {
                say("document.getElementById('go').click()")
                DispatchQueue.main.asyncAfter(deadline: .now() + 25) { self.snapshot(suffix: ".setup.png", quit: false) }
            } else if env["CNP_TEST_PICTURE"] != nil {
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { self.snapshot(suffix: "", quit: true) }
            }
        case "runEnded":          // an analysis finished while the app was open: bounce in the Dock, and a sound
            NSApp.requestUserAttention(.informationalRequest)
            NSSound(named: "Glass")?.play()
        case "showLog": NSWorkspace.shared.open(URL(fileURLWithPath: base + "/install_log.txt"))
        case "quit": NSApp.terminate(nil)
        default: break
        }
    }
    // confirm() and alert() from the pages become real dialogs.
    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let parts = message.components(separatedBy: "\n\n")
        let a = NSAlert(); a.messageText = parts[0]; a.informativeText = parts.dropFirst().joined(separator: "\n\n")
        a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        a.beginSheetModal(for: win) { r in completionHandler(r == .alertFirstButtonReturn) }
    }
    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = message; a.beginSheetModal(for: win) { _ in completionHandler() }
    }
    // Only our own pages load in the window; any other link opens in the web browser.
    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let u = a.request.url else { decisionHandler(.cancel); return }
        let ours = u.isFileURL || u.scheme == "about" || (u.host == "127.0.0.1" && u.port == port)
        if !ours { NSWorkspace.shared.open(u) }
        decisionHandler(ours ? .allow : .cancel)
    }

    // ── Closing ───────────────────────────────────────────────────────────
    func applicationShouldTerminateAfterLastWindowClosed(_ s: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ s: NSApplication) -> NSApplication.TerminateReply {
        if setup != nil {
            let a = NSAlert(); a.messageText = "Stop the setup?"
            a.informativeText = "What is already downloaded is kept. The setup continues from there the next time you open CaDence."
            a.addButton(withTitle: "Keep Setting Up"); a.addButton(withTitle: "Stop and Quit")
            if a.runModal() == .alertFirstButtonReturn { return .terminateCancel }
        } else if let p = server, p.isRunning, let runs = ask("active_runs", [:]) as? [[String: Any]], !runs.isEmpty {
            let names = runs.compactMap { $0["name"] as? String }.joined(separator: ", ")
            if env["CNP_TEST_PICTURE"] != nil { print("still running at quit: \(names)"); return .terminateNow }
            let a = NSAlert(); a.messageText = "An analysis is still running"
            a.informativeText = "Folder: \(names)\n\nIt can keep running while CaDence is closed. Its progress is here when you open the app again."
            a.addButton(withTitle: "Quit and Keep It Running"); a.addButton(withTitle: "Stop the Analysis and Quit"); a.addButton(withTitle: "Cancel")
            let r = a.runModal()
            if r == .alertThirdButtonReturn { return .terminateCancel }
            if r == .alertSecondButtonReturn { for run in runs { if let f = run["path"] as? String { _ = ask("stop", ["folder": f], timeout: 8) } } }
        }
        return .terminateNow
    }
    func applicationWillTerminate(_ n: Notification) {
        quitting = true
        if let p = setup, p.isRunning { kill(-p.processIdentifier, SIGTERM); p.terminate() }
        if let p = server, p.isRunning { p.terminate(); p.waitUntilExit() }
    }

    func testPicture(after seconds: Double) {
        guard env["CNP_TEST_PICTURE"] != nil else { return }
        if let js = env["CNP_TEST_JS"] { DispatchQueue.main.asyncAfter(deadline: .now() + 2) { self.say(js) } }
        print("ready after \(String(format: "%.1f", Date().timeIntervalSince(started))) s")
        DispatchQueue.main.asyncAfter(deadline: .now() + seconds) { self.snapshot(suffix: "", quit: true) }
    }
    func snapshot(suffix: String, quit: Bool) {
        guard let out = env["CNP_TEST_PICTURE"] else { return }
        web.takeSnapshot(with: nil) { img, _ in
            if let tiff = img?.tiffRepresentation, let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) {
                try? png.write(to: URL(fileURLWithPath: out + suffix))
            }
            if quit { NSApp.terminate(nil) }
        }
    }
}

let app = NSApplication.shared
let delegate = App()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
