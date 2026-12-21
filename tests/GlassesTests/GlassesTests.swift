import XCTest

@testable import Glasses

final class GlassesTests: XCTestCase {
  func testSplitEventsAndBinaryData() throws {
    var reader = EventReader()
    var output: [Event] = []
    let wire = """
      {"type":"video","jpeg":"AQID","width":1280,"height":720}
      {"type":"stream","state":"waiting"}

      """
    for byte in wire.utf8 { try reader.append(Data([byte])) { output.append($0) } }
    XCTAssertEqual(output.count, 2)
    XCTAssertEqual(output.first?.jpeg, Data([1, 2, 3]))
    XCTAssertEqual(output.last?.state, "waiting")
  }

  func testOnlyPrivateNetworks() {
    XCTAssertTrue(Interface.isPrivate("172.31.1.23"))
    XCTAssertFalse(Interface.isPrivate("172.32.1.23"))
    XCTAssertFalse(Interface.isPrivate("8.8.8.8"))
    XCTAssertTrue(Interface.isTailnet("100.64.0.1"))
    XCTAssertTrue(Interface.isTailnet("100.127.255.253"))
    XCTAssertFalse(Interface.isTailnet("100.128.1.1"))
  }

  func testAudioMeterHandlesSilenceAndFullRange() {
    XCTAssertEqual(AudioOutput.level(Data([0, 0])), 0)
    XCTAssertEqual(AudioOutput.level(Data([0, 128])), 1)
  }

  func testStreamDisconnectClearsPreviewAndMemory() {
    let monitor = Monitor()
    monitor.handle(Event(type: "stream", state: "live"))
    monitor.handle(Event(type: "memory", count: 5))
    monitor.handle(Event(type: "audio", pcm: Data([1, 1])))
    XCTAssertTrue(monitor.display.hasAudio)
    XCTAssertEqual(monitor.frameCount, 5)
    monitor.handle(Event(type: "stream", state: "waiting"))
    XCTAssertFalse(monitor.canShare)
    XCTAssertFalse(monitor.display.hasAudio)
    XCTAssertEqual(monitor.state, .waiting)
    XCTAssertEqual(monitor.frameCount, 0)
    monitor.handle(Event(type: "ai", id: "old-session", state: "listening"))
    XCTAssertFalse(monitor.sharing)
  }
}

extension GlassesTests {
  func testLoginDoesNotStartMediaOrT3() {
    let monitor = Monitor()
    monitor.handle(Event(type: "account", state: "connected"))
    XCTAssertTrue(monitor.connected)
    XCTAssertFalse(monitor.sharing)
    XCTAssertFalse(monitor.useT3)
    XCTAssertFalse(monitor.monitorAudio)
    monitor.toggleT3()
    XCTAssertTrue(monitor.useT3)
    XCTAssertFalse(monitor.sharing)
  }

  func testRelayNeverReplacesLocalKeyOrActivatesAI() {
    let monitor = Monitor()
    let original = monitor.url
    let temporary = "rtmp://example.test:1234/live/temporary"
    monitor.handle(Event(type: "relay", state: "active", count: 1800, url: temporary))
    XCTAssertEqual(monitor.url, temporary)
    XCTAssertFalse(monitor.sharing)
    XCTAssertNotNil(monitor.relayExpiry)
    monitor.handle(Event(type: "relay", state: "stopped"))
    XCTAssertEqual(monitor.url, original)
    XCTAssertNil(monitor.relayExpiry)
  }

  func testOldT3RequestIsIgnored() {
    let monitor = Monitor()
    monitor.toggleT3()
    monitor.handle(Event(type: "approval", id: "stale", text: "action", request: "id"))
    XCTAssertNil(monitor.approval)
  }

  func testNetworkCheckNeverStartsMediaOrChangesAddress() {
    let monitor = Monitor()
    let original = monitor.host
    monitor.handle(Event(type: "tailnet", state: "blocked"))
    XCTAssertEqual(monitor.tailnet, Interface.isTailnet(original) ? .blocked : .unknown)
    XCTAssertEqual(monitor.host, original)
    XCTAssertFalse(monitor.sharing)
    monitor.stop()
    XCTAssertEqual(monitor.tailnet, .unknown)
  }

  func testSkydiveAnswersAreSessionBoundAndClearWithTheStream() {
    let monitor = Monitor()
    monitor.speak = false
    XCTAssertFalse(monitor.askSkydive("test"))
    monitor.handle(Event(type: "answer", text: "late"))
    XCTAssertEqual(monitor.transcript, "")
    monitor.handle(Event(type: "ai", state: "listening"))
    monitor.handle(Event(type: "answer", id: "old-session", text: "stale"))
    monitor.handle(Event(type: "answer", text: "Red."))
    XCTAssertEqual(monitor.transcript, "Skydive  Red.")
    monitor.handle(Event(type: "stream", state: "waiting"))
    XCTAssertEqual(monitor.transcript, "")
    XCTAssertFalse(monitor.sharing)
  }
}
