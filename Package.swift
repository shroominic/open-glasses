// swift-tools-version: 5.10
import PackageDescription

let package = Package(
  name: "OpenGlasses",
  platforms: [.macOS(.v14)],
  targets: [
    .executableTarget(name: "Glasses"),
    .testTarget(name: "GlassesTests", dependencies: ["Glasses"], path: "tests/GlassesTests"),
  ]
)
