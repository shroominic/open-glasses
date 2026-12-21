import AVFoundation
import CoreAudio
import Observation

/// Only this player's output device changes. The stream monitor and other apps keep their routes.
@Observable final class ReplyOutput {
  struct Device: Identifiable, Equatable {
    let id: String
    let name: String
    var audioID: AudioDeviceID?
    var bluetooth = false

    var isGlasses: Bool {
      let label = name.lowercased()
      return bluetooth
        && ["xiaomi", "mijia", "小米", "米家"].contains(where: label.contains)
        && ["glasses", "眼镜", "眼鏡"].contains(where: label.contains)
    }
  }

  private static let presets = [
    Device(id: "system", name: "System default"),
    Device(id: "xiaomi", name: "Xiaomi AI Glasses"),
  ]
  private let defaults: UserDefaults
  private let outputs: () -> [Device]
  @ObservationIgnored private var listener: AudioObjectPropertyListenerBlock?
  @ObservationIgnored private var player: ReplyPlayer?
  @ObservationIgnored private var speech: AVSpeechSynthesizer?
  private(set) var devices = [Device]()
  private(set) var error = ""
  var selection: String {
    didSet {
      guard selection != oldValue else { return }
      defaults.set(selection, forKey: "ReplyDeviceUID")
      stop()
      refresh()
    }
  }

  private var destination: Device? {
    if selection == "xiaomi" {
      let matches = devices.filter(\.isGlasses)
      return matches.count == 1 ? matches.first : nil
    }
    return devices.first { $0.id == selection }
  }

  var available: Bool { selection == "system" || destination?.audioID != nil }
  var status: String {
    if available { return error }
    if selection != "xiaomi" { return "Connect the selected audio device to hear replies." }
    if devices.contains(where: \.isGlasses) { return "Select one pair of glasses by name." }
    return "Connect your glasses to this Mac via Bluetooth to hear replies."
  }

  init(defaults: UserDefaults = .standard, outputs: (() -> [Device])? = nil) {
    self.defaults = defaults
    self.outputs = outputs ?? Self.audioDevices
    selection = defaults.string(forKey: "ReplyDeviceUID") ?? "system"
    refresh()
    if outputs == nil {
      let block: AudioObjectPropertyListenerBlock = { [weak self] _, _ in self?.refresh() }
      var address = Self.address(kAudioHardwarePropertyDevices)
      if AudioObjectAddPropertyListenerBlock(
        AudioObjectID(kAudioObjectSystemObject), &address, .main, block) == noErr
      {
        listener = block
      }
    }
  }

  deinit {
    if let listener {
      var address = Self.address(kAudioHardwarePropertyDevices)
      AudioObjectRemovePropertyListenerBlock(
        AudioObjectID(kAudioObjectSystemObject), &address, .main, listener)
    }
  }

  func refresh() {
    let before = destination
    var choices = Self.presets + outputs()
    if !choices.contains(where: { $0.id == selection }) {
      choices.append(Device(id: selection, name: "Selected device (offline)"))
    }
    if devices != choices { devices = choices }
    if before != destination { stop() }
  }

  func stop() {
    let previous = speech
    speech = nil
    previous?.stopSpeaking(at: .immediate)
    player?.stop()
    player = nil
    error = ""
  }

  func speak(_ text: String) {
    guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
    stop()
    refresh()
    guard available else { return }
    // Render into memory. Direct synthesis follows the system output.
    let synth = AVSpeechSynthesizer()
    speech = synth
    synth.write(AVSpeechUtterance(string: text)) { [weak self, weak synth] raw in
      let copy = raw.copy() as? AVAudioPCMBuffer
      DispatchQueue.main.async {
        guard let self, let synth, self.speech === synth else { return }
        guard let copy, copy.frameLength > 0 else {
          self.speech = nil
          return
        }
        do {
          try self.enqueue(copy, streaming: false)
        } catch {
          self.failed()
        }
      }
    }
  }

  func play(_ pcm: Data) throws {
    guard available, !pcm.isEmpty else { return }
    do {
      try enqueue(ReplyPlayer.samples(pcm), streaming: true)
    } catch {
      failed()
      throw error
    }
  }

  private func failed() {
    stop()
    refresh()
    if available { error = "Could not play replies. Check the selected audio output." }
  }

  private func enqueue(_ buffer: AVAudioPCMBuffer, streaming: Bool) throws {
    guard available else { return }
    if player?.rate != buffer.format.sampleRate || player?.running != true {
      player?.stop()
      let next = try ReplyPlayer(device: destination?.audioID, rate: buffer.format.sampleRate)
      next.interrupted = { [weak self, weak next] in
        guard let self, let next, self.player === next else { return }
        self.stop()
        self.refresh()
      }
      player = next
    }
    try player?.enqueue(buffer, streaming: streaming)
    if !error.isEmpty { error = "" }
  }

  private static func address(
    _ selector: AudioObjectPropertySelector,
    _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal
  ) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(
      mSelector: selector, mScope: scope, mElement: kAudioObjectPropertyElementMain)
  }

  private static func audioDevices() -> [Device] {
    let system = AudioObjectID(kAudioObjectSystemObject)
    var list = address(kAudioHardwarePropertyDevices)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(system, &list, 0, nil, &size) == noErr, size > 0 else {
      return []
    }
    let stride = MemoryLayout<AudioDeviceID>.stride
    var ids = [AudioDeviceID](repeating: 0, count: Int(size) / stride)
    guard AudioObjectGetPropertyData(system, &list, 0, nil, &size, &ids) == noErr else { return [] }
    return ids.prefix(Int(size) / stride).compactMap { id in
      func string(_ selector: AudioObjectPropertySelector) -> String? {
        var key = address(selector)
        var value: Unmanaged<CFString>?
        var bytes = UInt32(MemoryLayout.size(ofValue: value))
        guard AudioObjectGetPropertyData(id, &key, 0, nil, &bytes, &value) == noErr else {
          return nil
        }
        return value?.takeRetainedValue() as String?
      }
      func number(_ selector: AudioObjectPropertySelector) -> UInt32 {
        var key = address(selector)
        var value: UInt32 = 0
        var bytes = UInt32(MemoryLayout.size(ofValue: value))
        guard AudioObjectGetPropertyData(id, &key, 0, nil, &bytes, &value) == noErr else {
          return 0
        }
        return value
      }
      var streams = address(kAudioDevicePropertyStreams, kAudioObjectPropertyScopeOutput)
      var bytes: UInt32 = 0
      guard AudioObjectGetPropertyDataSize(id, &streams, 0, nil, &bytes) == noErr, bytes > 0,
        number(kAudioDevicePropertyDeviceIsAlive) != 0,
        let uid = string(kAudioDevicePropertyDeviceUID), let name = string(kAudioObjectPropertyName)
      else { return nil }
      let transport = number(kAudioDevicePropertyTransportType)
      let bluetooth =
        transport == kAudioDeviceTransportTypeBluetooth
        || transport == kAudioDeviceTransportTypeBluetoothLE
      return Device(id: uid, name: name, audioID: id, bluetooth: bluetooth)
    }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
  }
}

private final class ReplyPlayer {
  enum Failure: Error { case unavailable, unsupportedFormat }
  private let engine = AVAudioEngine()
  private let node = AVAudioPlayerNode()
  private let device: AudioDeviceID?
  private let format: AVAudioFormat
  private var scheduled = 0
  private var observer: NSObjectProtocol?
  var interrupted: (() -> Void)?
  var rate: Double { format.sampleRate }
  var running: Bool { engine.isRunning }

  init(device: AudioDeviceID?, rate: Double) throws {
    self.device = device
    guard let format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1) else {
      throw Failure.unsupportedFormat
    }
    self.format = format
    let output = engine.outputNode
    if let device { try output.auAudioUnit.setDeviceID(device) }
    let hardware = output.outputFormat(forBus: 0)
    guard hardware.sampleRate > 0, hardware.channelCount > 0 else { throw Failure.unavailable }
    engine.attach(node)
    engine.connect(node, to: engine.mainMixerNode, format: format)
    try engine.start()
    try checkRoute()
    node.play()
    observer = NotificationCenter.default.addObserver(
      forName: .AVAudioEngineConfigurationChange, object: engine, queue: nil
    ) { [weak self] _ in
      // The callback runs on the audio engine's queue. Tear down only after it returns.
      DispatchQueue.main.async { [weak self] in self?.interrupted?() }
    }
  }

  deinit {
    if let observer { NotificationCenter.default.removeObserver(observer) }
  }

  /// Never enqueue private speech on a default device substituted for a disconnected headset.
  private func checkRoute() throws {
    if let device, engine.outputNode.auAudioUnit.deviceID != device { throw Failure.unavailable }
  }

  static func samples(_ data: Data) throws -> AVAudioPCMBuffer {
    let count = data.count / 2
    guard count > 0, data.count.isMultiple(of: 2),
      let format = AVAudioFormat(standardFormatWithSampleRate: 24000, channels: 1),
      let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(count)),
      let samples = buffer.floatChannelData?[0]
    else { throw Failure.unsupportedFormat }
    buffer.frameLength = buffer.frameCapacity
    data.withUnsafeBytes { raw in
      for i in 0..<count {
        samples[i] =
          Float(Int16(littleEndian: raw.loadUnaligned(fromByteOffset: i * 2, as: Int16.self)))
          / 32768
      }
    }
    return buffer
  }

  func enqueue(_ input: AVAudioPCMBuffer, streaming: Bool) throws {
    try checkRoute()
    if streaming && scheduled >= Int(rate) / 2 { return }
    let buffer: AVAudioPCMBuffer
    if input.format == format {
      buffer = input
    } else {
      guard let converter = AVAudioConverter(from: input.format, to: format),
        let converted = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: input.frameLength)
      else { throw Failure.unsupportedFormat }
      try converter.convert(to: converted, from: input)
      buffer = converted
    }
    let frames = Int(buffer.frameLength)
    scheduled += frames
    node.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self] _ in
      DispatchQueue.main.async {
        guard let self else { return }
        self.scheduled -= frames
        if self.scheduled == 0 {
          DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { [weak self] in
            if self?.scheduled == 0 { self?.stop() }
          }
        }
      }
    }
  }

  func stop() {
    node.stop()
    engine.stop()
  }
}
