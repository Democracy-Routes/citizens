# Citizens 1.0.0-alpha.1 — Public Alpha status

## Scope and maturity

Citizens is a functioning open-source MVP that has been used in a real assembly
of approximately 50 participants. Version 1.0.0-alpha.1 packages the stabilized
standalone application for evaluation, experimentation, development and carefully
supervised pilots. It is not a stable 1.0 release, a security certification or a
claim of production readiness.

The existing Nextcloud runtime remains part of the same codebase. This standalone
release does not claim new Nextcloud runtime acceptance or App Store publication.
Nextcloud 32–35 compatibility declarations are unchanged; the 1.0 alpha version is
newer than the historical 0.9 development metadata and does not modify historical
packages or update channels.

## Previously recorded verification

These results were completed before the repository-consolidation and release-packaging
phase. They are not newly executed release acceptance tests.

- 297 targeted backend regression tests passed in five groups.
- 681 frontend tests passed, with Vue TypeScript checking.
- The production frontend and local Docker image built successfully.
- Isolated Compose startup, health, administrator login, synthetic assembly creation,
  container permissions, placeholder-secret rejection and restart persistence passed.
- Synthetic multi-device, recovery, retention, consent and publication regressions
  passed, including independent decoding of preserved audio segments.

See `TEST_MATRIX.md` in the preserved implementation evidence for the detailed scope
and overlapping test-count warning.

## Recording and operational limitations

Browser recording can be interrupted by operating-system suspension, screen locking,
hidden tabs, browser termination, microphone revocation, storage eviction, power loss
and device failures. Locked-screen and native background recording are not supported
by this Alpha. Physical Android/iOS and realistic-duration acceptance remain open.

For supervised pilots:

- Use two independent recording phones per table, with power and sufficient storage.
- Keep each recorder interface visible and the screen active.
- Use an independent audio backup for important or irreplaceable meetings.
- Watch capture, connection and server acknowledgement separately.
- Verify usable recordings and recovery exports before participants leave.
- Treat redundant devices as redundancy, not additional participant contributions;
  overlapping transcripts are deduplicated before analysis.
- Configure consent, retention, privacy and AI providers for the event and jurisdiction.

Self-hosting does not automatically establish GDPR compliance. Provider copies,
device copies, exports and backups have separate retention responsibilities.

## Outstanding release validation

- Independent Codex diff review and remaining general audit modules.
- Fresh-VPS installation and public HTTPS acceptance using the exact public artifacts.
- Physical Android/iOS, multi-device, long-session and interruption acceptance.
- Full current-candidate backup, restore and rollback acceptance.
- Public artifact acceptance by an external installer.
- Remaining security and privacy hardening recorded in the project backlog.

These activities are outstanding, not failed or silently waived. Their absence is
why this is an experimental Alpha rather than a production-certified distribution.

## Later architectural and product work

Native Android background recording, longer-term recording architecture improvements,
deeper Citizens–Polis integration and optional local AI processing/offloading are
future work and are not represented as implemented in this release.
