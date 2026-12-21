#!/usr/bin/env swift
import AppKit

// Render the README artwork at each macOS icon size, including Retina sizes.
guard CommandLine.arguments.count == 2 else {
  fputs("Usage: swift scripts/icon.swift OUTPUT.icns\n", stderr)
  exit(2)
}
let output = URL(fileURLWithPath: CommandLine.arguments[1]).standardizedFileURL
let artwork = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
  .deletingLastPathComponent().appendingPathComponent("assets/icon.svg")
guard let image = NSImage(contentsOf: artwork) else {
  fputs("Cannot load \(artwork.path)\n", stderr)
  exit(1)
}

let files = FileManager.default
let directory = files.temporaryDirectory.appendingPathComponent("\(UUID()).iconset")
try files.createDirectory(at: output.deletingLastPathComponent(), withIntermediateDirectories: true)
try files.createDirectory(at: directory, withIntermediateDirectories: true)
defer { try? files.removeItem(at: directory) }

for size in [16, 32, 128, 256, 512] {
  for scale in [1, 2] {
    let pixels = size * scale
    let png = try autoreleasepool {
      let bitmap = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
        colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
      )!
      NSGraphicsContext.saveGraphicsState()
      defer { NSGraphicsContext.restoreGraphicsState() }
      NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
      NSGraphicsContext.current?.imageInterpolation = .high
      image.draw(in: NSRect(x: 0, y: 0, width: pixels, height: pixels))
      guard let data = bitmap.representation(using: .png, properties: [:]) else {
        throw CocoaError(.fileWriteUnknown)
      }
      return data
    }
    let retina = scale == 2 ? "@2x" : ""
    try png.write(to: directory.appendingPathComponent("icon_\(size)x\(size)\(retina).png"))
  }
}
let iconutil = Process()
iconutil.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
iconutil.arguments = ["-c", "icns", directory.path, "-o", output.path]
try iconutil.run()
iconutil.waitUntilExit()
if iconutil.terminationStatus != 0 { throw CocoaError(.fileWriteUnknown) }
