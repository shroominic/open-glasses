import Foundation

struct Event: Decodable {
  let type: String
  var id: String?
  var state: String?
  var stream: String?
  var text: String?
  var role: String?
  var count: Int?
  var width: Int?
  var height: Int?
  var jpeg: Data?
  var pcm: Data?
  var request: String?
  var url: String?
}

struct EventReader {
  private var pending = Data()
  private let decoder = JSONDecoder()

  mutating func append(_ data: Data, handle: (Event) -> Void) throws {
    var start = data.startIndex
    while let end = data[start...].firstIndex(of: 10) {
      pending.append(data[start..<end])
      let event = try decoder.decode(Event.self, from: pending)
      pending.removeAll(keepingCapacity: true)
      handle(event)
      start = end + 1
    }
    pending.append(data[start...])
  }
}

final class MediaHelper {
  private let process = Process()
  private let input = Pipe()
  private let output = Pipe()

  func launch(host: String, key: String, notes: URL, event: @escaping (Event) -> Void) throws {
    let helpers = Bundle.main.bundleURL.appendingPathComponent("Contents/Resources")
    let bundled = helpers.appendingPathComponent("glasses-media/glasses-media")
    if FileManager.default.isExecutableFile(atPath: bundled.path) {
      process.executableURL = bundled
      process.arguments = ["--binary", helpers.appendingPathComponent("mediamtx").path]
    } else {
      // swift run from the project root, for development.
      let root = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
      process.executableURL = root.appendingPathComponent(".venv/bin/python")
      process.arguments = [
        "-m", "bridge.main", "--binary", root.appendingPathComponent(".tools/mediamtx").path,
      ]
    }
    process.arguments! += ["--host", host, "--notes", notes.path]
    process.environment = [
      "HOME": NSHomeDirectory(), "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
      "LANG": "en_US.UTF-8",
    ]
    process.standardInput = input
    process.standardOutput = output
    try process.run()
    try send(["key": key])
    let reader = output.fileHandleForReading
    DispatchQueue.global(qos: .userInitiated).async {
      var parser = EventReader()
      do {
        // read(upToCount:) can wait for a full buffer on a pipe on macOS.
        // A lone waiting/disconnect event must reach the UI immediately.
        while true {
          let chunk = reader.availableData
          if chunk.isEmpty { break }
          try parser.append(chunk) { result in
            DispatchQueue.main.async { event(result) }
          }
        }
      } catch {
        DispatchQueue.main.async {
          event(Event(type: "fatal", text: "Could not read the media stream."))
        }
      }
      DispatchQueue.main.async { event(Event(type: "exit")) }
    }
  }

  func send(_ command: [String: String]) throws {
    var data = try JSONEncoder().encode(command)
    data.append(10)
    try input.fileHandleForWriting.write(contentsOf: data)
  }

  func stop() {
    try? input.fileHandleForWriting.close()
  }

  deinit { stop() }
}
