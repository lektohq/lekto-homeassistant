# Supported versions and functions

## Lekto

This release of the integration works with Lekto 0.19.1 or newer. A newer Lekto than the
integration knows works as far as the integration knows it: a newer release of the integration
may use more of it. An older Lekto raises a repair that says to update Lekto; it may keep the
entry from setting up ([setup](setup.md#an-older-lekto)).
The integration needs only Lekto's address and an API token.

One entry is one Lekto instance and gets one device, **Lekto**. Several instances need an entry
each, with a token each.

## Functions

| What | Where | Needs |
| --- | --- | --- |
| Sensors: the inbox's numbers, its worst lane, all documents | [Sensors](sensors.md) | the required rights |
| Diagnostic sensors: health, jobs, search index, classifier | [Sensors](sensors.md#diagnostic-sensors) | `system:read` (health: none) |
| Update entity: the newest release of Lekto | [Sensors](sensors.md#update) | `system:read` |
| Document event: received, filed, review required, date reached, with chosen fields | [Document event](events.md) | `documents:read`, `admin:documents_all` |
| Actions: upload, fetch the mailboxes, count, list documents | [Actions](actions.md) | each its own |
| Repairs: a right gone, a Lekto too old | [Setup](setup.md#a-right-gone) | |
| Diagnostics for a problem report | [Diagnostics](diagnostics.md) | |

The [setup](setup.md#the-api-token) lists every right and what it opens.
