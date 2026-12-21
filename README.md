<img src="assets/icon.svg" width="76" height="76" alt="">

# Open Glasses

[![macOS checks](https://github.com/shroominic/open-glasses/actions/workflows/ci.yml/badge.svg)](https://github.com/shroominic/open-glasses/actions/workflows/ci.yml)
[![License MIT](https://img.shields.io/badge/license-MIT-51dfc1)](LICENSE)

Watch and hear a live stream from Xiaomi AI Glasses on your Mac. Use it as a local OBS source, ask about a scene, or ask what you saw in the last five minutes.

Open Glasses runs its own RTMP receiver. You can try it without glasses, a cloud account or a virtual audio driver. **The microphone monitor, AI sharing, visual memory, T3 access and internet relay all start off.** The app uses the incoming stream for video and sound. It does not capture the Mac camera, screen or microphone.

> **Experimental, source only.** This independent project has no affiliation with Xiaomi or OpenAI. Local viewing works on its own. The optional Skydive integration uses an unpublished interface. It can change or be unavailable for your account.

## Build and try it

Use a Mac with Xcode, [uv](https://docs.astral.sh/uv/) and Git. The app targets macOS 14 or later. The tested build uses Apple silicon, Xcode 26.6 and Python 3.12. The build uses uv to install the locked Python dependencies, verifies the MediaMTX download, and signs the app locally.

```sh
git clone https://github.com/shroominic/open-glasses.git
cd open-glasses
make build
open "dist/Open Glasses.app"
```

Wait for **Waiting for stream** and click **Test stream**. Look for color bars and a moving audio meter. The test runs for 15 seconds. It sends no media to an AI service. Quit any other receiver that uses the same address and port before starting.

| What you want to do | What you need |
| --- | --- |
| [View the glasses stream](#start-a-stream) | Xiaomi’s **Customize RTMP livestream** option and a network path to your Mac |
| [Use OBS](#obs) | An OBS Media Source on the same Mac |
| [Use a temporary internet address](#temporary-internet-address) | An ngrok account with TCP support |
| [Ask about a scene](#use-skydive) | Codex CLI signed in with ChatGPT and access to Skydive |
| [Hear answers in your glasses](#hear-answers-in-your-glasses) | A Bluetooth audio connection to the Mac |
| [Recall an earlier scene](#five-minute-memory) | Visual memory enabled before the event |
| [Talk to T3 Code](#t3-code-mcp) | A local or remote T3 Code MCP server and permission to use it |

**Keep stream URLs private.** Get consent before you capture people or share their conversations. The [security guide](SECURITY.md) explains how to replace a leaked key.

## Start a stream

1. Open **Open Glasses** on the Mac. Wait for **Waiting for stream**. Allow local network access if macOS asks and the network is trusted.
2. Choose one of the routes below. Select **Copy RTMP URL**. The full address includes a private publishing key.
3. On the phone, stop any existing camera recording and wait for the clip to save. In Xiaomi Glasses, choose **Customize RTMP livestream** and tap **Next**.
4. Check the glasses’ Wi-Fi. Start with **720P**, **25 or 30 fps** and **Auto** bit rate. Replace the entire RTMP URL and tap **Start**. Keep the Xiaomi app in the foreground.
5. Confirm a moving picture, frame rate and audio meter on the Mac. The phone’s timer alone does not confirm delivery. Use the speaker button to hear the stream on the Mac. Headphones help prevent feedback.

| Route | How to connect |
| --- | --- |
| Shared Wi-Fi | Select the local Mac address, usually **en0**. The glasses must be able to reach the Mac on TCP port 1935. RTMP is unencrypted. Use a trusted network. Guest networks can block this even when both devices are on the same Wi-Fi. |
| Different networks | While waiting, select **Create temporary internet URL** and **Open for 30 minutes**. Copy the new URL. End it early with **End relay**. |
| Tailscale | Use only when the sender or its gateway can route to the tailnet. Having Tailscale on the phone alone may be insufficient. **Check again** checks the Mac’s [incoming connection setting](https://tailscale.com/docs/features/client/manage-preferences). |
| This Mac only | Use for local tests or as the private destination for the internet relay. |

The app runs one primary RTMP server and accepts one publisher at a time. **Test stream** generates local bars and a tone for 15 seconds. This cannot prove reachability from the glasses. To check a local route from another computer, run `python3 scripts/check_rtmp.py MAC_IPV4` there, using just the selected IPv4 address.

### Temporary internet address

[ngrok TCP](https://ngrok.com/docs/gateway/endpoints/tcp) carries native RTMP. A standard [Cloudflare Tunnel TCP hostname](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/routing-to-tunnel/protocols/) requires client software the glasses cannot run. The Mac needs ngrok installed at `/opt/homebrew/bin/ngrok` with TCP enabled on the account. [Account limits and data charges](https://ngrok.com/pricing) apply.

The app starts a separate, publish-only MediaMTX listener on loopback. It generates a new random key for each relay, forwards the stream locally and terminates the relay after 30 minutes, on **End relay**, receiver stop or normal app exit. The app shows the expiry time. After expiry, generate and paste a new URL. Keep the Mac awake and connected. The primary receiver stays on its selected address. If that address changes, restart the receiver and create another temporary URL.

**Plain RTMP is unencrypted between the glasses and the relay.** Anyone with the temporary URL can send a stream. Public playback and administration are disabled. Use trusted local Wi-Fi for sensitive scenes. Do not post the URL. T3, OBS, sign-in, and the rest of the Mac are outside the tunnel.

## Use Skydive

1. Install the Codex CLI and sign in with your ChatGPT plan. Open Glasses checks the login and offers **Sign in with ChatGPT** when needed. The browser is used for sign-in. The ChatGPT desktop app can stay closed.
2. With a live picture and audio, turn on **Skydive** or press **⇧⌘L**. The app sends live glasses audio and video to OpenAI for the entire time the switch is on. Subscription limits apply. The built-in test stream cannot start Skydive.
3. Wait for **Listening**. Say “Hey GPT, what color is the object in front of me?” or type in **Ask Skydive**. Instructions ask Skydive to ignore ambient speech and stay silent unless addressed. This is a model instruction, with no local wake-word filter or speaker verification.
4. Toggle **Spoken replies** to hear or mute answers. The separate speaker button controls local monitoring of the glasses microphone. To save a note, say “Hey GPT, save a note to pick up milk.” Notes stay in `~/Library/Application Support/Open Glasses/Notes`.
5. Turn off Skydive to stop sharing and keep viewing. A publisher disconnect ends sharing. Reconnecting requires a new opt-in. The Xiaomi RTMP route exposes no hardware-button event.

### Hear answers in your glasses

1. Connect the glasses to the Mac as a Bluetooth audio output. If the phone needs the Bluetooth connection to keep streaming, try another headset instead.
2. Enable **Spoken replies**. Under **Reply output**, choose **Xiaomi AI Glasses** or the device by name. Select **Test voice**. This check uses local speech and works with Skydive off.
3. Leave the stream monitor muted to prevent feedback. The selected output applies only to answers. If that device disconnects, the app keeps displaying captions and stops sending speech to that device.

The RTMP stream carries audio from the glasses to the Mac. Playback uses a separate Bluetooth connection. Simultaneous RTMP and Bluetooth playback depends on the glasses and firmware and still needs hardware testing.

### How the connection works

The media helper requests a `skydive` session at the unpublished ChatGPT endpoint `https://chatgpt.com/realtime/sd`. The installed Codex app-server provides a ChatGPT session credential in memory for this request. No API key or copied sign-in file is required. Access depends on the account and the interface can change.

After Skydive confirms the session ID, the app attaches the glasses microphone and camera to WebRTC. Audio goes directly from the decoded stream to Opus. H.264 video carries capture times at up to 12 fps. The local viewer keeps the original stream rate. No virtual audio cable, desktop capture or Mac microphone is used. If Skydive is unavailable the session stops.

Skydive can issue computer commands. Open Glasses ignores desktop input such as clicks and keystrokes. It accepts text labels tied to recent frames and reads replies with the Mac speech synthesizer. Special labels request a local note or a visual recall query. Recall runs in a separate Codex text session that can receive the current image and request earlier images from memory. When enabled, T3 uses a registered function and its own temporary Codex session. The model can misinterpret speech or repeat a label. Review every consequential T3 action.

### T3 Code MCP

1. Turn on **T3 Code MCP**. You can connect before the glasses start streaming. The switch alone sends no audio or video.
2. Use **Edit** to select the local server or paste the HTTPS URL from T3 Code’s **Use T3 Code in another app (MCP)** screen. Open Glasses saves this address in your Mac preferences. The local option uses the running T3 Code server on this Mac.
3. If prompted, choose **Supervised** on the T3 Connect page. Use **Reopen sign-in page** if you lose the browser tab. Complete approval in this Mac’s browser within ten minutes. Keep the callback link private. Use **Try again** to start a new attempt. Codex stores the login.
4. Wait for **T3 server ready**. Open Glasses checks for project and thread access in an isolated Codex session and repeats the check before sharing media. Other configured MCP servers are disabled for this session.
5. With a live stream, turn on **Skydive**. Wait for **T3 available in Skydive**. Ask “Hey GPT, list my T3 projects.” Try “Read my latest chat” or select **Read latest T3 chat** to request a history read directly. Project details and thread listings can be read directly. Thread history requires approval because a read can mark a result as delivered. Waiting for thread updates is available when the server supports it.

The assistant registers `ask_t3` before media starts. The app rejects a missing registration. The T3 agent retains context for follow-ups in this session. Its answer goes directly to the transcript and the selected speaker. The app sends a completion status to the live model without copying the chat into the camera session. Audio from speakers can still reach the glasses microphone.

Review the full target and request on the Mac before choosing **Allow once** for a thread read, new task or message. The request expires after 90 seconds. New threads require `approval-required`. Existing threads retain their permissions, subject to the T3 authorization. Switching off T3 ends the current call. It does not cancel work already launched or revoke the browser grant.

### Five-minute memory

Enable **5-minute memory** before the event. The app samples up to two frames per second, skips similar views and retains periodic reference frames. It holds compressed images in RAM for up to five minutes, limited to 24 MB. It keeps no full recording or audio history. Disabling memory or losing the stream clears it. Turning off AI alone leaves enabled memory running.

Ask “Where did I put my phone?” or “What was in the fridge a minute ago?” The agent can request up to 40 time-labelled frames, including images from before the assistant was enabled. Brief views and small details can be missed.

### OBS

During a stream, select **Copy local OBS source**. In OBS add a **Media Source**, clear **Local File** and paste the URL into **Input**. Select RTSP over TCP. Copy the URL again after restarting the receiver. Playback is bound to loopback. OBS controls any recording or broadcast.

## Contribute

Start with the [contributor guide](CONTRIBUTING.md) for the source map, setup, focused tests and pull request process. You can work on the receiver and UI without signing in. Install FFmpeg with H.264 support and run the same checks as CI.

```sh
brew install ffmpeg
make check
```

Please use [issues](https://github.com/shroominic/open-glasses/issues) for reproducible bugs and proposals. Use [private reporting](SECURITY.md) for security problems. Do not attach real camera footage, login URLs or chat history.

## License

Open Glasses source is available under the [MIT License](LICENSE). Dependencies keep their own licenses. See [third-party software](THIRD_PARTY.md) before distributing a build.
