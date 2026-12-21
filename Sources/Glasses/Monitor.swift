import AppKit
import Observation

enum StreamState: String {
  case starting = "Starting receiver"
  case waiting = "Waiting for stream"
  case live = "Live"
  case stopped = "Receiver stopped"
}

enum AssistantState: String {
  case off, connecting, standby, listening, working
}

enum TailnetStatus: String {
  case unknown, checking, blocked, allowed
}

enum T3State: String {
  case off, checking, authorizing, ready, failed
}

enum RelayState: String {
  case stopped, starting, active, stopping
}

struct T3Approval: Identifiable {
  let id: String
  let detail: String
}

@Observable final class Display {
  var image: NSImage?
  var level = 0.0
  var resolution = ""
  var hasAudio = false
  var fps = 0
  private var frames = 0
  private var sampleStart = Date()

  func video(_ event: Event) {
    guard let data = event.jpeg else { return }
    image = NSImage(data: data)
    if let width = event.width, let height = event.height { resolution = "\(width) × \(height)" }
    frames += 1
    let elapsed = Date().timeIntervalSince(sampleStart)
    if elapsed >= 1 {
      fps = Int((Double(frames) / elapsed).rounded())
      frames = 0
      sampleStart = Date()
    }
  }

  func reset() {
    image = nil
    resolution = ""
    level = 0
    hasAudio = false
    frames = 0
    fps = 0
    sampleStart = Date()
  }
}

@Observable final class Monitor {
  let display = Display()
  private(set) var state = StreamState.stopped
  private(set) var ai = AssistantState.off
  private(set) var testing = false
  private(set) var remember = false
  private(set) var frameCount = 0
  private(set) var obsURL = ""
  private(set) var host: String
  private(set) var interfaces = Interface.available()
  private(set) var transcript = ""
  private(set) var activity = ""
  private(set) var error = ""
  private(set) var monitorAudio = false
  var speak = true {
    didSet {
      if !speak {
        replies.stop()
      }
    }
  }
  let replies = ReplyOutput()
  private(set) var useT3 = false
  private(set) var t3State = T3State.off
  private(set) var t3Message = ""
  private(set) var t3SignInURL: URL?
  private var t3Request: String?
  private(set) var t3URL = UserDefaults.standard.string(forKey: "T3RelayURL") ?? ""
  var t3Busy: Bool { t3State == .checking || t3State == .authorizing }
  private(set) var approval: T3Approval?
  private(set) var connected = false
  private(set) var authBusy = false
  private(set) var signingIn = false
  private(set) var tailnet = TailnetStatus.unknown
  private(set) var relay = RelayState.stopped
  private(set) var relayURL = ""
  private(set) var relayExpiry: Date?
  private(set) var relayError = ""
  var ready: Bool { state != .stopped && state != .starting }
  var statusLabel: String {
    if sharing { return ai == .connecting ? "Connecting" : "Sending audio and video" }
    if relay == .active { return "Internet relay · AI off" }
    return "Local only"
  }
  private var input: AudioOutput?
  private var sessionID: String?
  private var streamID: String?
  private var helper: MediaHelper?
  private let streamKey: String
  private let notes = URL.applicationSupportDirectory.appendingPathComponent("Open Glasses/Notes")
  var localURL: String { "rtmp://\(host):1935/live/\(streamKey)" }
  var url: String { relay == .active ? relayURL : localURL }
  var sharing: Bool { ai != .off }
  var canShare: Bool {
    state == .live && !testing && display.image != nil && display.hasAudio && connected && !authBusy
      && (!useT3 || t3State == .ready)
  }

  init() {
    let defaults = UserDefaults.standard
    let key =
      defaults.string(forKey: "RTMPKey")
      ?? String(UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(20)).lowercased()
    streamKey = key
    defaults.set(key, forKey: "RTMPKey")
    let available = Interface.available()
    host =
      available.first { $0.host == defaults.string(forKey: "ReceiverHost") }?.host
      ?? available[0].host
  }

  func start(_ requested: String? = nil) {
    stop()
    interfaces = Interface.available()
    let preferred = requested ?? host
    host = interfaces.first { $0.host == preferred }?.host ?? interfaces[0].host
    if requested != nil { UserDefaults.standard.set(host, forKey: "ReceiverHost") }
    let worker = MediaHelper()
    helper = worker
    error = ""
    state = .starting
    do {
      try worker.launch(host: host, key: streamKey, notes: notes) {
        [weak self, weak worker] event in
        guard let self, let worker, self.helper === worker else { return }
        self.handle(event)
      }
      account("account")
      checkNetwork()
    } catch {
      fail("Could not start the media helper. Run the project build script.")
    }
  }

  func stop() {
    helper?.stop()
    helper = nil
    authBusy = false
    signingIn = false
    connected = false
    useT3 = false
    t3Request = nil
    t3SignInURL = nil
    t3Message = ""
    t3State = .off
    relay = .stopped
    relayURL = ""
    relayExpiry = nil
    relayError = ""
    tailnet = .unknown
    endStream()
    testing = false
    remember = false
    obsURL = ""
    state = .stopped
  }

  private func endStream() {
    display.reset()
    streamID = nil
    frameCount = 0
    finishAI()
    input?.stop()
    monitorAudio = false
  }

  private func fail(_ message: String) {
    stop()
    error = message
  }

  private func send(_ command: [String: String]) {
    do { try helper?.send(command) } catch {
      fail("The receiver stopped. Select Restart to reconnect.")
    }
  }

  func toggleTest() {
    guard relay == .stopped, testing || state == .waiting else { return }
    if !testing { error = "" }
    send(["type": testing ? "stopTest" : "test"])
  }

  func checkNetwork() {
    guard helper != nil, Interface.isTailnet(host), tailnet != .checking else { return }
    tailnet = .checking
    send(["type": "checkNetwork"])
  }

  func toggleAudio() {
    monitorAudio.toggle()
    if !monitorAudio { input?.stop() }
  }

  func toggleMemory() {
    remember.toggle()
    if !remember && sharing { toggleAI() }
    send(["type": "memory", "state": remember ? "on" : "off"])
  }

  func account(_ action: String) {
    guard helper != nil, !authBusy || action == "cancelSignIn" else { return }
    error = ""
    authBusy = true
    signingIn = action == "signIn"
    send(["type": action])
  }

  func toggleRelay() {
    if relay == .stopped {
      guard state == .waiting, !testing else { return }
      relayError = ""
      relay = .starting
      send(["type": "startRelay"])
    } else if relay != .stopping {
      relay = .stopping
      relayURL = ""
      relayExpiry = nil
      send(["type": "stopRelay"])
    }
  }

  func toggleT3() {
    if sharing { toggleAI() }
    useT3.toggle()
    if useT3 {
      connectT3(t3URL)
    } else {
      t3Request = nil
      t3SignInURL = nil
      t3State = .off
      t3Message = ""
      send(["type": "cancelT3"])
    }
  }

  func reopenT3SignIn() {
    guard useT3, t3State == .authorizing, let t3SignInURL else { return }
    if !NSWorkspace.shared.open(t3SignInURL) {
      t3Message = "Could not open your browser. Try again."
    }
  }

  func connectT3(_ address: String) {
    guard useT3, !sharing, !t3Busy, helper != nil else { return }
    let url = address.trimmingCharacters(in: .whitespacesAndNewlines)
    guard
      url.isEmpty
        || url.range(
          of: #"^https://prod-[a-f0-9]{16}\.t3coderelay\.com/mcp$"#, options: .regularExpression)
          != nil
    else {
      t3State = .failed
      t3Message = "Paste the HTTPS relay URL ending in /mcp."
      return
    }
    let request = UUID().uuidString
    t3Request = request
    t3URL = url
    UserDefaults.standard.set(url, forKey: "T3RelayURL")
    t3State = .checking
    t3Message = "Checking T3 access…"
    send(["type": "connectT3", "url": url, "request": request])
  }

  func decide(_ accepted: Bool, request: String) {
    guard let sessionID, useT3, approval?.id == request else { return }
    approval = nil
    send([
      "type": "approveT3", "id": sessionID, "request": request, "approved": accepted ? "yes" : "no",
    ])
  }

  func toggleAI() {
    if sharing {
      finishAI()
      send(["type": "disable"])
      return
    }
    guard canShare, let streamID else { return }
    let id = UUID().uuidString
    sessionID = id
    ai = .connecting
    error = ""
    send([
      "type": "enable", "t3": useT3 ? "on" : "off", "t3URL": useT3 ? t3URL : "", "id": id,
      "stream": streamID,
    ])
  }

  func askSkydive(_ text: String) -> Bool {
    let question = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard let sessionID, ai == .listening, !question.isEmpty, question.utf8.count <= 2000 else {
      return false
    }
    send(["type": "askSkydive", "id": sessionID, "text": question])
    return true
  }

  private func finishAI() {
    ai = .off
    approval = nil
    sessionID = nil
    activity = ""
    transcript = ""
    replies.stop()
  }

  func revealNotes() {
    do {
      try FileManager.default.createDirectory(at: notes, withIntermediateDirectories: true)
      NSWorkspace.shared.open(notes)
    } catch { self.error = "Could not open the notes folder." }
  }

  func handle(_ event: Event) {
    if let id = event.id, id != sessionID { return }
    switch event.type {
    case "tailnet":
      guard Interface.isTailnet(host) else { return }
      tailnet = TailnetStatus(rawValue: event.state ?? "") ?? .unknown
    case "t3":
      guard useT3, let t3Request, event.request == t3Request else { return }
      t3State = T3State(rawValue: event.state ?? "") ?? .failed
      t3Message = event.text ?? ""
      t3SignInURL = nil
      if t3State == .authorizing, let link = event.url, let url = URL(string: link),
        url.path == "/oauth/mcp/authorize", url.user == nil, url.password == nil,
        t3URL.isEmpty
          ? url.scheme == "http" && ["127.0.0.1", "[::1]", "localhost"].contains(url.host ?? "")
          : link.hasPrefix(String(t3URL.dropLast(4)) + "/oauth/mcp/authorize?")
      {
        t3SignInURL = url
        reopenT3SignIn()
      }
      if !t3Busy { self.t3Request = nil }
    case "account":
      authBusy = false
      signingIn = false
      connected = event.state == "connected"
      if !connected && sharing { toggleAI() }
      if let text = event.text { error = text }
    case "relay":
      if relay == .stopping && event.state != "stopped" { return }
      relay = RelayState(rawValue: event.state ?? "") ?? .stopped
      relayURL = relay == .active ? event.url ?? "" : ""
      relayExpiry = relay == .active ? Date().addingTimeInterval(Double(event.count ?? 1800)) : nil
      relayError = event.text ?? ""
    case "approval":
      if useT3, sharing, let request = event.request, let detail = event.text {
        approval = T3Approval(id: request, detail: detail)
      } else {
        approval = nil
      }
    case "stream":
      if event.state == "live" {
        display.reset()
        streamID = event.stream
        state = .live
      } else {
        endStream()
        state = .waiting
      }
    case "video": display.video(event)
    case "audio":
      guard let pcm = event.pcm else { return }
      display.hasAudio = true
      display.level = max(AudioOutput.level(pcm), display.level * 0.89)
      if monitorAudio {
        if input == nil { input = AudioOutput(rate: 48000) }
        do { try input?.play(pcm) } catch {
          toggleAudio()
          self.error = "Check your Mac audio output."
        }
      }
    case "obs": obsURL = event.text ?? ""
    case "memory": frameCount = event.count ?? 0
    case "test": testing = event.state == "running"
    case "ai":
      if let next = AssistantState(rawValue: event.state ?? ""), next != .off {
        if ai == .working && next != .working && activity.hasSuffix("…") { activity = "" }
        if let message = event.text { error = message }
        ai = next
      } else {
        finishAI()
        if let message = event.text { error = message }
      }
    case "reply":
      guard sharing, speak, let pcm = event.pcm else { return }
      try? replies.play(pcm)
    case "caption", "answer":
      guard sharing, let text = event.text, !text.isEmpty else { return }
      let role = event.type == "answer" ? "Skydive" : (event.role == "user" ? "You" : "Request")
      transcript = String(
        (transcript + (transcript.isEmpty ? "" : "\n\n") + role + "  " + text).suffix(4000))
      if event.type == "answer" && speak { replies.speak(text) }
    case "activity": activity = event.text ?? ""
    case "note": activity = "Note saved on this Mac"
    case "warning": error = event.text ?? ""
    case "fatal", "exit": fail(event.text ?? "The media helper quit. Select Restart to try again.")
    default: break
    }
  }
}
