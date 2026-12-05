# Troubleshooting

## Setting up fails

| Message | Cause and fix |
| --- | --- |
| Failed to connect to Lekto | Home Assistant cannot reach the address: check the URL (with `https://` or `http://` and the port), that Lekto runs, and the certificate; for a self-signed one, turn off **Verify SSL certificate** |
| The address carries a user or a password | Enter the address without them, such as `https://lekto.example.com`: the token alone signs in. An entry set up with such an address before fails with this message; **Reconfigure** it |
| Lekto does not accept the token | The token is unknown, expired or revoked: make a new one in Lekto. Or it was not copied whole (a blank inside it, a character other than ASCII): copy it again |
| The token lacks rights | The token misses `documents:count` or `admin:count_all`; the token's user must be an active admin ([setup](setup.md#the-api-token)) |
| The server does not answer as Lekto does | The server refuses the request, as a proxy does with a 404 while Lekto starts: the entry tries again by itself. An answer that is no Lekto's (the address leads to something else: check it), or a Lekto too old for this integration (update it, [supported versions](supported.md)), is not tried again: after fixing it, reload the entry |
| Failed to fetch the numbers from Lekto: Lekto's answer to GET /api/v1/inbox/summary is no InboxSummaryOut | Lekto is older than this integration and lacks what it reads; a repair says "update Lekto". Update Lekto; the entry then sets up by itself ([an older Lekto](setup.md#an-older-lekto)) |
| Lekto is too old for this (… needs Lekto … or newer; this is Lekto …) | The entry or an action needs something a newer Lekto brings: update Lekto ([an older Lekto](setup.md#an-older-lekto)) |
| This Lekto instance is already set up | Each instance is set up once; to change its address, use **Reconfigure** on the existing entry |
| Lekto at this address is another instance than the one set up | When reconfiguring or entering a new token: the address or token belongs to another Lekto instance; use the one the entry was set up with, or remove the entry and add the other instance |
| Unexpected error | Something the integration did not expect; turn on the debug log (below) and report it |

## After setup

- **The sensors are unavailable.** Lekto does not answer; the log says why once, and again when
  it answers. They come back by themselves.
- **Only Search index waiting or Confirmations since training is unavailable.** Lekto runs
  without that service, or it fails; the log says "Lekto's search index does not answer" (or its
  classifier) once, and "answers again" once it is back.
- **"Lekto (…): … off" under Repairs.** The token of the entry named in brackets lost a right;
  see [a right gone](setup.md#a-right-gone).
- **"Lekto (…): update Lekto" under Repairs.** Lekto is older than the integration needs; see
  [an older Lekto](setup.md#an-older-lekto).
- **Home Assistant asks for a new token.** Lekto no longer accepts the token or it lost a required
  right; enter a new one ([a new token](setup.md#a-new-token)).
- **The entry fails with "another Lekto instance".** The address now leads to another instance:
  **Reconfigure** the entry with the right address.
- **The document event does not exist.** It needs `documents:read` and `admin:documents_all`
  ([setup](setup.md#the-api-token)).
- **The document event is unavailable.** The integration has no connection to Lekto's event
  stream; the log says "Lost the event stream" once, with the reason, and "The event stream is
  back" once it flows again. The integration connects again by itself: five seconds after a stream
  that flowed for a while, twice as long after each try that fails or breaks off at once, up to
  five minutes, and longer when Lekto asks it to, a day at most. When the sensors' numbers come
  back after a failed fetch while it waits, it tries at once, unless Lekto asked it to wait. So
  after Lekto was down, for an update or a restart, the event comes back with the sensors, up to a
  minute after Lekto; Lekto
  does not send the events of that time again, so they do not fire. If it comes and goes, a
  firewall or proxy between Home Assistant and Lekto cuts long connections; if it stays
  unavailable while the sensors work, a proxy holds the stream back instead of passing it on as it
  comes.
- **An automation misses a document event.** Let its trigger skip only changes from
  `unavailable`, not from `unknown` ([document event](events.md)).
- **An action fails with "lacks the rights".** Each action needs rights of its own
  ([actions](actions.md)); give them to a new token.

## Debug log

To see more of what the integration does, turn on debug logging: open **Lekto** under
**Settings → Devices & services** and select **Enable debug logging** from the entry's menu (⋮).
Reproduce the problem, then select **Disable debug logging**; Home Assistant offers the log as a
download. Attach it, with the [diagnostics](diagnostics.md), to a problem report on
[GitHub](https://github.com/lektohq/lekto-homeassistant/issues). Neither holds the token.
