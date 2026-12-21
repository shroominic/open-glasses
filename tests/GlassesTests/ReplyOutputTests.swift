import XCTest

@testable import Glasses

final class ReplyOutputTests: XCTestCase {
  typealias Device = ReplyOutput.Device

  private let glasses = Device(
    id: "one", name: "Xiaomi AI Glasses TEST", audioID: 12, bluetooth: true)
  private let speakers = Device(id: "mac", name: "Mac Speakers", audioID: 15)

  private func preferences() -> UserDefaults {
    let name = "local.openglasses.test.\(UUID().uuidString)"
    let defaults = UserDefaults(suiteName: name)!
    addTeardownBlock { defaults.removePersistentDomain(forName: name) }
    return defaults
  }

  func testGlassesMustBeBluetoothAudioOutputs() {
    XCTAssertTrue(glasses.isGlasses)
    XCTAssertTrue(Device(id: "a", name: "MIJIA Audio Glasses", bluetooth: true).isGlasses)
    XCTAssertTrue(Device(id: "b", name: "小米AI眼镜", bluetooth: true).isGlasses)
    XCTAssertFalse(Device(id: "c", name: "Xiaomi AI Glasses").isGlasses)
    XCTAssertFalse(Device(id: "d", name: "Xiaomi Buds", bluetooth: true).isGlasses)
    XCTAssertFalse(Device(id: "e", name: "Other Glasses", bluetooth: true).isGlasses)
  }

  func testPreferenceSurvivesDisconnectAndRecoversWithoutDefaultingToTheMac() throws {
    let defaults = preferences()
    var connected = [speakers]
    let output = ReplyOutput(defaults: defaults) { connected }
    XCTAssertEqual(output.selection, "system")
    XCTAssertTrue(output.available)
    XCTAssertEqual(output.devices.map(\.id), ["system", "xiaomi", "mac"])
    output.selection = "xiaomi"
    XCTAssertFalse(output.available)
    XCTAssertTrue(output.status.contains("Bluetooth"))
    // A malformed buffer would throw if it passed the offline guard.
    XCTAssertNoThrow(try output.play(Data([1])))
    connected.append(glasses)
    output.refresh()
    XCTAssertTrue(output.available)
    XCTAssertEqual(output.status, "")
    connected.removeLast()
    output.refresh()
    XCTAssertFalse(output.available)
    XCTAssertEqual(output.selection, "xiaomi")
    let reopened = ReplyOutput(defaults: defaults) { connected }
    XCTAssertEqual(reopened.selection, "xiaomi")
    XCTAssertFalse(reopened.available)
  }

  func testAmbiguityAndChangingHardwareIDsRequireAnExactUID() {
    var connected = [
      glasses, Device(id: "two", name: "MIJIA Glasses", audioID: 11, bluetooth: true),
    ]
    let output = ReplyOutput(defaults: preferences()) { connected }
    output.selection = "xiaomi"
    XCTAssertFalse(output.available)
    XCTAssertTrue(output.status.contains("Select one pair"))
    output.selection = glasses.id
    XCTAssertTrue(output.available)
    connected.removeFirst()
    output.refresh()
    XCTAssertFalse(output.available)
    XCTAssertEqual(output.devices.last?.id, glasses.id)
    var reconnected = glasses
    reconnected.audioID = 128
    connected.append(reconnected)
    output.refresh()
    XCTAssertTrue(output.available)
    XCTAssertEqual(output.devices.first { $0.id == glasses.id }?.audioID, 128)
    XCTAssertEqual(output.devices.filter { $0.id == glasses.id }.count, 1)
  }

  func testInvalidPCMStopsBeforeOpeningDevice() {
    let output = ReplyOutput(defaults: preferences()) { [] }
    XCTAssertThrowsError(try output.play(Data([1])))
    XCTAssertFalse(output.error.isEmpty)
    output.stop()
    XCTAssertTrue(output.error.isEmpty)
  }
}
