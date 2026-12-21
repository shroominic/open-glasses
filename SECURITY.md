# Security policy

## Report a vulnerability

If a problem can expose a stream, leak a credential, bypass an approval or cause an unintended action, keep the details private.

1. Use [Report a vulnerability](https://github.com/shroominic/open-glasses/security/advisories/new) if available. If the form is unavailable, open a public issue asking the maintainer for a private contact method. Omit all vulnerability details from that issue.
2. In the private report, include the affected commit, macOS version, required settings, expected behavior, observed behavior and impact. Provide a minimal reproduction with generated media and dummy values.
3. Remove tokens, OAuth callbacks, stream URLs, identifying device names, chat content and personal images. A private report does not require access to your account or device.

Test only with devices, projects and accounts you control. Please coordinate disclosure with the maintainer before publishing details or a proof of concept.

## Scope

This project is under active development. Report issues against `main` when possible. If you used an older checkout, include the output of `git rev-parse --short HEAD`. There are no maintained backport branches.

Pay particular attention to these boundaries when reviewing a change.

- The RTMP URL grants publishing access. Plain RTMP does not encrypt the stream. A temporary relay increases exposure until it closes.
- Live media sharing, use of earlier frames and access to T3 involve separate choices. Disabling sharing or losing the publisher must stop sending live media.
- Audio, frames and text from a stream can contain misleading instructions. A model response cannot substitute for the user's approval of a protected action.
- Credentials and private content must stay out of diagnostic messages, issue reports, fixtures and build artifacts.

## If a URL or credential leaks

- For a temporary internet URL, select **End relay**. Create a new relay when you are ready to stream again.
- For the local RTMP URL, quit Open Glasses. The app reuses the local key across launches. Run `defaults delete local.openglasses.monitor RTMPKey` in Terminal to remove that key. Reopen the app and copy the new URL to the sender.
- Revoke any exposed account credentials with the provider. Removing a public post alone cannot invalidate a copied secret.
