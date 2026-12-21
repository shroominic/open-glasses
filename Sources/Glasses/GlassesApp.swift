import SwiftUI

@main
struct GlassesApp: App {
  @State private var monitor = Monitor()

  init() {
    signal(SIGPIPE, SIG_IGN)
    NSApplication.shared.setActivationPolicy(.regular)
  }

  var body: some Scene {
    Window("Open Glasses", id: "monitor") {
      MonitorView(monitor: monitor)
        .frame(minWidth: 885, minHeight: 560)
        .preferredColorScheme(.dark)
        .onAppear {
          monitor.start()
          NSApp.activate(ignoringOtherApps: true)
        }
        .onDisappear { monitor.stop() }
        .onReceive(
          NotificationCenter.default.publisher(for: NSApplication.willTerminateNotification)
        ) { _ in
          monitor.stop()
        }
    }
    .windowStyle(.hiddenTitleBar)
    .defaultSize(width: 1100, height: 738)
    .commands {
      CommandMenu("Stream") {
        Button(monitor.sharing ? "Turn Skydive Off" : "Turn Skydive On") {
          monitor.toggleAI()
        }
        .keyboardShortcut("l", modifiers: [.command, .shift])
        .disabled(!monitor.sharing && !monitor.canShare)
        Button("Open Notes") { monitor.revealNotes() }
          .keyboardShortcut("n", modifiers: [.command, .shift])
      }
    }
  }
}
