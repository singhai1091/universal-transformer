# Parley

**Where every system meets.**

> Parley turns your mapping sheets and sample files into governed, signed-off
> integrations in days, not months, for organisations of any size, in any industry.

Parley is an industry-neutral, configurable B2B middleware for any landscape where applications
need to exchange data: banking, insurance, retail, logistics, healthcare, telecom or
the public sector. It takes requests in **JSON, XML, CSV or TXT** (including
fixed-width flat files and XSLT), transforms them into whatever format the target
system expects, delivers them over **HTTP (JWT / OAuth2 / API key / Basic)** or
**message queues (Kafka, RabbitMQ)**, and stores every request and response for
issue analysis. A web UI lets support teams find a failed message, fix the payload
and resend it.

Every problem Parley finds becomes a numbered **incident** (INC000001) that says where it happened, why and the
likely fix, can be fixed with Envoy after a person confirms, and can be raised in Jira, ServiceNow or a Microsoft
Teams channel. Names, addresses and text in **French, Thai, Greek, Arabic and Chinese** are read, checked, matched,
documented and delivered without losing a character, and the screens can be shown in those languages.
Integration changes can be reviewed as **pull requests in Git** (GitHub, GitLab, Azure DevOps, Bitbucket).

Everything about an integration, including formats, field mapping, **tag names**, auth
and queues, lives in a YAML file. Changing a tag name means editing the file (or
the UI editor), not the code.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design and
[docs/ROADMAP.md](docs/ROADMAP.md) for what we're building next to stand out.

*Parley was first developed under the working name "Universal Transformer". Technical
identifiers from that time (the `UT_` environment variables, the `universal-transformer`
service name on Render) are kept so existing deployments keep working.*

## Try it online (free, about 5 minutes)

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/singhai1091/universal-transformer)

1. Click the button and sign in to Render with your GitHub account (no credit card needed for the free plan).
2. When asked for `UT_INITIAL_ADMIN_PASSWORD`, type the password you want for the `admin` user.
3. Click **Deploy Blueprint**. The first build takes a few minutes.
4. Open the `https://universal-transformer-xxxx.onrender.com` link and sign in as `admin`.

Free-plan notes: the app sleeps after 15 minutes without traffic, and the next visit takes about a
minute to wake it. Users, messages and config edits are kept in the PostgreSQL database.

Every feature, how to use and configure it, what to expect and what to check when it fails: [docs/DESIGN.md](docs/DESIGN.md).

## Creating integrations from files

The **Integrations** menu opens the list of integrations; its ▾ has **New integration…**, **Partners from a
template…**, **Change many integrations…**, **Draft with Envoy…** (when Envoy is on) and the **Playground**. On a
selected integration the toolbar keeps Tests, Test connection, Ask Envoy and Submit for approval; **More ▾** holds
the mapping sheet, audit pack, history, Test in Playground, Rule from words and, last, Request deletion.

In **Integrations ▾**, **New integration…** offers four ways to start:

| Option | You upload | What happens |
|---|---|---|
| From sample files | An example source message, and optionally an example target message (JSON, XML, CSV, flat file) | Formats are detected, every field is listed, and source fields are matched to target fields by name (including `debtor.name` → `DebtorName` and repeating items). You review the matches, add fixed values or rules, and get a ready config. |
| From a mapping spreadsheet | `.xlsx` or `.csv` with columns such as *Source field, Target field, Rule, Default, Mandatory, Description* | Each row becomes a mapping rule; free-text rules are kept as notes for the specification. |
| Import a config file | An integration `.yaml` / `.json` | Validated and loaded into the editor. |
| Blank template | – | An empty config. |

Every route ends in the editor: test it in the Playground, then **Submit for approval**.

## Specifications and sign-off

Each integration has a **Specification** view next to its configuration.

- **Generated from the config:** interfaces and security, formats, the field-mapping table
  with each rule in plain words, response handling, error handling and retries, data
  protection, and an example (your sample input with the real transformed output).
- **Business details you add:** purpose, source and target systems, owners, volumes,
  assumptions.
- **Sign-off:** the author picks the reviewers, and every one of them must sign off. A
  reviewer can request changes with a comment, which returns the spec to the author.
  Sign-offs show in **Approvals → Spec sign-offs**.
- **Locked versions:** a signed-off version can't be edited. Changes need a new version,
  and the older one becomes *superseded*.
- **Download:** PDF or Word (`.docx`).
- **Go-live rule (optional):** in **Admin › Settings**, admins can require a signed-off
  specification before a config change can be approved. The spec must describe exactly
  the proposed config (matched by fingerprint).
- **Who can write specs:** the `analyst` role (permission `specs.edit`) writes and submits
  specifications without being able to change configs. Reviewers can be anyone who can
  see integrations.

## Sign-in, two-factor authentication and permissions

**Sign-in.** People sign in with a username and password. Sessions use an HttpOnly cookie
that expires after 8 hours. Five failed attempts lock the account or IP for 5 minutes.

**Two-factor authentication (2FA).** Anyone can turn on 2FA from the menu under their name:
scan the QR code with an authenticator app (Google Authenticator, Microsoft Authenticator,
Authy, 1Password) and enter the 6-digit code. They get 10 one-time recovery codes for a lost
phone. Admins can **require 2FA for everyone** (Users and roles tab, or `UT_REQUIRE_2FA=true`)
and can reset a person's 2FA. 2FA secrets are encrypted with `UT_SECRET_KEY`.

**Permissions.** What a person can do comes from the permissions of their role:

| Permission | Meaning | viewer | operator | approver | admin |
|---|---|:-:|:-:|:-:|:-:|
| `messages.view` | See messages, payloads and stats | ✓ | ✓ | ✓ | ✓ |
| `messages.resend` | Resend messages, original or edited | | ✓ | | ✓ |
| `integrations.view` | See configs, run previews | ✓ | ✓ | ✓ | ✓ |
| `integrations.approve` | Approve or reject integration changes (checker) | | | ✓ | ✓ |
| `specs.edit` | Write specifications and send them for sign-off (also in the built-in `analyst` role) | | | | ✓ |
| `integrations.edit` | Propose new, changed or deleted integrations (maker) | | | | ✓ |
| `users.manage` | Manage users, reset passwords and 2FA | | | | ✓ |
| `roles.manage` | Manage roles and security settings | | | | ✓ |

Admins can create custom roles from the first five permissions. The last three are reserved
for the admin role, so **only admins can add or change integration files and formats**.

**Maker–checker for integration changes.** Saving or deleting an integration doesn't change
anything straight away. It creates a change request. A *different* person with
`integrations.approve` reviews the diff in the **Approvals** tab and approves (it goes live
at once) or rejects it with a reason. The maker can withdraw it. Rules:

- Nobody can approve their own change, and the automation token can propose but never approve.
- One pending change per integration at a time.
- If the live config changed after the proposal, approval is refused (marked *conflict*),
  so nobody approves an outdated diff.
- Every approved version records who made it and who approved it.

> With a single admin you can't change integrations: create a second user with the
> `approver` role first.

The first `admin` account is created on first start from `UT_INITIAL_ADMIN_PASSWORD`. If that
is not set, a random password is printed in the server log. New users get a temporary password
and must change it at first sign-in. For automation, the `X-Admin-Token` header
(`UT_ADMIN_TOKEN`) works as an admin that can propose but not approve changes.

## Protected fields (masking and field-level encryption)

List sensitive keys in an integration's `protect_fields` (for example `[account, nric, passport]`).
Their values are encrypted (AES-256-GCM) in every copy Parley keeps — request, output, responses, lineage,
saved test cases and repairs — and shown masked, e.g. `XXXX-XXXX-9012` (`protect_show: last4 | first2last4 | none`).
Resend, retries, repairs and regression tests decrypt them and use the real values; when you edit and resend,
masked values you leave as shown keep their real value.

Fields can also be chosen on a screen: **Data maintenance › Protected fields** (permission `data.protect`).
A rule applies to all integrations, chosen integrations, or one message, and can also protect messages already
stored (a background job). On a message, select a value and choose **Protect this field**.

Set `UT_DATA_KEY` (32 random bytes, base64: `python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"`)
outside the database. To rotate, move the old key into `UT_DATA_KEYS_OLD` (`id:key,…`) and give the new one a
`UT_DATA_KEY_ID`. New values use the new key at once. To move values stored earlier onto it, an administrator
calls `POST /api/v1/protection/rekey` (a background job with progress, audited); `GET /api/v1/protection/keys`
shows which keys stored values still use and which old keys can now be removed from `UT_DATA_KEYS_OLD`.
Without `UT_DATA_KEY` a fallback key is used and Admin › About shows a warning.
Seeing the full values needs the `data.unmask` permission (admin only by default) and a reason; every time is
recorded in the audit log as `data.unmasked`.

## Secrets (environment, HashiCorp Vault, AWS Secrets Manager, Azure Key Vault)

Configs never contain a secret, only its name (`password_env: CORE_DB_PASSWORD`, `dsn_env`, `api_key_env`, ...).
Parley looks each name up as an environment variable first, then in the managers listed in
`UT_SECRETS_PROVIDERS` (for example `vault`, or `vault,aws`):

| Manager | Settings |
|---|---|
| HashiCorp Vault (KV v2) | `VAULT_ADDR`, `UT_VAULT_PATH` (default `secret/data/parley`, one entry whose keys are the names); sign-in with `VAULT_TOKEN`, AppRole (`VAULT_ROLE_ID`, `VAULT_SECRET_ID`) or Kubernetes (`VAULT_K8S_ROLE`); optional `VAULT_NAMESPACE`, `VAULT_CACERT` |
| AWS Secrets Manager | `pip install boto3`; `UT_AWS_SECRET_ID` (one secret holding a JSON object of names) and/or `UT_AWS_SECRET_PREFIX` (one secret per name); region and VPC endpoint from the usual AWS settings |
| Azure Key Vault | `pip install azure-identity azure-keyvault-secrets`; `UT_AZURE_KEY_VAULT_URL`; `CORE_DB_PASSWORD` is read as `core-db-password`; managed identity sign-in |

Values are cached for `UT_SECRETS_TTL` seconds (default 300). If a manager can't be reached, the last value is used.
Admin › Settings › Secrets shows where each needed name was found and which integrations use it (never the value).
Platform secrets read at start-up (`UT_DATABASE_URL`, `UT_SECRET_KEY`, `UT_ADMIN_TOKEN`, `UT_OIDC_CLIENT_SECRET`) need a restart after rotation;
connector credentials and `UT_DATA_KEY` are picked up after "Check again" or within the cache time.

**Client certificates (mutual TLS) and private CAs.** Partners and payment hubs that require a client certificate:
add `tls:` to an outbound `http` endpoint, an `http_poll` source or a `lookup_api`. Each value names a secret
holding PEM text, or the path of a mounted file (Kubernetes Secret, Vault agent):

```yaml
outbound:
  type: http
  url: https://payments-hub.example.com/api/pacs008
  tls:
    client_cert_env: HUB_CLIENT_CERT     # certificate (and chain)
    client_key_env: HUB_CLIENT_KEY
    key_password_env: HUB_KEY_PASSWORD   # only if the key is encrypted
    ca_env: HUB_CA                       # the partner's private CA, if its certificate isn't public
```

Certificate checking can't be switched off. A rotated certificate is used once the secret cache refreshes. Test
connection shows whose certificate is used and when it expires (with a warning in the last 30 days). Inbound
client certificates are checked at the bank's ingress or proxy (e.g. nginx `ssl_verify_client`), in front of Parley.

## Evidence pack for auditors and regulators

Admin › Audit › **Evidence pack** builds one ZIP for a period and a set of integrations, prepared for MAS TRM, RBI,
ISO/IEC 27001:2022 or internal audit. It starts with a cover report that lists each control area (change management,
testing, access, segregation of duties, data protection, secrets, audit-trail integrity, operations, lineage), what
the evidence shows and the files that show it, then the exceptions Parley found (for example a running config that
doesn't match a signed specification, or users without 2FA). Masked and protected values stay masked; secrets are
listed by name only. `manifest.json` holds the SHA-256 of every file and a signature; **Check a pack** (or
`POST /api/v1/evidence/verify` with the ZIP as the body) tells you whether anything was changed.

## Continuous compliance

Every night (Quality checks › Compliance; default 02:00 Asia/Singapore, changeable by an administrator) Parley
compares each running integration with the version approved through maker-checker and with its signed-off
specification. The result is **compliant**, **no signed spec**, or **not as approved**: changed after
approval (the differing lines are shown), never approved, unreadable, or approved but not running. Drift goes
to alert rules of kind `compliance` (threshold 2 = only drift found for the first time), into the audit log,
and into the evidence pack. **Run check now** runs it at any time (`POST /api/v1/compliance/run`).

Integrations that were running before they went through maker-checker (for example at go-live) can be adopted
with **Adopt as baseline…**: each becomes a change request that proposes its running configuration, unchanged,
as the approved version, with a reason. A different person approves each one in Approvals.

**Schema drift** (Quality checks › Schema drift) runs with the nightly check: it compares the fields in each
integration's recent messages with the weeks before and reports fields the mapping reads that stopped arriving,
and new fields, with a suggested replacement ("customerName stopped arriving; fullName is new") that **Propose fix**
turns into a change request. A new version of a format in the directory shows what changed and which
integrations it puts at risk (link an integration with `directory: {target: <family>}`).

**One meaning across systems** (Data maintenance › Business glossary). *Definition conflicts* lists every business
term written in more than one way by the integrations' mapping rules: each rule is reduced to what it means in
business terms (the terms or fields it reads, its calculation, lookups, fixed values and defaults), so `{gross} -
{discount}` in one integration and `{amt.gross} - {amt.discount}` in another are the same way, and `{gross} -
{discount} - {tax}` is another. Each way shows the integrations that use it; the one most use is proposed as the
single definition, with the integrations that would have to change and where the term is used. A data owner
(`formats.manage`) agrees a way as the definition or accepts a way as intended with a reason; nothing is changed in
any integration from here (change them through the normal approval, or Change many). *Find an entity* follows one
customer, product or supplier across systems: give an id from any system (or a golden id) and the cross-reference
tables built by record matching (columns `system`, `system_id`, `golden_id`) give its id in every system, also across
tables, with the integrations that connect each system and the recent messages that mention it. Both are also MCP
tools for agents (`definition_conflicts`, `find_entity`). API: `GET /api/v1/definitions/conflicts[/{term}]`,
`POST /api/v1/definitions/conflicts/{term}` `{action: agree|accept|reopen, signature, reason}`, `GET /api/v1/entities?q=`.

**AI agents (MCP):** Parley is an MCP server at `POST /mcp` (Model Context Protocol, streamable HTTP), off by
default (Admin › Settings › AI agents). A person whose role has *Connect AI agents (MCP)* (`agents.use`) creates an
agent token for themselves (user menu › Agent tokens): read only, or read and propose changes, valid for up to 90
days, shown once; for example `claude mcp add --transport http parley https://parley.example.com/mcp --header
"Authorization: Bearer <token>"`. The agent works with that person's permissions, checked again on every call (a
role change, a disabled user or switching agents off takes effect at once), and never more: it never approves,
resends, deletes, manages users or sees protected values in full. Tools: `list_integrations`, `get_integration`,
`get_flow`, `find_messages`, `get_message` (payloads as stored, masked), `message_lineage`, `field_lineage`,
`trace_field`, `where_used`, `glossary`, `failure_clusters`, `what_breaks`, `definition_conflicts`, `find_entity`,
and with a proposing token `run_steps`
and `propose_change` (an ordinary change request with the person as maker, tested on recent messages, approved by
someone else). Every call is in the audit log (`agent.tool_called`, with the token's name). An agent token is not a
browser session and works only at `/mcp`; requests from another web origin are refused.

**Incidents:** every problem Parley finds is an incident with its own number (INC000001) on the **Incidents** screen:
each failed, dead or rejected message (a resend that fails again joins the same incident), schema drift and partner
API changes, a configuration not as approved, a polling source, background job or reconciliation in trouble, and a
missing secret. Each says **where it happened** (a link that opens that screen), **why** and the **likely fix**, and
closes itself when the problem goes away (the message resent and delivered, the job working again). People with
`incidents.manage` assign, add notes, resolve, reopen and change the **category**: **fatal** (a message lost for good
after its retries, a missing secret), **critical** (a target or source not answering, a field the mapping reads
stopped arriving, a high-risk partner API change, a configuration changed outside approval, a failing background
job), **major** (other failed messages, reconciliation differences), **minor** (a new unmapped field, no signed
specification). Parley sets it; a person's choice is kept. **Fix with Envoy** (when Envoy is on): Envoy checks first
(e.g. Test connection) and proposes one action, run with the person's own permissions after they confirm: suggested
spellings saved as fix rules and the message resent, a resend once the target answers, a mapping fix as a change
request, a poller run. Admin › Settings › Incidents: keep incidents in Parley only, or also raise them in **Jira**
(Cloud or Data Center), **ServiceNow** or a signed **webhook**, automatically or by a person; one way (Parley creates
the ticket and adds its updates); credentials by secret name only; no payloads leave Parley, and a failed message's
error goes with its values taken out. Links back: `https://<parley>/#incident/INC000123`. **Microsoft Teams:** rules
post a card in a channel for each **new** incident that matches, by category, kind, integration (`payments-*`) and
partner (the system names on the integrations), whether incidents stay in Parley or are also raised in Jira or
ServiceNow (the card carries the ticket number and links). Each rule names the secret that holds the channel's
Workflows webhook address ("Post to a channel when a webhook request is received"); Test posts a sample card.

**Data in every language (French, Thai, Greek, Arabic, Chinese):**
- **Reading:** the sender's `charset` (e.g. `text/csv; charset=gb18030`) is used when the integration names no
  encoding; `encoding: auto` finds it (byte-order mark, UTF-8, then `encoding_candidates`, then a best guess).
  Every text value is put in one Unicode form, so é typed as one character or two, and Thai ำ written two ways, are
  the same text.
- **Fixed-width files:** lengths count `characters` (default), `bytes` in the file's encoding (Chinese GBK and Big5
  files: two bytes a character) or `display` columns (`length_unit`). Cutting (`max:35`, `max:35:bytes:gbk`) never
  parts a letter from its Thai or Arabic marks.
- **Numbers and dates:** `number`, `number:comma`, `digits`, `int`, `float` and calculations read Arabic-Indic, Thai
  and full-width digits and the Arabic and French separators (١٬٢٥٠٫٥٠, 1 234,56). Dates read month names in all
  five languages (`%B`, `%b`), Thai Buddhist years (`%BY`: 25/12/2569 = 2026-12-25) and write month names with
  `@fr`, `@el`, `@th`, `@ar`, `@zh`.
- **Restricted character sets:** SWIFT MT output is checked against the SWIFT X set; other targets can name one with
  `target.options.charset` (`swift_x`, `swift_z`, `cbpr`, `edifact_unoa`, `edifact_unob`, `edifact_unoc`, `latin1`,
  `ascii`, `custom` with `charset_allowed`, `none`). A value outside the set stops the message (stage `charset`)
  with a suggested Latin spelling (Greek ELOT 743, Chinese pinyin, Thai RTGS, Arabic names, accents dropped).
  **Fix characters…** on the message saves each confirmed spelling as a **fix rule** for the integration or all
  integrations (encrypted, audited); next time it is applied and recorded on the message. Operations › Fix rules
  lists, changes, switches off or deletes them.
- **Matching:** record matching, fuzzy duplicates and fuzzy lookups compare every script (Greek accents and case,
  Arabic letter forms and vowel marks, Traditional = Simplified Chinese, Thai and Chinese letter by letter,
  honorifics and company words in five languages); `across_scripts` on a match field (any script on the screen) and
  `duplicates.fuzzy_across_scripts` also match the Latin spelling (张伟 = Zhang Wei).
- **Mapping suggestions** understand field names in the five languages (客户名称, ชื่อลูกค้า, اسم_العميل, Όνομα_πελάτη,
  NomClient = customer name).
- **Documents:** generated PDFs embed the open-licence Noto fonts for every script, Arabic shaped and right to left;
  Word exports mark Arabic right to left. **OCR** reads scanned documents with `ocr_language: [fr]`, `th`, `el`,
  `ar`, `zh-Hans`, `zh-Hant` (packs in the image; a missing pack is named with its package).
- **Screens** in English, French, Thai, Greek, Arabic (right to left) and Chinese, Simplified and Traditional: each
  person chooses under their name › Language. Data, payloads and generated documents keep their own language.
  Translations are drafts until reviewed by native speakers; the long help paragraphs are still in English.

**Git integration:** off by default (Admin › Settings › Git integration). Integrations are kept in the bank's own
repository on GitHub (github.com or Enterprise Server), GitLab (gitlab.com or self-managed), Azure DevOps (Services or
Server), Bitbucket Cloud or Bitbucket Data Center, one `integrations/<id>.yaml` per integration, partner template and
router, and every change is a pull request:
- An edit in Parley (the editor, Change many…, a drift fix, an agent's proposal…) opens a pull request on a branch
  `parley/change-<n>`; it can't be approved in Parley while the pull request is open. If Git can't be reached, the
  change isn't kept, so nothing waits that Git doesn't know about.
- A pull request made in Git becomes a Parley change for each integration file it changes (the author is the
  maker), validated, impact-analysed and tested on recent messages like any other. New commits replace it; closing
  the pull request withdraws it.
- Parley posts the result on the pull request as a comment and a status check (`parley/checks`). Invalid files, a
  second change to an integration that already waits (rebase it after the first one), failed tests and breaking
  differences fail the check; with branch protection requiring it, the pull request can't be merged.
- When the pull request is merged, the approving reviewers are matched to Parley users **by e-mail address** (the
  address on the Git account must be visible to the token, and the same as in Parley): the first active user who
  may approve integrations and isn't the maker approves the change, recorded with the pull request and the merge
  commit. Otherwise (no match, a failed check, a test still running) the change waits for a Parley checker in
  Approvals, and Parley says so on the pull request. Bitbucket Cloud never shows e-mail addresses, so there a Parley
  checker always approves.
- **Export to repository…** opens one pull request with what runs: integrations, reference tables (rows as CSV and
  key), the bank's format-directory entries, the latest signed specification of each integration and the glossary,
  plus a README; files only in the repository are left alone. Parley reads integrations from Git; the other files
  are changed in Parley and written by the export. **Sync status** compares each integration with the branch (in
  step, differs, not in the repository); an integration shows the commit and pull request its running version
  came from.
- The provider calls `POST /api/v1/git/webhook` for pull-request events, signed with the webhook secret (GitHub and
  Bitbucket: HMAC-SHA256; GitLab: the secret token; Azure DevOps: basic authentication with the secret as password);
  unsigned calls are refused. **Check again** on a pull request reads it again if a call was missed. The access
  token (read and write the repository and its pull requests) and the webhook secret are kept by name only.

**Run steps** (integration › Flow › Run steps…) runs the integration's steps on one message, a stored one (its id)
or a pasted sample, and delivers nothing: each step shows done, failed (with the error), skipped or not run, with the
input read, the check results, the output with each field's value, the routes that would be taken and what would be
sent where. Stop after any step, start at the mapping (skipping the input checks) or at the output checks (paste an
output), and optionally use the configuration as edited in the Configuration tab before saving it. Nothing is stored,
routed, queued or merged; live lookups are called (they only read); masked and protected values are shown masked
(`POST /api/v1/integrations/{id}/run-steps`).

**Change many** (Integrations ▾ › Change many integrations…) makes one change in every integration that has it: rename a field
(`customer.name` → `customer.fullName`, also `customer.name.first`, never `customer.names`), replace text such as a
base URL, or rename a secret. The preview shows each integration's changed lines, how many places and the risk; the
change is proposed as one change request per integration, linked as a change set, each tested on its recent messages,
and a second person approves (or rejects) the whole set at once from Approvals, with the same checks as a single
approval (not by the maker, the regression gate, a signed spec where required). Comments and layout of each
configuration are kept, and the id line is never changed (`/api/v1/change-sets`).

**Reconciliation** (Operations › Reconciliation) compares two systems' records on demand or on a schedule. Each side
is a read-only database query, an API (JSON, page by page), Parley's own messages of an integration (what it
received or delivered in the last N days) or a file uploaded for the run. Records are matched by key and compared
field by field (`compare: number | date | text`, `tolerance`, `ignore_case`); a run lists the records only in one
system and the ones that differ. Who wins a differing field is set per field: `left`, `right`, `newest` (by each
side's `updated` field), `ask` (a person decides on the screen) or `report`. Fixes go out as normal messages: the
winning record, as read in the run, through the integration that updates the other system (`resync: {to_right,
to_left, auto}`), after you confirm (or right after each run with `auto: true`). Records kept with a run are
encrypted with the data key, and protected fields are shown masked. Alert rules of kind `reconciliation` are told
when a run finds differences. To check a migration (item 34), compare an extract of the old system with what
Parley delivered to the new one.

**Two-way sync without echoes:** on the integration that carries B's changes back to A, `echo_of: {integration:
a-to-b, key: customer.id, fields: [customer.name, customer.email], within_minutes: 60}`. A record from B that is
exactly what `a-to-b` delivered within the window is Parley's own change coming back: it is kept with status `echo`
and not sent to A again; a real change made in B goes through.

**Partner API definitions:** an integration that calls or polls an API can name the partner's OpenAPI (2.0 or 3.x,
JSON or YAML) or WSDL: `api_definition: {url: https://…/openapi.json, operation: "POST /orders", secret: NAME}`. Every
night and on demand (Quality checks › Schema drift › Partner API definitions › Check now) Parley fetches it and compares it,
field by field, with the version the integration was built on (the first one read, or the one accepted last): a field
removed, now mandatory, shorter, another type, codes no longer allowed, or the operation gone. Each change opens a
finding before any message fails, marked high risk when it hits what Parley sends or a field the mapping uses. A removed
field with a look-alike added one gets a suggested replacement; **Propose fix** makes the change request and runs the
regression test on recent messages. **Accept new definition** (with a reason) makes the latest one the baseline once
the integration is adapted. Without internet access, leave out `url` and upload the file instead. Parley never follows
a `$ref` outside the file.

**Timings** (integration page) shows where each integration's time goes, stage by stage (mapping, live lookups,
partner response, retries…), per day, and what changed against the period before.

**Business glossary** (Data maintenance) gives fields a business term ("Customer legal name" for Dbtr.Nm,
CustomerName, ClientName), shown in specifications, field lineage and where-used. Import and export as CSV.

**Test data** (Format directory) generates valid messages and invalid ones that each break one rule, from a
directory entry or an XSD / JSON Schema, downloads them as a ZIP, or tries them on an integration without storing
or sending anything.

**Health report** (Data maintenance › Quality checks) is a housekeeping list across all integrations: no traffic, idle connectors, unused
reference tables, old format versions, near-duplicate mappings and configurations without a signed spec, each
with what to do. It is sent on the 1st of each month to alert rules of kind `health_report`.

**Why messages are failing** (dashboard) groups failed messages by cause, such as "Codes that st-branches doesn't
have yet: 999, 777" or "the target is down (503)", with a suggested fix and actions (open the messages, resend a
group that failed at delivery). Envoy answers "why are messages failing?" from the same groups.

A failed message shows **Where it stopped**: each stage done, failed or not reached, and for a mapping failure
the field, how its value was built step by step, and the error.

## Operations and validation

**Monitoring (Prometheus, logs, traces).** All optional; nothing leaves your network unless you point it somewhere.
- `UT_METRICS=on` serves `/metrics` for Prometheus (off by default: the labels name your integrations). Set
  `UT_METRICS_TOKEN` and Prometheus must send it as a bearer token. Counters and histograms are added up across the
  web processes of each instance:
  - `parley_messages_total{integration,outcome}`, `parley_message_seconds{integration}` and
    `parley_stage_seconds{stage}` (validation, mapping, delivery, retry_wait...)
  - `parley_http_requests_total{method,route,status}` and `parley_http_request_seconds{route}` (route templates, never ids)
  - figures from the database: `parley_messages_open{status}` (failed, retry_scheduled, dead, awaiting_review),
    `parley_repairs_pending`, `parley_jobs_lease_held` (alert when 0), `parley_job_last_success_timestamp_seconds{job}`,
    `parley_job_failures{job}`, `parley_database_up`
- `UT_LOG_FORMAT=json`: one JSON object per line with time, level, logger, message, and the message id,
  integration and trace id when there is one, for Splunk, Elastic or Loki.
- `OTEL_EXPORTER_OTLP_ENDPOINT` (e.g. your OpenTelemetry collector) switches tracing on: a span per message with
  child spans for transform and delivery. A caller's W3C `traceparent` header is continued, and passed on to the
  target, so one trace follows a payment from the sending system through Parley to the receiving one.

**Operations console.** The **Dashboard** tab shows volume, success rate, failures, retries,
dead letters and response times per integration and per partner. Three charts show passed vs failed,
why messages failed (input schema, business rules, mapping, delivery...) and messages per
integration; click any slice to open those messages. A **calendar** shows every day of the month with
its passed / failed counts in your own time zone; click a day to list all of its transactions
(50 per page) with their status. Next to the calendar, **Pending work** lists what needs *your* action (changes and
format changes to approve, specs to sign off or finish, message repairs, dead letters to retry, live
integrations without a signed spec) and what you are waiting on others for (your submissions,
users still on a temporary password or without 2FA). Each line opens the item. In **Messages** you can select
failed messages and resend them in bulk (original payloads). Give an integration a retry policy
and failed deliveries are retried automatically with back-off, then moved to the dead-letter
queue, where an operator can **Retry delivery now**. **Replays** (Data maintenance › Replays) send a system's stored messages from a
date range again, as it sent them, through the integrations you choose: when a system is replaced (A sent to B,
B becomes C) or a new one joins (D). Pick the source system (or the integrations its messages came in through),
the dates and one or more target integrations; **Check first** maps every message without sending anything and
groups the failures by cause; **Start replay…** asks you to confirm, then runs in the background batch by batch
(messages per batch, optional limit per second), oldest first, with pause, resume and cancel, carrying on where it
stopped after a restart. Each replayed message is an ordinary message of the target (channel `replay`, linked to
its original); a message already replayed to a target isn't sent there again, so a later replay to C and D only
fills in D. Messages whose input was removed by retention (or was too large to keep) are counted and skipped. **Alerts** (Admin › Settings) notify by e-mail
(your SMTP relay: `UT_SMTP_HOST`, `UT_SMTP_PORT`, `UT_SMTP_USER`, `UT_SMTP_PASSWORD`, `UT_SMTP_FROM`)
or by webhook to Microsoft Teams, Slack or any internal endpoint.

```yaml
retry: {max_attempts: 5, backoff_seconds: 60, max_backoff_seconds: 3600}
```

**Validation and safety.** Open an integration and choose **Validation** to set it up without
editing YAML. It writes these blocks into the config, which then goes through approval:

```yaml
validation:
  mode: reject            # or warn: accept, but record a warning in the timeline
  input_schema:  {type: json_schema, name: payment.json, content: "..."}   # or type: xsd
  output_schema: {type: xsd, name: pain.001.xsd, content: "..."}
  rules:
    - {field: "batch.payments[*].amount", check: positive}
    - {field: "batch.payments[*].currency", check: in, value: [SGD, INR, USD]}
    - {field: "Document.CstmrCdtTrfInitn.PmtInf.DbtrAcct.Id.IBAN", check: iban, on: output}
duplicates:
  fields: [batch.id]      # same batch id within the window = duplicate
  window_minutes: 1440
  action: reject          # HTTP 409; or warn
```

Checks: `required`, `positive`, `min`, `max`, `numeric`, `in`, `not_in`, `regex`, `max_length`,
`min_length`, `iso_currency`, `iban`, `bic`, `ifsc`, `date` (optional format such as `%d/%m/%Y`).
Schemas are kept inside the config, so the approved config fingerprint and the signed
specification cover them. Nothing is downloaded: XSD imports are not fetched over the network and
JSON Schema follows only local references. The specification lists every check in plain words.

## Format directory (customer-owned, offline)

Parley ships an **empty** format directory. Your organisation adds the format definitions it
holds licences or memberships for (ISO 20022 / CBPR+ usage guidelines, MEPS+, NEFT/RTGS, partner
formats, EDI, HL7...). Parley never bundles, downloads or updates standards content, and nothing
in this feature connects to the internet, so it works in air-gapped installs.

- **Add a format**: upload an XSD, a JSON Schema, a spreadsheet in Parley's template
  (`Path, Type, Mandatory, Multiplicity, Max length, Codes, Pattern, Description`; ISO-style type
  names such as `Max35Text` are understood) or a sample message. Each addition, edit of details,
  retirement or restore needs a second person's approval (`formats.manage` proposes,
  `formats.approve` approves; analysts and approvers have these by default).
- **Versions**: upload a new version label for the same standard and message type; older versions
  stay available. Retired versions can be restored.
- **Compare**: upload your own format (sample, XSD/JSON Schema, template, or a mapping sheet with
  Source/Target columns) and pick a directory format. The gap report shows matched fields with the
  reason, mandatory fields with no source, your fields with no place, and type, length, code-list
  and pattern conflicts, with suggested fixes (for example upper-casing a currency). Download it
  as PDF or Word.
- **One click to an integration**: create a draft integration from the proposed mapping (sent for
  approval, with the directory XSD/JSON Schema attached as output validation) and a specification
  that includes the gap analysis and the open points, ready for sign-off.
- **Export / import** the directory between your own environments (test → production). Imports
  are checked for tampering and arrive as pending additions that need approval again.
- `samples/formats/` holds a few small **fictional** formats for training (also downloadable from
  the directory screen).

## Accelerators

**New integration… → From an accelerator** starts from a ready-made mapping written by the Parley team
(`accelerators/`): bulk payment JSON or CSV → pain.001, pain.002 → JSON status, camt.053 → JSON
ledger, MT103 → pacs.008, pacs.008 → MT103 and MT940 → camt.053. Each one has a fictional sample and
pre-written specification text. Before use, check it against the definition **your organisation**
uploaded to the format directory. Parley lists every field path your definition doesn't have and
every mandatory field the accelerator doesn't produce. It also validates the sample output against
your XSD, using your namespace. The draft integration (sent for approval) keeps your schema as
output validation, and its specification includes the check results.

SWIFT MT text is read and written as generic tag:value syntax (`txt` with `options: {mode: swift_mt}`).
Parley holds no SWIFT standards content. New mapping features that help with these flows:

- `prepare:` (a transform run before `lookup`)
- `from: [a, {from: b, transform: x}, {value: "/"}]` with `join:`, to build one value from several fields
- the transforms `slice:`, `line:`, `lines:`, `regex:`, `strip:`, `max:`, `suffix:`, `decimal_comma`,
  `comma_decimal` and `now`

A transform that finds nothing (for example, a regex with no match) leaves the field out.

## Test automation and use-case library

[`test-automation/`](test-automation/README.md) is the test-automation project: 132 business use cases
across retail, banking, healthcare, logistics, manufacturing, government, SaaS and AI, each with
fictional sample data and, where Parley runs it today, an importable integration config and the exact
expected output, plus the framework that runs them. The engine suite runs with `pytest`; the client
report comes from `python test-automation/run.py report` (`test-automation/reports/`).

**Format catalogue:** `test-automation/formats/` has one folder per file format Parley reads or writes
(JSON, XML, CSV, YAML, Excel, fixed width, key=value, SWIFT MT, X12, EDIFACT, TRADACOMS, HL7 v2,
COBOL/EBCDIC, PDF), each with runnable worked examples. `python test-automation/run.py formats report` writes
the client document `test-automation/reports/client/Parley format catalogue.pdf` (and Word).
Coverage: [test-automation/reports/COVERAGE.md](test-automation/reports/COVERAGE.md).

## Licence

Parley runs only with a valid licence file from Parley: it does not start without one, and it stops receiving and
sending messages when the licence ends, until a renewal is uploaded in **Admin › Licence**. The licence is checked
on your server, offline. Put the file at `/etc/parley/parley-licence.json` (or set `UT_LICENCE_FILE`, or
`UT_LICENCE` with the text itself, also from your secrets manager). Admin › Licence shows the edition, the dates,
the servers running Parley now and the reason any other licence file isn't used; warnings start 30 days before the
end. Running from this repository uses the development licence in `licence/` (not valid where
`PARLEY_ENV=production`). Owner's guide: `docs/LICENSING.md`. The software itself is proprietary: see `LICENSE`.

## Quick start (local)

```bash
pip install -r requirements-dev.txt
export CHANNEL_JWT_SECRET=a-very-long-test-secret-for-hs256-signing STATEMENT_API_KEY=stmt-key
export UT_INITIAL_ADMIN_PASSWORD='Admin#2026'
uvicorn app.main:app --reload
# open http://localhost:8000 and sign in as admin / Admin#2026
```

Send a message:

```bash
TOKEN=$(python -c "import jwt,time;print(jwt.encode({'exp':int(time.time())+600,'aud':'universal-transformer','scope':'payments.write'},'a-very-long-test-secret-for-hs256-signing'))")
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/ingest/payment-initiation \
  -d '{"batch":{"id":"B-1","debtor":{"name":"Demo Trading","account":"100200300","bic":"demobank"},
       "payments":[{"reference":"E2E-1","amount":1250.5,"currency":"sgd","purpose":"supplier",
                    "creditor":{"name":"Lim Supplies","account":"900800700"}}]}}'
```

The response is ISO 20022-style pain.001 XML, and the message appears in the UI.

Run tests: `pytest -q`

## Versions and release notes

The version and what changed in each version are kept in `app/release_notes.yaml` and shown in
**Admin › About** (everyone signed in can open it), with the build (commit), database and Python version.
To release: add a new entry at the top of `releases` (version, date, name, summary, sections with items) and
set `current` to it. The API (`GET /api/v1/about`) and the OpenAPI document report the same version. The build
commit comes from `PARLEY_COMMIT`, `RENDER_GIT_COMMIT` (set by Render) or the local git checkout; set
`PARLEY_ENV` (e.g. `UAT`, `Production`) to show the environment's name.

## Production (Docker)

```bash
cp .env.example .env   # set UT_INITIAL_ADMIN_PASSWORD and the secrets
docker compose -f deployment/docker/docker-compose.dev.yml up --build
```

This starts the API and UI on :8000, MQ workers (2 replicas), PostgreSQL, Kafka and RabbitMQ.
The image is built from `deployment/docker/Dockerfile`.

**Installing at a customer** (Kubernetes, plain servers, Docker Compose, air-gapped): everything is in
[`deployment/`](deployment/README.md).

**Database:** PostgreSQL 13+, Oracle 19c+ or Microsoft SQL Server 2019+ (also Azure SQL). Parley upgrades its database at start-up
(`UT_DB_AUTO_UPGRADE=on`, the default). Set it to `off` to run upgrades as a separate step
(`python -m app.dbmigrate upgrade`), or have the DBA run the generated SQL in `deployment/database/sql/`.
`python -m app.dbmigrate status` shows the database's version. See
[`deployment/database/README.md`](deployment/database/README.md).

**Several instances:** approved configurations and their XSLT files are kept in the database
(`UT_CONFIG_STORE=database`, the default). Each instance keeps a private copy and picks up changes made on another
instance within `UT_CONFIG_REFRESH_SECONDS` (default 2), so no shared folder is needed. The `integrations/` folder
is a seed: files the database has never had are imported at start. Developers who prefer editing YAML on disk can
set `UT_CONFIG_STORE=files`. XSLT files are managed in `/api/v1/config-store/side-files` (administrators).
Background jobs (retention, retries, alerts, SLA checks, pollers, the nightly checks) run in one process across
all instances: the processes elect one through a lease in the database, and another takes over within
`UT_JOBS_LEASE_SECONDS` (default 30) if it stops. `GET /api/v1/jobs` shows which process runs them and when each
job last ran.

**Absorbing peaks (message queue).** Busy integrations can answer the caller at once and process from a queue:

```yaml
queue:
  enabled: true        # the caller gets 202 {message_id, status: queued}; off by default (caller waits for the reply)
  priority: 1          # 1 first (payments) ... 9 last (reports)
  rate_per_second: 20  # at most this many a second to this integration's target, across all instances
  order_by: account.id # messages with the same value are processed in the order they were accepted
  max_depth: 50000     # waiting messages for this integration before new ones get 429
```

Every instance's workers (`UT_QUEUE_WORKERS`, default 4 per web process) process the queue; above
`UT_QUEUE_MAX_DEPTH` (100,000) waiting messages new ones are refused with 429 and `Retry-After`. Queued payloads
are encrypted and deleted once processed; the message, with its id, shows as `queued` until then. If an instance
stops, its messages are taken over after `UT_QUEUE_LEASE_SECONDS` (300). Delivery is at-least-once: targets can
spot a repeat by `X-Correlation-Id`. `GET /api/v1/queue` shows what waits per integration and for how long.

**Very large files.** For files of several GB (statements, settlement and inventory files), switch on `large_file`.
The file is read record by record in chunks, so memory stays flat whatever its size. After each chunk a checkpoint
is saved: a file that stops (an instance restarts, storage fills, the target is down) carries on from its last
good chunk. Every value below is the default; change any of them per integration, through approval like any other
change. The settings in force when a file arrives are kept with it, so a change applies to the next file.

```yaml
large_file:
  enabled: false                 # off by default
  chunk_records: 10000           # records per chunk (one checkpoint per chunk)
  on_bad_record: skip_and_report # or reject_file: one bad record stops the whole file
  max_bad_percent: 0.1           # stop if more than 0.1% of records are bad (checked after 10,000 records)
  max_bad_records: null          # and/or stop above this number of bad records (null: no limit)
  max_record_bytes: 1048576      # a longer record (1 MB) is a bad record, e.g. a missing line break
  deliver: when_complete         # or as_processed: deliver chunk by chunk (API targets)
  duplicate_files: refuse        # same content (SHA-256) as an earlier file: refuse, flag or allow
  delivery_retries: 5            # per chunk, with back-off; then the file pauses and can be resumed
  control_totals: []             # e.g. [{name: amount, input: "rows[*].amount", output: "rows[*].amount_sgd"}]
  record_element: null           # XML sources: the repeating element, e.g. Ntry
  output_record_element: null    # XML targets: the repeating element in the output
  json_output: lines             # JSON targets: JSON lines, or document (one document, records under json_items)
  json_items: rows
  done_marker: null              # folder / SFTP: only pick up a file once <file><done_marker> exists, e.g. ".done"
  require_checksum: false        # folder / SFTP: only pick up a file that has <file>.sha256 (always checked if present)
  keep_days: 7                   # how long the output and the error report are kept
```

Files arrive from a folder or SFTP (picked up only once their size has stopped changing) or by
`POST /api/v1/large-files/upload/{integration_id}` (streamed, with an optional `X-Content-SHA256` header). Formats
read in chunks: CSV and text, JSON lines, XML with a repeating element, fixed-width (COBOL). What happens when
things go wrong:

- **Bad records** are set aside in an error report (line, stage, reason; never the record's content) and the rest
  carry on, up to the limits above. A wrong mapping fails the file at once rather than marking every record bad.
- **Counts and control totals** are reconciled before anything is delivered: records in = accepted + bad, and each
  control total in = out. A difference stops delivery.
- **Delivery to a folder or SFTP** is written as a hidden `.part` file and renamed when complete, so the receiver
  never sees half a file. API targets receive chunk by chunk with `X-Correlation-Id: {file id}-{chunk}-{part}`;
  if the target stops part way, the file shows `partly delivered` and **Resume** carries on from the first chunk
  not delivered.
- **Storage almost full** pauses the file and tries again; **an instance that stops** has its file taken over by
  another after `UT_LARGE_FILE_LEASE_SECONDS`.

The file, chunk outputs and error report are kept encrypted (AES-GCM with the field-protection data key, `UT_DATA_KEY`) on a
shared disk or in S3-compatible storage (`UT_LARGE_FILE_STORE`); only references are in the database.
Operations › Large files shows progress, time left, counts, control totals, the latest chunks and the settings used, with
Resume, Cancel, the error report and the output download. `GET /api/v1/large-files/defaults` lists the defaults
and server settings.

Measured on this project's 2-core build machine (not a benchmark), CSV payments with five mapped fields and a
control total, one worker: 50 MB (751,367 records) in 25 s with peak memory of 124 MB; 1 GB (15,027,340 records) in
8.5 minutes (about 30,000 records a second) with peak memory of 127 MB. Memory does not grow with the file.

## Example integrations (`integrations/`)

The samples use banking flows. Nothing in the engine is banking-specific: a
retail order, an insurance claim or an HL7 lab result is just another config file.

| File | Flow | Auth / transport |
|---|---|---|
| `payment-initiation.yaml` | JSON bulk payment → ISO 20022 pain.001 XML; pacs.002 status XML → JSON | JWT with scope inbound, OAuth2 outbound (commented) |
| `statement-xslt.yaml` | camt.053 statement XML → ledger XML via XSLT | API key |
| `kyc-customers-csv.yaml` | Onboarding CSV → KYC JSON with tag renames and drops | none (local testing only) |
| `card-settlement-flatfile.yaml` | Fixed-width card settlement file → JSON events | RabbitMQ in → Kafka out (disabled by default) |

## Mapping cheat sheet

```yaml
mapping:
  mode: explicit                       # or passthrough (copy everything, then rename/drop)
  fields:
    - {from: batch.id, to: Document.GrpHdr.MsgId, required: true}
    - {from: "batch.payments[*].amount", to: "Document.PmtInf.CdtTrfTxInf[*].Amt.InstdAmt.#text", transform: "fixed:2"}
    - {from: "batch.payments[*].currency", to: "Document.PmtInf.CdtTrfTxInf[*].Amt.InstdAmt.@Ccy", transform: upper}
    - {from: "batch.payments[*].purpose", to: "Document.PmtInf.CdtTrfTxInf[*].Purp.Cd", lookup: {salary: SALA, "*": OTHR}}
    - {to: Document.PmtInf.PmtMtd, value: TRF}        # constant
    - {from: order.country, to: Country, lookup_table: {table: countries, column: name, on_missing: reject}}
    - {to: "lines[*].total", calc: "round({items[*].qty} * {items[*].price}, 2)"}
    - {to: total, calc: "sum({items[*].amount})"}
    - {to: priceMyr, calc: "round({price} * ref_at('fx-rates', 'rate', {validFrom}, 'SGD', 'MYR'), 2)"}
  rename: {Ustrd: Unstructured}        # rename any tag/key, anywhere
  drop: [internalNotes]
```

**Calculations (`calc:`)** use exact decimal arithmetic (0.1 + 0.2 = 0.3). Write fields as `{path}`.
A field that repeats more deeply than the target becomes a list for `sum`, `count`, `avg`, `min`, `max`,
`sum_if` and `count_if`. Rounding: `round` (half-up), `round_even`, `round_to(x, 0.05)` (cash rounding),
`ceil`, `floor`. Also available: `coalesce`, `num`, `text`, `a if condition else b`, `x in ('A', 'B')`,
`hours_between(start, end)` and `days_between(start, end)` for ISO dates and date-times (a time without an offset
is UTC). In paths, `[-1]` reads the last item (e.g. `{events[-1].time}`).
Nothing else can run: there is no access to Python. A missing field leaves the target out (or uses `default:`).
A mapping rule may only use the keys Parley knows (`to`, `from`, `value`, `calc`, `default`, `join`, `required`,
`prepare`, `transform`, `lookup`, `lookup_table`, `lookup_api`, `lookup_db`, `note`, `description`): anything
else, such as a misspelt `tranform:`, is refused when a change is proposed instead of being ignored (a configuration
already running with one keeps running; the next change must correct it).

**Reference tables** hold FX rates, tax rates, code maps (ICD-9 → ICD-10), barcodes, tariffs and similar.
Upload a CSV or Excel file under **Reference tables**; a second person approves it, and every mapping uses
the new version at once (older versions stay for audit). A table with a `valid_from` column (and optionally
`valid_to`) returns the row valid on the day: `ref_at(table, column, date, key…)` for a given date, `ref(...)`
for today. `lookup_table:` decides what happens when a key isn't there: `reject` (the message fails and can
be repaired), `default`, `keep` or `skip`. Small tables can also be written inline in the integration
(`reference_tables: {name: {rows: [...]}}`), or kept as `reference/<name>.csv` next to the integrations.
Parley ships no reference content: rates and codes are yours.

**Live lookups** ask an API or a database during the transformation, for values that change too often for a
reference table (a customer's risk rating, today's limit, the branch of an account):

```yaml
- from: customer.id
  to: Customer.RiskRating
  lookup_api: {url: "https://kyc.bank.local/customers/{value}/risk", token_env: KYC_TOKEN,
               result: risk.rating, timeout: 5, cache_seconds: 300, on_missing: default, default: UNKNOWN}
- from: payment.account
  to: Payment.BranchBic
  prepare: "slice:0:3"
  lookup_db: {dsn_env: CORE_DB_URL, query: "SELECT bic FROM branches WHERE prefix = :key", on_missing: skip}
```

`{value}` is URL-encoded; `url_env` takes the address from a secret. `lookup_db` runs one read-only SELECT and
uses the first column of the first row. Answers are cached (`cache_seconds`, default 300). `on_missing` (404,
no row, result not in the reply) and `on_error` (timeout, refused, 5xx) take `reject`, `default`, `keep` or
`skip`, as for reference tables. Every lookup appears in the message timeline as an **enriched** line
("database CORE_DB_URL: 3 calls, 1 from cache, 1 missing, 12 ms") and, value by value, in the message lineage.

**Test connection** (integration › Test connection, `POST /api/v1/integrations/{id}/test-connection`) checks
each connector and live lookup without sending or reading anything: secrets found, address answers, database
connects and the table exists, folder readable or writable, SFTP server key matches and sign-in works, IMAP
sign-in, Kafka topic and RabbitMQ queue exist.

**SFTP:** the server's identity must be pinned with `host_key`; a server with another key is refused (no "trust on
first use"). Files are picked up once older than `min_age_seconds` (hidden and `.sha256` files are skipped) and
moved to `processed/` (or `failed/`); uploads are written as a hidden `.part` file and renamed when complete,
never overwrite a file, and can come with a `<name>.sha256` file. Files over `UT_SFTP_MAX_BYTES` (default 200 MB)
are not picked up as a single message; switch on `large_file` for those (see Very large files).

**Connectors (inbound and outbound):**

| Type | In | Out | Main settings |
|---|---|---|---|
| `http` | ✓ (ingest API) | ✓ | `url`, `auth` (API key, basic, bearer, JWT, OAuth2) |
| `kafka`, `rabbitmq` | ✓ (worker) | ✓ | topic / queue |
| `database` | ✓ polled | ✓ | `dsn_env` (env var with the SQLAlchemy URL), `query` + `watermark` + `after_success`; `table`, `mode: insert/upsert`, `key`, `rows_path` |
| `folder` | ✓ polled | ✓ | `path` (under `UT_FILE_ROOTS`), `pattern`, `archive`; `filename: "{timestamp}-{correlation_id}.{ext}"` |
| `sftp` | ✓ polled | ✓ | `sftp_host`, `host_key` (the server's key or SHA256 fingerprint, required), `username_env` + `private_key_env` (or `password_env`), `path`, `pattern`, `archive`; out: `filename`, `checksum_file` |
| `email` | ✓ polled | | `imap_host`, `username_env`, `password_env`, `allowed_senders` (required), `attachment_pattern` |
| `http_poll` | ✓ polled | | `url`, `items`, `next` (e.g. `@odata.nextLink`), `since_param` |

Polling sources run inside the API process every `every_seconds` (one instance at a time, by lease);
`GET /api/v1/pollers` shows where each one has got to and `POST /api/v1/pollers/{id}/run` runs it now.
Or at set times instead: `schedule: {at: ["18:00"], days: [mon, tue, wed, thu, fri], timezone: Asia/Singapore,
catch_up_minutes: 120}` on the inbound runs once per time (days default to every day). A time missed because no
Parley instance was running is made up when one is back, up to `catch_up_minutes` late; later than that it is
recorded as missed (shown in `/api/v1/pollers` with the next run) and the next time runs as usual. Run now always
works. Large files from a folder or SFTP are looked at twice in a scheduled run, 15 seconds apart, to see the size
has stopped changing.
Secrets are never written in configs: they come from the environment variables the config names.

**Record matching:** the **Matching** screen compares two lists (CSV, Excel, JSON) field by field
(text similarity that tolerates typos, word order, accents and company suffixes; or exact, e-mail, phone,
date), matches pairs above the automatic score, queues the uncertain ones for review, exports golden
records (survivorship per column: left, right, longest, newest:<date column>) and proposes a
cross-reference reference table (`system, system_id → golden_id`). In mappings,
`fuzzy_ref(table, column, match_column, value, min_score)` finds the most similar row (e.g. a master
patient index). `duplicates: {fuzzy: [customer.name, customer.address], fuzzy_threshold: 92}` catches
near-duplicate messages.

**Filtering:** `mapping.filter: [{items: customers, keep_if: "{optInMarketing} == 'Y'"}]` keeps only the
items where the condition holds (nested lists too: `orders[*].lines`).

**Routing and one-to-many:** an integration with `routing:` hands each message (or each item, with
`split: orders[*]`) to other integrations: `routes: [{to: shop-a, when: "{orders[0].channel} == 'a'"}, {to: wms}]`,
`mode: all | first`, `on_no_route: reject | ignore`. Routed messages are linked to the original, keep its
correlation id, and are delivered, retried and repaired on their own.

**Undo when a later step fails (compensation):** when one message is routed to several systems and one of them
refuses it for good, the systems already updated can be undone:

```yaml
compensate: {integration: erp-order-cancel}     # on the ERP integration; when: route_failed (default) or manual
```

When another route of the same message gives up (failed, or dead after its retries), each delivered route with
`compensate:` sends its delivered output through the named integration, e.g. a cancellation, as a new message
linked to the one it undoes, with that integration's own mapping, approval, delivery, retries and repair. Each
message is undone at most once. With `when: manual` only an operator does it: message › **Undo…**, or
`POST /api/v1/messages/{id}/compensate` with a reason (audited).

**Flow view:** integration › **Flow** draws how a message goes through an integration, from its running
configuration: where it comes from, the queue, the steps it waits for, document review, input checks, mapping,
output checks, merging, routing (each route with its condition), delivery and the reply expected, with the
integrations before and after it one click away. Each message shows the same steps with what happened at each:
done, failed, waiting (with what for), skipped or not reached. `GET /api/v1/integrations/{id}/flow`; `flow_steps`
on `GET /api/v1/messages/{id}`.

**Steps in dependency order:** a message can wait until the records it refers to have been delivered by another
integration, e.g. contacts wait for their accounts and deals for both:

```yaml
depends_on:                          # on the contacts integration
  - integration: crm-accounts        # the step that goes first
    key: "contacts[*].account_id"    # what this message refers to
    matches: "accounts[*].id"        # the same value in that step's messages
    within_minutes: 1440             # default
    on_timeout: fail                 # or release (process anyway)
```

If any referenced record hasn't been delivered yet, the message waits (status `waiting`, its payload encrypted with
the data key; the caller gets 202 with what it waits for) and its timeline names the missing keys and any failed
message that blocks it (repairing or resending that one releases it). A background job, run once across instances,
releases waiting messages in arrival order as soon as nothing is missing, so a chain runs step by step. At the
deadline the message fails at stage `dependency` with the missing keys (a resend waits again), or with
`on_timeout: release` is processed anyway. A message that refers to nothing goes straight through.
`GET /api/v1/flows/waiting` lists what waits. Not with `large_file`, and not towards an integration that merges
its messages or reads very large files.

**Waiting for a reply:** an integration whose messages are answered later on another integration (a pain.001
answered by a pain.002, an order by its confirmation) says what the reply will quote; the receiving integration
says where to find it:

```yaml
expect_reply: {key: Document.CstmrCdtTrfInitn.GrpHdr.MsgId, within_minutes: 1440}   # on the sending integration

reply_for:                                       # on the integration that receives the replies
  integration: pay-out
  key: Document.CstmrPmtStsRpt.OrgnlGrpInfAndSts.OrgnlMsgId
  status: Document.CstmrPmtStsRpt.OrgnlGrpInfAndSts.GrpSts     # optional
  accepted: [ACCP, ACSC, ACTC]
  rejected: [RJCT]
  on_unmatched: keep                             # or reject (422)
```

A delivered message waits (reply status `awaiting`); its reply is linked both ways and sets it to `accepted`,
`rejected`, `pending` (any other status: an interim one such as PDNG, still waiting for the final one) or
`received` (no status read). With no reply by the deadline it becomes `overdue`; a late reply still links. A reply
that matches nothing is kept as `unmatched` (or refused). A resent original takes over the wait (the earlier copy
shows `superseded`); if several wait with the same key, the newest is taken. Alert rules of kind `reply_overdue` and
`reply_rejected`; Messages filters by reply status (`GET /api/v1/messages?reply_status=overdue`), and
`GET /api/v1/replies/summary` counts them.

**Merging many messages into one:** an integration with `merge:` checks and maps each message as usual, then
answers 202 at once (`status: merging`, with the merge window) and keeps the mapped record(s) in its open merge
window. When the window closes, one output is built from all of them, in arrival order, and delivered like any
message (retries, repair and resend; correlation id `merge-<window>`). Every value below is the default and can be
changed per integration:

```yaml
merge:
  enabled: false
  close:                     # the window closes at whichever comes first
    every_minutes: 60        # from when it opened (null: not by time)
    at: []                   # or at times of day, e.g. ["18:00", "23:30"]
    timezone: Asia/Singapore
    max_messages: 10000      # when full: closed to new messages at once, the next ones open a new window
    max_mb: 50
    idle_minutes: null       # or after this long without a message
  items: null                # records within each mapped message, e.g. rows[*] (null: the message is one record)
  output_items: rows         # where the records go in the output (dots for nesting, e.g. report.carriers)
  group_by: []               # with fields: one summary row per group (no group_by: one row for the window)
  fields: []                 # [{to, from | count: true | sum | avg | min | max | last, round}]; empty: list every record
  sort_by: []                # paths, '-' in front for descending
  header: {}                 # values at the top of the output: fixed, or $window.id / .opened_at / .closed_at / .count / .records
  on_empty: skip             # a window with nothing in it sends nothing (send: an empty file)
```

A message that fails its checks never joins a window; once repaired it joins the window open at that point. A
message that arrives while its window is closing goes to the next one. A window keeps the settings it opened with: a
change to the integration closes it with those first. Waiting records are encrypted with `UT_DATA_KEY` and cleared
once the output is built; the inputs show `merged` with a link to the output. Windows are closed by the
background-jobs leader within seconds of being due, or by a person (**Operations › Merge windows**, Close now; or
`POST /api/v1/merge/windows/{id}/close`). Resending the merged output delivers the same file again; it is not merged
a second time. Not combined with `large_file` or `routing` (refused when proposed). Checked with two servers on
PostgreSQL and 1,000 messages sent at once to both, `max_messages: 50`: 20 windows of exactly 50, every record in
exactly one output.

**Partner templates:** mark a base integration `template: true` and create partners with
`extends: <template>`, their own `params` (used as `$params.name` in the mapping) and any overrides; rules
with the same `to:` replace the template's, `remove_fields` drops some. **Integrations ▾ › Partners from a template…**
onboards a whole list (CSV/Excel: `id`, `name`, settings like `outbound.url`, parameters) as one change
request per partner.

**EDI and HL7 v2:** formats `x12`, `edifact`, `tradacoms` and `hl7` read and write the syntax. Segments that
occur once are objects, repeated ones lists; elements are named by position (`BEG03`, `NAD02.1` for a
component, HL7 `PID_5.1`). Declare loops so line items stay together:
`source: {format: x12, options: {loops: {PO1: [PID, PO4], N1: [N3, N4]}}}` gives
`transactions[0].PO1_loop[*].PO1.PO107`. When writing, map the header (ISA/GS, UNB, STX, MSH) and the
business segments; Parley adds SE/GE/IEA, UNT/UNZ and MTR/END with the right counts. Message definitions
(which segments and codes a partner uses) are yours to keep in the format directory.

**Output in another character encoding:** older systems that read Windows-1252, ISO-8859-1 or Shift-JIS files:
`target: {format: csv, options: {encoding: cp1252}}` (also `txt`, `x12`, `edifact`, `tradacoms`, `hl7`, and `xml`,
whose declaration says so). Parley sends the bytes in that encoding with `charset=` in the content type, and
stores and shows the text as usual. A character the encoding lacks (e.g. `Ł` in ISO-8859-1) stops the message
at the write step with the character and line; `encoding_errors: replace` writes `?` instead.

**Mainframe files:** `format: cobol` with `options: {encoding: cp037, copybook: |…}` reads and writes
EBCDIC (or ASCII) records laid out by a COBOL copybook: PIC X/9 with S and V, COMP-3, COMP/BINARY,
zoned signs, OCCURS (DEPENDING ON), REDEFINES, FILLER; `line_sequential: true` for files with line
breaks. Records come out as `records[*].FIELD-NAME`. Binary messages are stored and resent as base64.

**Names from data, namespaces and list roots:** `name_from: [{items: xbrl.fact, key: concept}]` turns a
list into elements named by a field (XBRL facts, dynamic JSON keys); `target.options.namespaces:
{xbrli: http://www.xbrl.org/2003/instance, …}` writes prefixed XML names; `unwrap: ops` makes a list the
whole output (JSON Patch).

**Excel as a message:** `source: {format: xlsx, options: {sheet: Orders, header_row: 1}}` reads a workbook
like CSV (`rows[*].Column`); `all_sheets: true` gives `sheets.<name>[*]`. Formulas give their saved results;
dates become ISO text.

**Service levels:** `sla: {deliver_within_minutes: 10, warn_percent: 80, arrivals: [{name: Morning payment file,
by: "10:00", days: [mon, tue, wed, thu, fri], timezone: Asia/Singapore}]}`. The dashboard shows each SLA as met,
at risk or breached; an alert rule of kind `sla` sends a message when one turns amber or red. Every message
shows its end-to-end time (received → delivered or failed, retries included).

**Business metrics:** `metrics: [{kind: Payments, items: "batch.payments[*]", amount: amount, currency: currency, side: input}]`
records what each completed message is worth; the dashboard adds it up in the reporting currency set in Admin › Settings,
using the rates in your own FX reference table (key column `currency`, column `rate`).

**PDF and scanned documents:** `source: {format: pdf, options: {fields: [...], tables: [...]}}` reads text
PDFs exactly and scanned pages through OCR (needs the `tesseract` program; it is in the Docker image).
Field rules take a value after a label (`after: "Invoice No"`, `next_line: true`) or by pattern
(`find:`), typed as text, number, amount, integer or date; table rules take repeating lines by a row
pattern with named columns (`row: "^(?P<sku>\S+)\s+(?P<qty>\d+)…"`, `start`, `stop`, `skip`). The
message is `{fields, tables, text, pages, extraction, document}`. Optional AI extraction
(`options.ai`, an OpenAI-compatible endpoint named by an environment variable, off unless set) fills
fields the rules can't find. `document_review: {when: uncertain}` (default) holds documents with a
missing field, an unread table line, OCR pages or AI values in Admin › Approvals › Documents, where a
person checks them against the original PDF, corrects and approves (processing continues) or rejects.

**Word documents and images:** `format: docx` reads a Word document's paragraphs, tables, headers and footers exactly
(no OCR); a table row becomes one line with its cells joined by ` | `, so `after:` and `row:` rules work on it, and
every table is also in the message as `grids` (`[[cell, …], …]`) for mappings that read cells directly. Old `.doc`
files must be saved as `.docx`. `format: image` reads PNG, JPEG and TIFF (every page of a multi-page TIFF) by OCR;
image pages are marked as OCR, so `document_review: uncertain` always shows them to a person, with the picture
beside the fields. Both use the same field, table and AI rules as PDF documents.

## API

| Method | Path | Auth |
|---|---|---|
| POST | `/api/v1/ingest/{integration}` | per integration |
| GET | `/api/v1/messages?integration=&status=&q=&since_hours=` | viewer |
| GET | `/api/v1/dependencies?hours=` | viewer (dependency map: systems, integrations, routes, templates, reference tables) |
| GET | `/api/v1/dependencies/impact?node=sys:sap-s-4hana` | viewer (what breaks if it goes down; recent messages need messages.view) |
| GET | `/api/v1/impact/where-used?field=customer_name` | viewer (where a field is used: mappings, partners, routes, checks, schemas, tables, directory, specs) |
| POST | `/api/v1/impact/preview` `{integration_id, content, action}` | viewer (what a change would break, before submitting) |
| GET | `/api/v1/lineage/{id}`, `/api/v1/lineage/{id}/trace?field=` | viewer (field lineage; one field traced back to its source system and on to its target) |
| GET | `/api/v1/messages/{id}/lineage` | viewer (the values of one message at each step, routed messages included) |
| GET | `/api/v1/assist/status` | signed in (is Envoy on, may I use it) |
| GET, PUT | `/api/v1/assist/settings`; POST `/api/v1/assist/models`, `/api/v1/assist/test` | admin (switch Envoy on, connect the bank's own model; see `docs/ENVOY.md`) |
| POST | `/api/v1/regression/run` | `integrations.edit` or `integrations.approve` (rerun recent messages through a proposed config or a change and compare) |
| GET | `/api/v1/about` | signed in (version, build, release notes) |
| GET | `/api/v1/regression/runs`, `/api/v1/regression/runs/{id}` | `integrations.view` (results; a change's latest run is also in `GET /api/v1/changes/{id}`) |
| GET, POST, DELETE | `/api/v1/regression/cases`; POST `/api/v1/regression/cases/run?integration=` | view / `integrations.edit` (saved test messages) |
| POST | `/api/v1/assist/chat` | `assist.use` (Envoy assistant: a request in plain words → results, buttons, or a change to confirm) |
| POST | `/api/v1/assist/draft-mapping`, `/api/v1/assist/rule`; GET `/api/v1/assist/gaps/{comparison}` | `assist.use` (draft mapping, rule from plain words, gap suggestions) |
| POST | `/api/v1/assist/draft-integration` | `assist.use` + `integrations.edit` (accepted rules become a change request) |
| GET | `/api/v1/sla?hours=` | viewer (service levels per integration: met / at risk / breached, recent SLA alerts) |
| GET | `/api/v1/business?hours=` | viewer (business value and counts per kind, in the reporting currency) |
| GET | `/api/v1/messages/{id}/original` | viewer (the received file, e.g. the PDF) |
| GET | `/api/v1/reviews`, `/api/v1/reviews/{id}` | viewer (documents waiting for review) |
| POST | `/api/v1/reviews/{id}` `{approve, fields, tables, note}` | operator (`messages.resend`) |
| GET | `/api/v1/messages/{id}` | viewer |
| POST | `/api/v1/messages/{id}/resend` `{payload?, note?}` | operator |
| POST | `/api/v1/messages/{id}/reveal` `{reason}` — protected values in full, audited | data.unmask |
| GET/POST | `/api/v1/protection/rules` `{field, scope: all\|integrations\|message, integrations?, message_id?, apply_stored}` | data.protect |
| DELETE | `/api/v1/protection/rules/{id}` | data.protect |
| GET | `/api/v1/protection/fields?integration=` — field names to pick from | data.protect |
| GET | `/api/v1/compliance` — latest check, history and schedule | audit.view |
| POST | `/api/v1/compliance/run` — check now | audit.view |
| PUT | `/api/v1/compliance/settings` `{enabled, time, timezone}` | roles.manage |
| POST | `/api/v1/compliance/baseline` `{integrations?, comment}` — propose running configs as approved | integrations.edit |
| GET | `/api/v1/drift?status=open` · POST `/api/v1/drift/scan` · GET `/api/v1/drift/analyse/{id}` | integrations.view |
| POST | `/api/v1/drift/{id}` `{status: dismissed\|open, note}` · POST `/api/v1/drift/{id}/propose-fix` `{path?}` | integrations.edit |
| GET | `/api/v1/api-watch` · POST `/api/v1/api-watch/check?integration=` | integrations.view |
| POST | `/mcp` (JSON-RPC 2.0, `Authorization: Bearer <agent token>`) | the token's person's permissions |
| GET, PUT | `/api/v1/git/settings` `{enabled, provider, api_url, repo, branch, path, token_secret, webhook_secret, parley_url}` · POST `/api/v1/git/test` | GET: integrations.view; PUT, test: roles.manage |
| POST | `/api/v1/git/export` · POST `/api/v1/git/pull-requests/{n}/refresh` | integrations.edit |
| GET | `/api/v1/git/status` · `/api/v1/git/pull-requests[/{n}]` · `/api/v1/integrations/{id}/git` | integrations.view |
| POST | `/api/v1/git/webhook` (signed by the Git provider with the webhook secret) | none: the signature |
| GET | `/api/v1/messages/{id}/charset` · `/api/v1/text-rules` · `/api/v1/charsets` | messages.view (charsets: integrations.view) |
| POST | `/api/v1/messages/{id}/charset` `{fixes: [{value, replacement, scope}], resend}` · PATCH, DELETE `/api/v1/text-rules/{id}` | messages.resend |
| GET | `/api/v1/languages` · `/i18n/{lang}.json` · PUT `/api/v1/auth/me/language` `{language}` | none (catalogues); signed in |
| GET | `/api/v1/incidents` (`status=active\|open\|in_progress\|resolved`, `kind`, `category`, `integration`, `q`) · `/summary` · `/{INC…}` · `/{INC…}/fix` (Envoy's plan) | messages.view |
| POST | `/api/v1/incidents/{INC…}` `{status, category, assignee, note}` · `/{INC…}/raise/{jira\|servicenow\|webhook}` · `/{INC…}/fixed` `{text}` · `/scan` | incidents.manage |
| GET | `/api/v1/licence`: edition, dates and status for everyone; servers in use and the rest for administrators | signed in |
| PUT | `/api/v1/licence` (the licence file as the body) · POST `/api/v1/licence/check` (read the files again) | roles.manage |
| GET, PUT | `/api/v1/incidents/settings` (with `teams.rules`) · POST `/api/v1/incidents/settings/test/{tool}` · `/settings/test-teams` | roles.manage |
| GET, PUT | `/api/v1/agents/settings` `{enabled}` (PUT: roles.manage) · GET, POST, DELETE `/api/v1/agents/tokens[/{id}]` `{name, scope: read\|propose, days}` | agents.use (all tokens: users.manage) |
| POST | `/api/v1/integrations/{id}/run-steps` `{message_id \| sample, stop_after?, start_at?, content?}` · `/api/v1/change-sets/preview` · `/api/v1/change-sets` `{operation, find, replace, integrations?, comment}` | integrations.edit |
| POST | `/api/v1/change-sets/{n}/approve\|reject` `{comment, acknowledge_regression}` | integrations.approve |
| GET | `/api/v1/reconciliations` · `/api/v1/reconciliations/{id}/runs` · `/api/v1/reconciliation-runs/{id}` | messages.view |
| POST, PUT, DELETE | `/api/v1/reconciliations[/{id}]` `{content: YAML, enabled}` | integrations.edit |
| POST | `/api/v1/reconciliations/{id}/run` `{left?: file, right?: file}` · `/api/v1/reconciliation-runs/{id}/decide` `{differences, winner}` · `/send` `{confirmed: true}` | messages.resend |
| GET | `/api/v1/replays[/{id}]` · `/api/v1/replays/sources` · POST `/api/v1/replays/preview` | messages.view |
| POST | `/api/v1/replays` `{source_system \| sources, date_from, date_to, targets, mode, batch_size, rate_per_second, confirmed: true}` · POST `/api/v1/replays/{id}/pause\|resume\|cancel` | messages.resend |
| POST | `/api/v1/api-watch/{id}/definition` `{content}` · POST `/api/v1/api-watch/{id}/accept` `{note}` | integrations.edit |
| GET | `/api/v1/formats/{id}/version-impact` — changes from the previous version and integrations at risk | integrations.view |
| GET | `/api/v1/failures/clusters?hours=168` · `/api/v1/failures/clusters/{key}/messages` | messages.view |
| POST | `/api/v1/failures/clusters/{key}/resend` — resend a group that failed at delivery | messages.resend |
| GET | `/api/v1/health-report?days=30` · `/api/v1/health-report.csv` — integration health report | integrations.view |
| POST | `/api/v1/testdata/generate` · `/api/v1/testdata/download` — test messages from a format or schema | integrations.view |
| GET | `/api/v1/glossary` · `/api/v1/glossary/coverage` · `/api/v1/glossary/export.csv` — business glossary | integrations.view |
| GET | `/api/v1/timings/{integration}?days=7` — time per stage per day, against the period before | messages.view |
| POST/PUT/DELETE | `/api/v1/glossary` · `/api/v1/glossary/{id}` · `/api/v1/glossary/import` | formats.manage |
| GET | `/api/v1/admin/secrets` — where each secret name is found (names only) | roles.manage |
| POST | `/api/v1/evidence/pack` `{integrations?, date_from, date_to, purpose, samples}` — evidence ZIP | audit.view |
| POST | `/api/v1/evidence/verify` (ZIP as body) — was the pack changed? | audit.view |
| POST | `/api/v1/admin/secrets/refresh` — read the secrets managers again | roles.manage |
| GET | `/api/v1/integrations/{id}` | viewer |
| PUT/DELETE | `/api/v1/integrations/{id}` → creates a change request (202) | admin (maker) |
| GET | `/api/v1/integrations/{id}/versions` | viewer |
| POST | `/api/v1/transform/preview` | viewer |
| GET | `/api/v1/stats` | viewer |
| GET | `/api/v1/reference-tables`, `/{name}`, `/{name}/download` | viewer |
| POST | `/api/v1/reference-tables` (upload, 202), `/{name}/retire` | formats.manage (maker) |
| POST | `/api/v1/reference-tables/changes/{id}/approve` · `/reject` | formats.approve (checker) |
| POST | `/api/v1/reference-tables/{name}/test` `{keys, column?, as_of?}` | viewer |
| GET | `/api/v1/partners/templates` | viewer |
| POST | `/api/v1/partners/bulk` `{template, file, dry_run?}` | integrations.edit (maker) |
| GET | `/api/v1/pollers` · POST `/api/v1/pollers/{id}/run` | viewer · operator |
| POST | `/api/v1/matching/jobs` · `/{id}/pairs/{n}` · `/{id}/xref`; GET `/{id}/export?what=pairs\|golden` | formats.manage |

Management calls use the sign-in session cookie (with header `X-UT-CSRF: 1` on changes) or the
`X-Admin-Token` header. Other endpoints:

- **Sign-in:** `POST /api/v1/auth/login` (returns `mfa_required` + `mfa_token` when 2FA is on),
  `POST /api/v1/auth/login/2fa`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`, `POST /api/v1/auth/password`
- **2FA:** `POST /api/v1/auth/2fa/setup | enable | disable | recovery-codes`
- **Users:** `GET/POST /api/v1/users`, `PATCH /api/v1/users/{id}` (incl. `reset_2fa`)
- **Roles:** `GET/POST /api/v1/roles`, `PUT/DELETE /api/v1/roles/{name}`; `GET/PUT /api/v1/settings`
- **Create from files:** `POST /api/v1/wizard/analyze | sheet | build | import`
- **Specifications:** `GET/POST /api/v1/integrations/{id}/specs`, `GET/PUT /api/v1/specs/{id}`,
  `POST /api/v1/specs/{id}/refresh | submit | signoff | withdraw`, `GET /api/v1/specs/{id}/export?format=pdf|docx|html`,
  `GET /api/v1/specs?mine=true`, `GET /api/v1/reviewers`
- **Approvals:** `GET /api/v1/changes`, `GET /api/v1/changes/{id}` (with diff),
  `POST /api/v1/changes/{id}/approve | reject | withdraw`

Interactive docs are at `/docs`.
