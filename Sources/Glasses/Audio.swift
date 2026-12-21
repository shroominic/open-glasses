import AVFoundation
import Foundation

/// Only decoded stream audio and voice replies ever enter the output device.
final class AudioOutput {
  private let engine = AVAudioEngine()
  private let player = AVAudioPlayerNode()
  private let format: AVAudioFormat
  private var scheduledFrames = 0
  private var generation = 0

  init(rate: Double) {
    format = AVAudioFormat(standardFormatWithSampleRate: rate, channels: 1)!
    engine.attach(player)
    engine.connect(player, to: engine.mainMixerNode, format: format)
  }

  func play(_ data: Data) throws {
    if !engine.isRunning {
      try engine.start()
      player.play()
    }
    let count = data.count / 2
    guard count > 0, scheduledFrames < Int(format.sampleRate) / 2,
      let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: AVAudioFrameCount(count)),
      let samples = buffer.floatChannelData?[0]
    else { return }
    buffer.frameLength = AVAudioFrameCount(count)
    data.withUnsafeBytes { raw in
      for index in 0..<count {
        let sample = raw.loadUnaligned(fromByteOffset: 2 * index, as: Int16.self)
        samples[index] = Float(sample) / 32768
      }
    }
    scheduledFrames += count
    let current = generation
    player.scheduleBuffer(buffer, completionCallbackType: .dataPlayedBack) { [weak self] _ in
      DispatchQueue.main.async {
        guard let self, self.generation == current else { return }
        self.scheduledFrames -= count
      }
    }
  }

  func stop() {
    generation += 1
    scheduledFrames = 0
    player.stop()
    engine.stop()
  }

  static func level(_ data: Data) -> Double {
    var peak = 0
    data.withUnsafeBytes { raw in
      for offset in stride(from: 0, to: raw.count - 1, by: 2) {
        peak = max(peak, abs(Int(raw.loadUnaligned(fromByteOffset: offset, as: Int16.self))))
      }
    }
    return max(0, 1 + 20 * log10(Double(max(1, peak)) / 32768) / 54)
  }
}
