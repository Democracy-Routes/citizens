# Contract

This page is the technical contract between Citizens and a Polis instance: the calls, bodies, limits and what each side stores. The
Polis side is the Citizens-Polis fork of PolisOrbis 1.5.0 (`server/src/routes/citizensImport.ts` in its repository); the Citizens
side is `citizens/services/polis.py`. For the other routes of the fork see the [Polis API reference](../polis/api.md).

Citizens does not expose an API to Polis. Every Citizens organizer route needs an authenticated organizer, and there is no API
token an external service can use. Polis receives the statements that Citizens sends and does not call Citizens. Citizens later
pulls aggregate results by the conversation id it stored from the import response.

## Authentication

Requests to the fork's Citizens endpoints carry `Authorization: Bearer <api key>`. The key is issued per Citizens installation by the
Polis operator (`deploy/prod/create-apikey.sh <email>`), tied to one team account, entered in Citizens under Settings, AI, Polis
together with the instance URL, and stored like the other API keys. Setup and rotation are in
[Connecting an installation](setup.md). If the request also carries a Polis session cookie, the cookie is used instead of the
Bearer header; Citizens sends none.

## The import call

`POST <instance>/api/v3/citizens/import`, `application/json`. The body is the `statements.json` export unchanged (see
[Seeds export formats](../reference/seeds-formats.md)) with optional extra fields:

```json
{
  "schema": "citizens.statement-seeds/1",
  "assembly": { "name": "Assemblea sul centro storico", "language": "it" },
  "exported_at": "2026-10-29T10:00:00Z",
  "statements": [ { "position": 1, "statement": "..." } ],
  "topic": "optional, default: assembly.name",
  "description": "optional, shown under the title, default empty",
  "strict_moderation": false,
  "reuse": true,
  "cycle_id": "optional-stable-cycle-uuid"
}
```

| Field | Rule |
|---|---|
| `schema` | Must be `citizens.statement-seeds/1` |
| `assembly.name` | Required, 1 to 1000 characters after trimming. Becomes the topic and the idempotency key |
| `assembly.language` | One of `en`, `it`, `de`, `fr`, `es`; anything else is ignored. Accepted and recorded, but Polis has no per-conversation language setting: the voting page shows itself in the participant's browser language |
| `statements` | A non-empty array of at most 200 |
| `statements[].statement` | Required, 1 to 400 characters after trimming |
| `statements[].position` | Optional number; statements are ordered by it (file order breaks ties); a missing position is the row's index plus one |
| `topic` | Optional, 1 to 1000 characters; default the assembly name |
| `description` | Optional, up to 50000 characters; default empty |
| `strict_moderation` | Optional boolean (or the strings `true`, `false`); default `false` |
| `reuse` | Optional boolean; default `true` |

Citizens sends the file the JSON export writes plus `topic` (the assembly name) and `description` (the assembly description cut to
2000 characters). It does not send `strict_moderation` or `reuse`, so the defaults apply.

### Response 200

```json
{
  "conversation_id": "3hjm3feewj",
  "cycle_id": "optional-stable-cycle-uuid",
  "url": "https://polis.example.org/3hjm3feewj",
  "moderation_url": "https://polis.example.org/m/3hjm3feewj",
  "report_url": "https://polis.example.org/report/r...",
  "created": true,
  "statements": {
    "added": 12, "skipped_duplicate": 0, "failed": 0,
    "results": [ { "position": 1, "status": "success", "tid": 0 } ]
  }
}
```

`report_url` is `null` if the conversation has no report. Each result has `position`, `status` (`success`, `skipped` or `error`),
`tid` (the Polis comment id, present on success) and `reason` on the others.

### Rules

* The conversation is created active and public, with the assembly name as topic, owned by the account the key belongs to. A
  report (analysis page) is created with it.
* Idempotent per assembly name and account. The conversation is found by owner plus a context of `citizens:` followed by the
  assembly name (whitespace collapsed, trimmed, cut at 990 characters). A second call with the same name finds the existing
  conversation (`created: false`) and adds only statements whose text is new (`skipped_duplicate` counts the rest). Retrying after a
  network error is safe. `reuse: false` forces a new conversation. Two different accounts sending the same name get two
  conversations.
* Optional `cycle_id` is 1–80 ASCII letters, digits, underscores or hyphens, starting with a letter or digit. When present, the
  context is `citizens:cycle:<cycle_id>` and reuse is scoped by API-key owner plus that context, not by name. Same-name cycles cannot
  collide; retries reuse the conversation. The response echoes the id. Only a call with a valid cycle may use `statements: []` to
  start before an assembly. Without it, legacy name-based context and the non-empty statement rule are unchanged.
* Limits: 1 to 200 statements (0 only for that cycle start), each 1 to 400 characters after trimming. Anything out of range refuses the whole call with 400
  `polis_err_citizens_import_invalid` and a `details` list of `field` and `reason`.
* No personal data. A statement that matches any of these rules refuses the whole call with 400
  `polis_err_citizens_import_personal_data` and the offending `position`s (each with a `reason`):

    | Rule | What matches |
    |---|---|
    | E-mail address | `name@domain.tld` |
    | Phone number | 8 or more digits, optionally separated by spaces, dots, dashes or slashes, optionally starting with `+` or `0` or `(0`. Years and small counts have fewer digits |
    | Table reference | The word `table`, `tavolo`, `tisch` or `mesa` followed by a number, optionally with `n`, `n°`, `no.` or `#` between (`tavolo 3`, `table 12`) |
    | Verbatim quote | The whole statement wrapped in quotation marks (`"`, `“…”`, `«…»`, `‘…’`, `'…'`) |

    The guard is simple and errs on the side of refusing. It is the second line after Citizens' own rule that statements carry no
    names, table numbers or quotations. The documents of both repositories list the table words alone ("Tisch",
    "mesa"), but the code requires a number after them.
* Rate limit: 20 imports per hour per account, in memory (a restart resets it), checked after validation. 429
  `polis_err_citizens_import_rate_limited`.
* Errors: 401 without a key, 403 with a wrong one, 400 as above, 429, 500 `polis_err_citizens_import`.

### What Citizens stores

Per assembly (migration 0041): `conversation_id`, `url`, `moderation_url`, `report_url`, the time of the push (`pushed_at`) and, when
the poll is put on the devices, `published_at`. Per statement: the Polis `tid` and the conversation id, only for statements Polis
reported as `success`: a statement skipped as a duplicate on a re-send keeps the `tid` it got the first time. Citizens shows the
three links on the seeds card. The statements sent are marked EXPORTED.

Migration 0046 adds one `PolisCycle` row per conversation, with assembly, origin, direction, status, links, timestamps and optional
round/result links. Existing assemblies are backfilled into a first cycle; their old fields remain the active-cycle compatibility
view. Statement sends and result snapshots carry the cycle id. The published poll URL and published result snapshot stay pinned
when the organizer changes the active cycle.

## The ping

`GET <instance>/api/v3/citizens/ping` with the same bearer header. Response 200:

```json
{"ok": true, "owner_email": "...", "instance": "https://polis.example.org"}
```

401 without a key and 403 with a wrong one. Citizens' **Test connection** calls it and shows whose key it is. `owner_email` is the
stored address of the key's account.

## The results call

`GET <instance>/api/v3/citizens/results/{conversation_id}` uses the same bearer key and requires the conversation to belong to that
key's owner. Ready math returns HTTP 200; absent, empty or incomplete math returns HTTP 202 with `calculation.status` `not_ready`.
Missing and cross-owner conversations both return 404. The versioned response is:

```json
{
  "schema": "citizens.polis-results/1",
  "conversation": {"id": "3hjm3feewj", "topic": "Assemblea sul centro storico"},
  "generated_at": "2026-12-03T10:00:00.000Z",
  "calculation": {"status": "ready", "math_tick": 12},
  "participation": {"participants": 120, "voters": 100, "voters_in_analysis": 85},
  "votes": {"total": 900, "agree": 500, "disagree": 250, "pass": 150},
  "statements": [
    {"tid": 0, "text": "Il comune dovrebbe pubblicare il bilancio.",
     "agree": 80, "disagree": 10, "pass": 10, "group_informed_consensus": 0.82}
  ],
  "groups": [
    {"id": 0, "size": 45, "statements": [
      {"tid": 0, "agree": 40, "disagree": 2, "pass": 3,
       "representative": {
         "direction": "agree", "n_success": 40, "n_trials": 45,
         "p_success": 0.89, "p_test": 0.01, "repness": 0.7,
         "repness_test": 0.8, "best_agree": true
       }}
    ]}
  ],
  "consensus": {
    "agree": [{"tid": 0, "text": "Il comune dovrebbe pubblicare il bilancio.",
               "n_success": 80, "n_trials": 100, "p_success": 0.8, "p_test": 0.01}],
    "disagree": []
  }
}
```

All fields shown are required; nullable numeric fields may be null. `p_success` is a probability between 0 and 1. `p_test` is
Polis's z-statistic, not a probability: any finite positive or negative value is valid, including values greater than 1. `votes`
and statement counts use each voter's latest vote. Group counts cover only voters included in the math. `consensus` contains Polis's selected statements and their statistics. Each
group covers every exported statement; `representative` is null unless Polis selected it for that group. The response contains no
individual votes, participant/user ids, xids, cookies, raw matrices or participant-cluster mapping.

Citizens rejects wrong schema versions, unknown fields, wrong conversation ids, malformed or inconsistent counts and references,
invalid status combinations, oversized/non-JSON responses, and unsafe instance URLs. Authentication and other 4xx refusals are
permanent job failures (except 408/429); network errors, 429 and 5xx are retryable. A 202 `not_ready` response is a successful
fetch and can be refreshed again by the organizer.

### What Citizens stores and how reports use it

Migration 0045 adds `polis_result_snapshots`: assembly id, conversation id, schema version, content hash, calculation status and
tick, Polis generation time, fetch time, and the validated aggregate JSON. It also adds the assembly's pinned publication snapshot.
Snapshots delete with their assembly. The content hash
excludes `generated_at`, so refreshing unchanged results updates the existing row rather than creating a duplicate; changed content
creates a selectable version.

`POST /api/v1/assemblies/{id}/seeds/results/refresh` queues `PULL_POLIS` (202, deduplicated while live). The seeds listing's
`polis.results` exposes the latest snapshot and pull job. `GET /api/v1/assemblies/{id}/report` exposes the selected/latest ready
result, available versions and pull state; `polis_snapshot_id=<id>` selects a version on that route and on `report.md`/`report.pdf`.
Only a ready snapshot enters a report. A pull never changes the frozen/public report: closing or the explicit
`POST .../report/refresh?polis_snapshot_id=<id>` action copies the selected version into it.

### Optional participant links and table assignment

`GET <instance>/api/v3/citizens/clusters/{conversation_id}` is owner-authenticated and returns `citizens.polis-clusters/1` with
only `conversation_id`, `cycle_id`, `calculation.status`/`math_tick`, `assignments: [{xid, group_id}]`, and `ungrouped: [xid]`.
Ready math is HTTP 200; incomplete math/mapping is HTTP 202 with empty lists. Missing and wrong-owner conversations share a 404.
No votes, history, profiles, cookies or participant ids cross. No global xid whitelist is enabled.

Migration 0047 adds participant-cycle links and table plans. Citizens generates 256-bit random xids only after explicit organizer or
participant consent, stores SHA-256 hashes plus the existing Fernet invite-vault encryption, expires links after 30 days, and cascades
deletion with assembly/cycle/participant. Revocation erases the vault value and future mapping; it cannot erase an anonymous vote
already recorded by Polis. Reissue uses fresh randomness. Voting and assembly participation without linkage remain possible.

Organizer routes under `/api/v1/assemblies/{id}/polis` are:

* `GET .../cycles/{cycle_id}/participants` for consent/link/mapping state; `POST .../participants/{participant_id}/link` with
  `{consent: true}` issues, and `DELETE` revokes. `POST .../participants/refresh` queues `PULL_POLIS_CLUSTERS` and updates existing
  links in place. A participant may instead opt in through `POST /api/v1/public/participant/polis-link` with their own bearer.
* `POST .../cycles/{cycle_id}/table-preview` accepts `round_id`, `mixed`/`homogeneous`, optional dimensions and deterministic seed.
  Every roster participant is included; unlinked or unmapped people are ungrouped. Unchanged previews reuse their plan.
* `POST .../table-plans/{plan_id}/apply` explicitly applies a current preview only to a NOT_STARTED round with no recordings or
  existing assignments. Active/ended rounds, stale mappings and occupied rounds are refused, never overwritten. Participants see
  only their own table number, never a cluster.

### Repeated cycles and briefing rounds

`GET /api/v1/assemblies/{id}/polis/cycles` lists cycles and the active id; `POST .../select` selects one. `POST .../start` creates a
stable cycle and queues an empty `PUSH_POLIS` start. `POST .../attach` with `conversation_id` attaches an existing conversation and
queues `PULL_POLIS`: wrong-owner/missing conversations become a permanent FAILED cycle without importing anything. Duplicate
attachments reuse the existing cycle. Refresh uses the selected cycle. Both flows therefore work: Citizens → Polis → Citizens, and
Polis → Citizens → a later Citizens statement cycle. Only approved Citizens findings feed statement generation.

`GET .../cycles/{cycle_id}/briefing` deterministically previews question material from the latest ready aggregate snapshot, without
AI or writes. `POST` on the same path creates one new NOT_STARTED round and links it to the cycle; it never overwrites an existing
round, and a duplicate action returns 409. A pull or active-cycle selection does not mutate frozen/published reports.

## How Citizens runs it

* The push is the `PUSH_POLIS` job, queued by `POST /api/v1/assemblies/{id}/seeds/push`; the refresh is `PULL_POLIS`, queued by
  `POST .../seeds/results/refresh`. Both commit before config/network work, use a 120 second timeout, and never perform HTTP inside
  a request or while holding SQLite's writer lock.
* A key problem, refused content or a missing endpoint is a permanent failure; a 429 or a network failure is not permanent. For
  a personal-data refusal Citizens marks the named positions Refused by Polis.
* Publishing the voting link on the table phones is separate: `POST` and `DELETE /api/v1/assemblies/{id}/seeds/poll/publish`
  (publishing needs a successful send first, otherwise 409), with `GET .../seeds/poll-qr` for the QR code. Withdrawing from the
  devices does not touch the Polis conversation.
* The instance URL and key are the Settings keys `polis_url` and `polis_api_key`.

## PolisOrbis 1.5.0 behavior { #verified-polisorbis-150-behavior }

In PolisOrbis 1.5.0, authentication is a session cookie; API keys exist (`Authorization: Bearer` on the fork)
but PolisOrbis cannot issue one itself; `POST /api/v3/conversations` creates a conversation; `POST /api/v3/comments` with
`is_seed: true` adds a seed and returns its `tid`; the server accepts up to 997 characters per comment while the hard limit used
here is 400, the size of the seed box. The report page of the stock image loaded d3 and Font Awesome from third-party CDNs, which
the fork removed; the admin and participation pages load nothing external.

## Scope boundaries

The bridge carries aggregate results only. It does not link votes to Citizens tables or people, support participant codes, run
successive voting cycles, or assign tables. Those remain separate questions in [Roadmap](roadmap.md).
