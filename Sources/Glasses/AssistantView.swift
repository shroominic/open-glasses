import SwiftUI

struct AssistantView: View {
  @Bindable var monitor: Monitor
  @State private var editAddress = false
  @State private var address = ""

  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      Toggle(isOn: Binding(get: { monitor.sharing }, set: { _ in monitor.toggleAI() })) {
        Label("Skydive", systemImage: "waveform")
          .font(.system(size: 17, weight: .semibold))
      }
      .toggleStyle(.switch)
      .disabled(!monitor.sharing && !monitor.canShare)
      .help("Start or stop sending glasses audio and video (⇧⌘L)")
      if monitor.authBusy {
        HStack {
          ProgressView().controlSize(.small)
          Text(monitor.signingIn ? "Finish in your browser" : "Checking sign-in…")
          if monitor.signingIn {
            Spacer()
            Button("Cancel") { monitor.account("cancelSignIn") }
          }
        }
      } else if monitor.connected {
        HStack(spacing: 6) {
          Circle().fill(monitor.sharing ? mint : secondaryText).frame(width: 6, height: 6)
          Text("ChatGPT plan")
          Spacer()
          Text(monitor.sharing ? monitor.ai.rawValue.capitalized : "Signed in")
        }.font(.callout).foregroundStyle(monitor.sharing ? mint : secondaryText)
        if !monitor.sharing {
          Text(
            "Switch on to send the glasses audio and video to Skydive. Say “Hey GPT” to ask a question."
          )
          .foregroundStyle(secondaryText).fixedSize(horizontal: false, vertical: true)
        }
      } else {
        Button("Sign in with ChatGPT") { monitor.account("signIn") }
          .disabled(!monitor.ready)
        Button("Check sign-in") { monitor.account("account") }.buttonStyle(.link).disabled(
          !monitor.ready)
      }
      if !monitor.activity.isEmpty {
        Text(monitor.activity).foregroundStyle(mint).fixedSize(horizontal: false, vertical: true)
      }
      if !monitor.error.isEmpty {
        Text(monitor.error).foregroundStyle(.orange).textSelection(.enabled).fixedSize(
          horizontal: false, vertical: true)
      }
      Toggle("T3 Code MCP", isOn: Binding(get: { monitor.useT3 }, set: { _ in monitor.toggleT3() }))
        .toggleStyle(.switch)
        .disabled(!monitor.ready || (monitor.sharing && !monitor.useT3))
        .help(
          "Allow project and thread access. Review thread reads, new tasks and messages on this Mac."
        )
      if monitor.useT3 {
        VStack(alignment: .leading, spacing: 7) {
          HStack {
            if monitor.t3Busy { ProgressView().controlSize(.small) }
            if monitor.t3State == .ready {
              Label(
                monitor.ai == .listening || monitor.ai == .working
                  ? "T3 available in Skydive" : "T3 server ready",
                systemImage: "checkmark.circle.fill"
              ).foregroundStyle(mint)
            } else {
              Text(monitor.t3Message).foregroundStyle(
                monitor.t3State == .failed ? Color.orange : secondaryText
              ).fixedSize(horizontal: false, vertical: true)
            }
            Spacer()
            if !monitor.sharing && !monitor.t3Busy {
              Button("Edit") {
                address = monitor.t3URL
                editAddress = true
              }
            }
          }
          if monitor.t3State == .failed {
            Button("Try again") { monitor.connectT3(monitor.t3URL) }
          } else if monitor.t3SignInURL != nil {
            Button("Reopen sign-in page") { monitor.reopenT3SignIn() }
              .buttonStyle(.link)
          }
          Text(monitor.t3URL.isEmpty ? "This Mac · Local MCP" : "T3 Connect · Remote MCP")
            .font(.caption).foregroundStyle(secondaryText)
          if monitor.t3State == .ready {
            if monitor.sharing {
              Button("Read latest T3 chat") { _ = monitor.askSkydive("Read my latest T3 chat.") }
                .disabled(monitor.ai != .listening)
            }
            Text(
              monitor.sharing
                ? "Review thread reads, tasks and messages here."
                : "Turn on Skydive to speak to T3. You approve thread reads, tasks and messages."
            )
            .foregroundStyle(secondaryText).font(.caption).fixedSize(
              horizontal: false, vertical: true)
          }
        }
        .sheet(isPresented: $editAddress) {
          VStack(alignment: .leading, spacing: 15) {
            Text("T3 Code connection").font(.title2.bold())
            Text(
              "Paste the remote MCP URL from T3 Connect. Leave it blank to use the server on this Mac."
            ).fixedSize(horizontal: false, vertical: true)
            TextField("https://prod-….t3coderelay.com/mcp", text: $address)
            HStack {
              Button("Use local server") { address = "" }
              Spacer()
              Button("Cancel") { editAddress = false }.keyboardShortcut(.cancelAction)
              Button("Connect") {
                editAddress = false
                monitor.connectT3(address)
              }.keyboardShortcut(.defaultAction)
            }
          }.padding(24).frame(width: 480)
        }
      }
      Toggle(
        "5-minute memory",
        isOn: Binding(get: { monitor.remember }, set: { _ in monitor.toggleMemory() })
      )
      .toggleStyle(.switch).disabled(!monitor.ready)
      .help("Keep selected images in RAM for recall. Switching off also stops sharing.")
      if monitor.remember {
        Text("\(monitor.frameCount) frames in RAM. Recall can send earlier frames to OpenAI.")
          .font(.caption).foregroundStyle(secondaryText).fixedSize(
            horizontal: false, vertical: true)
      }
      HStack {
        Button {
          monitor.revealNotes()
        } label: {
          Label("Notes", systemImage: "folder")
        }
        Spacer()
        Button {
          monitor.speak.toggle()
        } label: {
          Label(
            monitor.speak ? "Spoken replies" : "Replies muted",
            systemImage: monitor.speak ? "speaker.wave.2" : "speaker.slash")
        }
      }.buttonStyle(.plain).foregroundStyle(mint)
      if monitor.speak { ReplyControls(replies: monitor.replies) }
    }
  }
}

private struct ReplyControls: View {
  @Bindable var replies: ReplyOutput

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      Picker("Reply output", selection: $replies.selection) {
        ForEach(replies.devices) { device in Text(device.name).tag(device.id) }
      }
      .help("Choose where spoken answers play. Other Mac audio keeps its current output.")
      .onAppear { replies.refresh() }
      if !replies.status.isEmpty {
        Text(replies.status).foregroundStyle(.orange)
          .fixedSize(horizontal: false, vertical: true)
      }
      HStack {
        Button("Test voice") { replies.speak("Open Glasses. Audio connected.") }
          .disabled(!replies.available)
          .help("Play a local voice sample on the selected device")
        if !replies.available {
          Button("Bluetooth settings") {
            if let url = URL(string: "x-apple.systempreferences:com.apple.BluetoothSettings") {
              NSWorkspace.shared.open(url)
            }
          }.buttonStyle(.link)
        }
      }
    }
  }
}

struct Conversation: View {
  let monitor: Monitor
  @State private var question = ""
  private func ask() {
    if monitor.askSkydive(question) { question = "" }
  }
  var body: some View {
    if !monitor.transcript.isEmpty {
      ScrollViewReader { proxy in
        ScrollView {
          Text(verbatim: monitor.transcript).textSelection(.enabled).lineSpacing(3)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 5).id("latest")
        }
        .onChange(of: monitor.transcript, initial: true) { _, _ in
          proxy.scrollTo("latest", anchor: .bottom)
        }
      }.frame(height: 105)
        .padding(.horizontal, 22).padding(.bottom, 12)
    }
    HStack {
      TextField("Ask Skydive", text: $question)
        .textFieldStyle(.plain).onSubmit(ask)
      Button(action: ask) {
        Image(systemName: "arrow.up.circle.fill").font(.title2)
      }
      .buttonStyle(.plain).foregroundStyle(mint)
      .disabled(
        question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
          || question.utf8.count > 2000
      )
      .accessibilityLabel("Ask Skydive")
    }
    .disabled(monitor.ai != .listening)
    .padding(10).background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 10))
    .padding(.horizontal, 22).padding(.bottom, 16)
  }
}

struct ApprovalSheet: View {
  let monitor: Monitor
  let request: T3Approval
  var body: some View {
    VStack(alignment: .leading, spacing: 16) {
      Text("Allow this T3 Code action?").font(.title2.bold())
      Text("Review the target and the full request. Approval applies once.").foregroundStyle(
        .secondary)
      ScrollView {
        Text(verbatim: request.detail).font(.system(.body, design: .monospaced))
          .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
      }.frame(height: 240)
      HStack {
        Spacer()
        Button("Decline") { monitor.decide(false, request: request.id) }.keyboardShortcut(
          .cancelAction)
        Button("Allow once") { monitor.decide(true, request: request.id) }.buttonStyle(
          .borderedProminent)
      }
    }.padding(24).frame(width: 520)
  }
}

struct RelayControl: View {
  let monitor: Monitor
  @State private var confirm = false

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      if monitor.relay == .stopped {
        Button {
          confirm = true
        } label: {
          Label("Create temporary internet URL", systemImage: "globe")
        }.buttonStyle(.plain).foregroundStyle(mint)
          .confirmationDialog(
            "Open a temporary RTMP input?", isPresented: $confirm, titleVisibility: .visible
          ) {
            Button("Open for 30 minutes") { monitor.toggleRelay() }
            Button("Cancel", role: .cancel) {}
          } message: {
            Text(
              "Glasses video and audio will travel to ngrok over unencrypted RTMP. Anyone with the URL can send a stream. Public playback is disabled. Your ngrok usage limits apply."
            )
          }
        if !monitor.relayError.isEmpty {
          Text(monitor.relayError).foregroundStyle(.orange).fixedSize(
            horizontal: false, vertical: true)
        }
      } else {
        HStack {
          Label("Internet relay", systemImage: "globe").foregroundStyle(mint)
          Spacer()
          Button("End relay") { monitor.toggleRelay() }
            .controlSize(.small).disabled(monitor.relay == .stopping)
        }
        if let expiry = monitor.relayExpiry {
          Text("Closes at \(expiry.formatted(date: .omitted, time: .standard)) · ngrok")
            .monospacedDigit().foregroundStyle(secondaryText)
          Text("Unencrypted RTMP input. Keep this URL private.")
            .font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
        } else {
          Text(monitor.relay == .stopping ? "Closing relay…" : "Opening relay…").foregroundStyle(
            secondaryText)
        }
      }
    }
  }
}
