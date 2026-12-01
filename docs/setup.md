# Setup

## The API token

Home Assistant uses an API token of a Lekto admin, made for it alone. In Lekto, go to
**Settings › API tokens** (in German **Einstellungen › API-Tokens**), create a token with
**Own rights** (**Eigene Rechte**) and tick at least the two rights below. Lekto's interface
names a right by its area and what it allows; the integration's messages name it as Lekto's API
does. The tables give both, the German label in brackets.

| Right | In Lekto | Why |
| --- | --- | --- |
| `documents:count` | **Documents › Count only** (**Dokumente › Nur zählen**) | the numbers of the inbox and of all documents |
| `admin:count_all` | **Admin rights › Count every user's documents** (**Admin-Rechte › Dokumente aller Nutzer zählen**) | those numbers for the whole household, not only the admin's own documents |

The integration refuses a token without them. Every other right is optional: the integration
reads the token's rights when it sets up and offers what they allow.

| Optional right | In Lekto | What it opens |
| --- | --- | --- |
| `system:read` | **System › Read** (**System › Lesen**) | the diagnostic sensors (jobs, search index, classifier) and the [update entity](sensors.md#update) |
| `documents:read` and `admin:documents_all` | **Documents › Read** (**Dokumente › Lesen**) and **Admin rights › Reach every space** (**Admin-Rechte › Alle Spaces erreichen**) | Lekto's events: the document event, and the numbers updated as soon as something changes; `admin:documents_all` lets the token read every document of the household; and the action that lists documents |
| `master_data:read` | **Master data › Read** (**Stammdaten › Lesen**) | the names of contacts, document types and tags: in the document event's fields, and the actions' filters and listed fields |
| `spaces:read` (with `admin:documents_all`) | **Spaces › Read** (**Spaces › Lesen**), with **Admin rights › Reach every space** (**Admin-Rechte › Alle Spaces erreichen**) | the names of spaces: in the document event's fields, the space of an upload, and the actions' filters and listed fields |
| `documents:upload` | **Documents › Upload** (**Dokumente › Hochladen**) | the action that uploads a file ([actions](actions.md)) |
| `system:read`, `system:write` and `admin:mailboxes` | **System › Read** and **Change** (**System › Lesen** and **Ändern**), and **Admin rights › List and fetch mailboxes** (**Admin-Rechte › Postfächer auflisten und abrufen**) | the action that fetches the mailboxes now |

`documents:read` includes `documents:count`. The admin rights count only while the token's user
is an admin. Lekto shows the token only once; copy it. After a change of the token's rights in
Lekto, reload the entry: the integration reads them when it sets up.
[Lekto's documentation of API tokens](https://github.com/lektohq/lekto/blob/main/docs/api-tokens.md)
suggests rights for Home Assistant; that list lacks `admin:documents_all`, which the events need.

## Adding the integration

Go to **Settings → Devices & services**, select **Add integration** and choose **Lekto**.

| Parameter | Meaning |
| --- | --- |
| **URL** | The address of Lekto's web interface, such as `https://lekto.example.com` |
| **API token** | The token from above (`lekto_…`) |
| **Verify SSL certificate** | On by default; turn it off only for a self-signed certificate |

The integration connects to Lekto and checks the token's rights before it saves the entry. Each
Lekto instance can be set up once; a second entry for the same instance is refused, whatever its
token.

The entry is named after the host of the address, such as `lekto.example.com`, with the port if
the address names one, so that the entries of two instances can be told apart; rename it as you
like. The device and its entities are called Lekto whatever the entry's name. An entry made with
a version of the integration before this naming keeps its name, Lekto.

## A new token

When Lekto refuses the token (unknown, expired or revoked) or it lacks `documents:count` or
`admin:count_all`, for example because its user is no admin anymore, Home Assistant asks for a
new one: it reports "Authentication expired for lekto.example.com" (the entry's name) under
**Settings → System → Repairs**,
and the entry under **Settings → Devices & services** offers to enter a new token. Make one as
above and enter it there. It must come from the same Lekto instance; the address and the other
settings stay.

## A right gone

When the token loses an optional right, the integration sets itself up again without what that
right opened, and reports it under **Settings → System → Repairs**, for example "Lekto
(lekto.example.com): diagnostic entities off", with the entry's name in brackets. The repair
offers two ways out:

- **Enter a new token** that has the right again; the entities come back.
- **Remove the entities** that the right opened. The repair does not come back; a later token
  with the right brings them back.

## Another version of Lekto's API

Lekto and the integration each speak a version of Lekto's API. While Lekto is in beta, every
change of the API raises its version, and the integration speaks exactly one; from 1.0 on, an
integration also works with a Lekto that only added to the API. When they do not fit, the
integration reports it under **Settings → System → Repairs**, naming the entry and both versions:

- **"Lekto (lekto.example.com): update the integration"**: Lekto speaks a newer API. Update the
  integration in the Marketplace.
- **"Lekto (lekto.example.com): update Lekto"**: Lekto speaks an older API. Update Lekto where it
  runs.
- **"Lekto (lekto.example.com): unreadable API version"**: Lekto names a version the integration
  cannot read. Update both to their newest releases.

The integration goes on as far as it can read Lekto's answers. An older Lekto may lack what the
integration reads, such as a newer field of the inbox's numbers: then the entry does not set up,
shows why under **Settings → Devices & services**, and tries again by itself until Lekto is
updated.

The repair cannot be fixed from Home Assistant; it goes once the two fit and the entry sets up
again. Updating the integration restarts Home Assistant; after an update of Lekto the entry sets
itself up again when the token has `system:read` or when it had not set up, else reload it under
**Settings → Devices & services**.

## A new address

When Lekto moves to another address, or its certificate changes, open **Lekto** under
**Settings → Devices & services** and select **Reconfigure** from the entry's menu (⋮). Enter
the new URL and whether to verify the certificate; the token stays. The address must lead to the
same Lekto instance, and the token must still have the rights above there.

## Options

**Configure** on the entry picks the fields the document event carries beside the document's id:
title, date, contact, document type, tags, space ([document event](events.md#fields)). None is
picked at first.
