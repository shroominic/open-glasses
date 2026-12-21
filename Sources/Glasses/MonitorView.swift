import SwiftUI

let mint = Color(red: 0.38, green: 0.93, blue: 0.81)
private let graphite = Color(red: 0.084, green: 0.094, blue: 0.105)
let secondaryText = Color.white.opacity(0.64)

struct MonitorView: View {
  @Bindable var monitor: Monitor
  @State private var copied = false
  @State private var copiedOBS = false
  @State private var expanded = false

  var body: some View {
    VStack(spacing: 0) {
      HStack(spacing: 12) {
        Image(systemName: "eyeglasses").font(.system(size: 23, weight: .semibold)).foregroundStyle(
          mint)
        Text("Open Glasses").font(.system(size: 16, weight: .semibold))
        Spacer()
        if monitor.relay == .stopped && (monitor.testing || monitor.state == .waiting) {
          Button {
            monitor.toggleTest()
          } label: {
            Label(
              monitor.testing ? "End test" : "Test stream",
              systemImage: monitor.testing ? "stop.fill" : "play.rectangle")
          }
          .buttonStyle(.plain)
          .padding(.horizontal, 12).padding(.vertical, 7)
          .background(.white.opacity(0.08), in: Capsule())
        }
        Button {
          expanded.toggle()
        } label: {
          Image(systemName: "sidebar.right").font(.system(size: 16))
        }.buttonStyle(.plain).help(expanded ? "Show controls" : "Hide controls")
      }
      .padding(.leading, 88).padding(.trailing, 22).frame(height: 58)
      Divider()
      HStack(spacing: 0) {
        VStack(spacing: 0) {
          PreviewPanel(monitor: monitor)
          HStack(spacing: 14) {
            Button {
              monitor.toggleAudio()
            } label: {
              Image(systemName: monitor.monitorAudio ? "speaker.wave.2.fill" : "speaker.slash.fill")
                .frame(width: 20)
            }
            .disabled(!monitor.display.hasAudio)
            .buttonStyle(.plain).help("Monitor the glasses audio locally")
            Meter(display: monitor.display)
            Spacer()
            Text(monitor.display.resolution)
            if monitor.display.fps > 0 { Text("\(monitor.display.fps) fps") }
            Label(
              monitor.statusLabel,
              systemImage: monitor.sharing ? "waveform" : "lock.fill"
            )
            .foregroundStyle(monitor.sharing ? mint : secondaryText)
          }
          .font(.system(size: 12, weight: .medium)).monospacedDigit()
          .padding(.horizontal, 22).frame(height: 54)
          if monitor.sharing { Conversation(monitor: monitor) }
        }
        if !expanded {
          Divider()
          ScrollView {
            VStack(alignment: .leading, spacing: 18) {
              receiver
              Divider()
              AssistantView(monitor: monitor)
            }.padding(22).frame(maxWidth: .infinity, alignment: .leading)
          }.frame(width: 334)
        }
      }
    }
    .background(graphite)
    .ignoresSafeArea(.container, edges: .top)
    .tint(mint)
    .sheet(item: Binding(get: { monitor.approval }, set: { _ in })) { item in
      ApprovalSheet(monitor: monitor, request: item).interactiveDismissDisabled()
    }
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification))
    { _ in
      if monitor.state == .waiting { monitor.checkNetwork() }
    }
  }

  private var receiver: some View {
    VStack(alignment: .leading, spacing: 15) {
      HStack {
        Text("Receiver").font(.system(size: 17, weight: .semibold))
        Spacer()
        Button(monitor.state == .stopped ? "Restart" : "Stop") {
          if monitor.state == .stopped { monitor.start() } else { monitor.stop() }
        }.controlSize(.small)
      }
      if monitor.relay == .stopped {
        Menu {
          ForEach(monitor.interfaces) { item in
            Button {
              monitor.start(item.host)
            } label: {
              if item.host == monitor.host {
                Label(item.label, systemImage: "checkmark")
              } else {
                Text(item.label)
              }
            }
          }
          Divider()
          Button("Refresh addresses") { monitor.start() }
        } label: {
          Label(
            monitor.interfaces.first { $0.host == monitor.host }?.label ?? monitor.host,
            systemImage: Interface.isTailnet(monitor.host) ? "network" : "wifi")
        }.disabled(monitor.state == .live || monitor.testing || monitor.authBusy)
      }
      if monitor.relay != .stopped || (monitor.state == .waiting && !monitor.testing) {
        RelayControl(monitor: monitor)
      }
      if monitor.relay == .stopped || monitor.relay == .active {
        VStack(alignment: .leading, spacing: 10) {
          Text(monitor.relay == .active ? "TEMPORARY RTMP URL" : "RTMP URL").font(
            .caption.weight(.semibold)
          ).foregroundStyle(secondaryText)
          Text(monitor.url)
            .font(.system(size: 13, design: .monospaced)).textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true).lineSpacing(3)
            .frame(maxWidth: .infinity, alignment: .leading)
          Button {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(monitor.url, forType: .string)
            copied = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) { copied = false }
          } label: {
            Label(
              copied ? "Copied" : "Copy RTMP URL", systemImage: copied ? "checkmark" : "doc.on.doc"
            )
            .fontWeight(.semibold).frame(maxWidth: .infinity).padding(.vertical, 9)
            .foregroundStyle(.black).background(mint, in: RoundedRectangle(cornerRadius: 8))
          }.buttonStyle(.plain)
        }
        .padding(14).background(.black.opacity(0.28), in: RoundedRectangle(cornerRadius: 13))
        .onChange(of: monitor.url) { copied = false }
      }
      if monitor.state == .live && !monitor.obsURL.isEmpty {
        Button {
          NSPasteboard.general.clearContents()
          NSPasteboard.general.setString(monitor.obsURL, forType: .string)
          copiedOBS = true
          DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) { copiedOBS = false }
        } label: {
          Label(copiedOBS ? "OBS source copied" : "Copy local OBS source", systemImage: "video")
        }.buttonStyle(.plain).foregroundStyle(mint).help(
          "Paste into OBS Media Source → Input. Set RTSP transport to TCP.")
      } else if monitor.relay != .stopped {
        EmptyView()
      } else if Interface.isTailnet(monitor.host) && monitor.state == .waiting {
        tailnetGuidance
      } else {
        Text(hint).foregroundStyle(secondaryText).lineSpacing(3).fixedSize(
          horizontal: false, vertical: true)
      }
    }
  }

  private var tailnetGuidance: some View {
    VStack(alignment: .leading, spacing: 8) {
      if monitor.tailnet == .blocked {
        Label("Tailscale blocks incoming connections", systemImage: "exclamationmark.triangle.fill")
          .foregroundStyle(.orange).fontWeight(.medium).fixedSize(horizontal: false, vertical: true)
        Text(
          "Use the same Wi-Fi as the glasses, or check Allow incoming connections in Tailscale settings."
        )
        .foregroundStyle(secondaryText).fixedSize(horizontal: false, vertical: true)
      } else {
        Text(hint).foregroundStyle(secondaryText).fixedSize(horizontal: false, vertical: true)
      }
      HStack {
        if let lan = monitor.interfaces.first(where: { Interface.isPrivate($0.host) }) {
          Button("Use \(lan.host)") { monitor.start(lan.host) }
            .disabled(monitor.authBusy || monitor.testing)
        }
        Button(monitor.tailnet == .checking ? "Checking…" : "Check again") {
          monitor.checkNetwork()
        }.disabled(monitor.tailnet == .checking)
      }.controlSize(.small)
    }
  }

  private var hint: String {
    if Interface.isTailnet(monitor.host) {
      switch monitor.tailnet {
      case .checking: return "Checking Tailscale settings on this Mac…"
      case .allowed:
        return
          "This Mac allows incoming Tailscale connections. The sender still needs a route and access to TCP port 1935."
      default:
        return
          "Check Allow incoming connections in Tailscale settings. The glasses need a route to this Mac."
      }
    }
    if monitor.host == "127.0.0.1" {
      return "Only this Mac can connect. Join Wi-Fi and refresh addresses to connect the glasses."
    }
    return "Use the same Wi-Fi as the glasses. Keep the stream URL private."
  }

}

private struct Meter: View {
  let display: Display
  var body: some View {
    HStack(spacing: 3) {
      ForEach(0..<18, id: \.self) { index in
        Capsule().fill(display.level * 18 > Double(index) ? mint : Color.white.opacity(0.16))
          .frame(width: 3, height: 12)
      }
    }.accessibilityLabel("Input level \(Int(display.level * 100)) percent")
  }
}

private struct PreviewPanel: View {
  let monitor: Monitor
  var body: some View {
    ZStack {
      Color.black
      if let image = monitor.display.image {
        Image(nsImage: image).resizable().scaledToFit()
      } else {
        RadialGradient(
          colors: [Color(red: 0.06, green: 0.115, blue: 0.12), Color(white: 0.029)],
          center: .center, startRadius: 0, endRadius: 400)
        VStack(spacing: 15) {
          Image(systemName: "viewfinder").font(.system(size: 68, weight: .ultraLight))
            .foregroundStyle(mint.opacity(0.65))
            .overlay {
              Image(systemName: "eyeglasses").font(.system(size: 27)).foregroundStyle(mint)
            }
            .padding(.bottom, 9)
          Text(
            monitor.testing
              ? "Starting test signal"
              : monitor.state == .waiting
                ? (monitor.tailnet == .blocked && monitor.relay == .stopped
                  ? "Tailscale is blocking the stream" : "Connect your Xiaomi glasses")
                : monitor.state.rawValue
          )
          .font(.system(size: 23, weight: .semibold))
          if monitor.state == .waiting && !monitor.testing {
            Text(
              monitor.tailnet == .blocked && monitor.relay == .stopped
                ? "Select the Mac’s local address under Receiver.\nCopy the new URL to the Xiaomi app and tap Start."
                : "Choose “Customize RTMP livestream” in the Xiaomi app.\nPaste the RTMP URL, then tap Start."
            )
            .multilineTextAlignment(.center).lineSpacing(5).foregroundStyle(secondaryText)
          } else if monitor.state == .stopped {
            Button("Restart receiver") { monitor.start() }
          } else {
            ProgressView().controlSize(.small)
          }
        }
      }
      VStack {
        HStack {
          Circle().fill(monitor.state == .live ? mint : .white.opacity(0.5)).frame(
            width: 7, height: 7)
          Text(monitor.testing ? "Test signal" : monitor.state.rawValue)
            .font(.system(size: 12, weight: .medium))
        }
        .padding(.horizontal, 11).padding(.vertical, 7).background(
          .black.opacity(0.55), in: Capsule()
        )
        .frame(maxWidth: .infinity, alignment: .leading)
        Spacer()
      }.padding(18)
    }
  }
}
