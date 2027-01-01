# Citizens — deliberative assemblies

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)

Citizens is an open-source application for **in-person citizens' assemblies and
deliberative workshops**. Phones record table discussions, and the application
turns those recordings into transcripts, per-table summaries and cross-table
findings that a human organizer reviews before publication. It runs standalone
with Docker or as a Nextcloud [ExApp](https://docs.nextcloud.com/server/latest/developer_manual/exapp_development/index.html).

> **Public Alpha — a functioning MVP, not a stable 1.0 release.** Citizens has
> been used in a real assembly of approximately 50 participants. This newly
> stabilized candidate has passed targeted backend and frontend regressions and
> isolated Docker checks, but independent diff review, fresh-VPS/HTTPS acceptance,
> physical-device testing and full backup/restore acceptance remain outstanding.
> Use it for evaluation, experimentation, development and carefully supervised
> pilots, not as the only safeguard for critical or irreplaceable recordings.

Audio retention is configurable, down to **zero retention** (keep only the
report, nothing recorded behind it). The recorder tells each table what happens
to the recording before it starts and records each person's individual consent
against that notice. Set the data controller and contact in Settings, have
counsel read the notice if you are a public body, and rehearse before any event.

```text
50 citizens → 10 tables → 2 phones per table recommended for redundancy
                              │
              records locally, uploads when it can
                              │
                          Citizens
                              │
        transcription with speaker diarization (Deepgram / Mistral)
                              │
            per-table analysis → cross-table synthesis
                              │
                        human review
                              │
                     final report (PDF / MD / JSON)
```

## What it does

* **Offline-first recording.** Audio is written to the phone's storage before
  anything is uploaded, with checksums and idempotent retries to reduce the risk
  of network-related loss. Browser termination, device failure, storage eviction
  and operating-system suspension can still interrupt capture.
* **Two ways to run an assembly, and a third for one table right now.**
  *Live*: you start and end each round and every armed table records
  simultaneously. *Independent*: each table works through the same questions
  on its own schedule, even days apart. *Record now*: one phone, one table,
  no set-up and no planned time — it records until the table is done.
* **Transcription that fits the room.** Four engines, two of which run entirely
  on your own hardware — Vosk can even run built into the app, with its
  language models installed from Settings. Live captions and the transcription of the finished audio
  are separate switches: run both, or run captions alone and let them be the
  record — which skips a second pass over every recording, at some cost in
  accuracy that the report states plainly.
* **A dead phone does not end a table.** Batteries die mid-round. The
  facilitator hands the table to any other phone from the Live tab — or a
  replacement is let in automatically after two minutes of silence — and the
  half already recorded is transcribed and analysed with the rest, so the round
  reads as one discussion. Phones report their battery level while recording,
  so a table can be swapped before it goes dark rather than after. A table can
  also run two or more recorder phones at once, side by side. Since 0.7, a
  recorder that has gone quiet for five minutes is finished by the server
  with the audio already received, from the Live tab's own *Finish recording*
  or by itself — and if that phone wakes up and keeps recording, what it sends
  next is kept too, in a second recording of the same table that is
  transcribed and folded back into the analysis.
* **A facilitator phone, with an AI assistant beside it.** The person running
  a table can carry their own phone — the question, who has registered and
  consented, the recorder phones' health, an organizer's messages, a hand to
  raise — separate from whichever phone is actually recording. An optional AI
  assistant reads the table's live captions and, only when something is worth
  saying, offers the facilitator one sentence to send on or dismiss.
* **Evidence-linked analysis.** Every finding cites the transcript passages that
  support it — speaker, timestamp, exact words. A finding with no evidence is
  discarded automatically.
* **Human-approved output.** AI findings are drafts until an organizer approves
  them; reports distinguish approved findings from AI summaries.
* **Institutional reports.** Branded PDF with an executive summary, points of
  consensus and divergence, and participation coverage — publishable back to the
  table phones so participants see their own outcome.
* **The citizens' half is translated.** The phone recorder — including the
  consent screen people tap before being recorded — is shown in the assembly's
  own language, not the phone's, because it is a shared table device. English
  and Italian today; a missing translation fails the build rather than
  appearing on somebody's phone.
* **Data you control.** Per-assembly Files tab to download, export or delete
  audio and transcripts at any time — and with a self-hosted Whisper server or
  Vosk, recordings never leave your infrastructure at all. **Zero retention**
  goes further: choose it and, once the assembly is closed and its report
  written, the audio, the transcripts and the live captions are deleted
  outright, keeping only the report.
* **Audio can be cleared off the phones.** Recording offline-first means every
  phone keeps a copy of its table's audio, which matters when participants used
  their own devices. Once the assembly is closed, one button asks every phone
  still open to delete it, and reports how many confirmed. Deletion is limited
  to audio the server has accepted, but a powered-off or lost phone cannot be
  cleared immediately. Device copies, exports, provider copies and backups have
  separate retention responsibilities.

## Try the Public Alpha

The recommended installation uses the versioned Docker Compose distribution in
[Democracy-Routes/self-hosted](https://github.com/Democracy-Routes/self-hosted).
Its minimal path pulls the published AMD64 image—building Citizens from source
is not required. See the [self-hosted installation guide](https://github.com/Democracy-Routes/self-hosted#readme)
for exact commands, required environment settings, HTTPS guidance, onboarding,
updates, backups and troubleshooting.

The application image is
`ghcr.io/democracy-routes/citizens:1.0.0-alpha.1`. The mutable `latest` tag is
not used for this Alpha.

## Existing Nextcloud integration

Citizens still includes the Nextcloud ExApp; standalone distribution does not
replace or remove it. Nextcloud 32+ with AppAPI and a deploy daemon is required.
The existing historical installation remains available:

```
occ app_api:app:register citizens <daemon> --wait-finish \
    --info-xml https://raw.githubusercontent.com/Democracy-Routes/nextcloud-citizens/v0.6.2/appinfo/info.xml
```

The standalone Public Alpha does not claim new Nextcloud runtime acceptance or
App Store publication. See the [administration guide](docs/administration.md)
and [standalone guide](docs/standalone.md) for the two runtime modes. Until a
speech-to-text engine and analysis endpoint are configured, the app records and
stores audio but sends nothing to those providers.

## What leaves your server

| Step | Data | Destination | Condition |
|---|---|---|---|
| Transcription | assembled audio of a recording | Deepgram, Mistral, or any OpenAI-compatible Whisper endpoint — **or nothing at all**, with a self-hosted Whisper server or Vosk | only with an admin-configured engine |
| Analysis | transcript text (never audio) | any OpenAI-compatible endpoint, including your own | only with an admin-configured endpoint |

Everything else — audio, transcripts, findings, reports — stays in the app's own
storage on your server, never in users' Nextcloud files.
Full note: [docs/privacy.md](docs/privacy.md).

## Alpha recording and responsible-use limits

- Use **two independent recording phones per table** and keep each recorder page
  visible with the screen active. Redundant recordings are deduplicated before
  analysis; they are not additional participant contributions or stronger consensus.
- Keep an **independent audio backup** for important meetings. Two phones still
  share server, storage, power and venue-network risks.
- Operating-system suspension, screen locking, hidden tabs, browser termination,
  microphone revocation, storage eviction and device failures can interrupt
  browser recording. Native background recording is not included.
- Check each device's capture and synchronization state, and verify that recovered
  audio is playable before participants leave.
- Configure consent, privacy, retention and AI-processing settings for your event.
  Self-hosting does not by itself establish GDPR compliance, security certification
  or production readiness.

See the [recording operations guide](docs/recording-reliability.md) and
[Public Alpha validation status](docs/public-alpha.md).

## Documentation

The full documentation site is at **https://docs.democracyroutes.com** (source in
the dedicated [docs repository](https://github.com/Democracy-Routes/docs)). The
source pages in this repository:

* [Administration guide](docs/administration.md) — install, keys, data, upgrading, troubleshooting
* [Privacy & data handling](docs/privacy.md)
* [Polis seeds](docs/polis-seeds.md) — turn approved findings into statements for a Polis conversation
* [Recovery and import](docs/recovery-and-import.md) — bring a session in from another server; attach audio or a transcript to a failed table
* [Facilitator guide](docs/facilitator-guide.md) — for the person running a table
* [Participant information notice and consent form](docs/consent-form.md)
* [Running one assembly, rehearsed](docs/event-checklist.md) — the day-of runbook
* [Architecture](docs/architecture.md) — how the pipeline works
* [A ten-table rehearsal on your Nextcloud](docs/remote-load-test.md) — for the
  operators of an instance somebody is load-testing from outside
* [Development environment](docs/development-environment.md) — run it locally
* [Testing](docs/testing.md)
* [Contributing](CONTRIBUTING.md) · [Security policy](SECURITY.md) · [Changelog](CHANGELOG.md)

## Democracy Routes, support and contributions

Citizens is one product in the [Democracy Routes](https://democracyroutes.com)
ecosystem. [Polis](https://github.com/Democracy-Routes/polisorbis) is a separate,
optional application for online voting and opinion-group analysis. Citizens
Online remains a [separate experimental project](https://github.com/Democracy-Routes/nextcloud-citizens-online).

Report bugs through [Citizens issues](https://github.com/Democracy-Routes/citizens/issues)
and installation problems through [self-hosted issues](https://github.com/Democracy-Routes/self-hosted/issues).
For installation support, pilot planning or other contact, use the
[Democracy Routes contact page](https://democracyroutes.com/about/#contact).
See [CONTRIBUTING.md](CONTRIBUTING.md) for the canonical development workflow and
[SECURITY.md](SECURITY.md) for responsible disclosure.

## Licence

AGPL-3.0-or-later — see [LICENSE](LICENSE).
