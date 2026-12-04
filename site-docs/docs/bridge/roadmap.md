# Roadmap and open questions

This page lists what the bridge does not do yet, so that you do not plan around it. Settled items at the end are already built.

## Open questions

* Database backups for polis.democracyroutes.com: a nightly `pg_dump` into the `backups` volume plus a copy off the host, with
  retention to decide. See [Deployment](../polis/deployment.md#backups).
* Whether Citizens should let the organizer choose `strict_moderation`. Citizens sends a description and no `strict_moderation`.
* Polis as a Nextcloud ExApp. Two candidates are noted: a thin ExApp that uses the Democracy Routes Polis by default (one click,
  data on our servers), or an all-in-one Polis ExApp (one click, data in the organization's Nextcloud). The all-in-one version
  needs the clients patched for the AppAPI path prefix, a one-container build and a check that the participant cookie survives the
  proxy. It is also open whether this is a separate ExApp or a section of the Citizens ExApp.
* Whether the Polis notice covers voting, since votes can reveal political opinions.
* The operator fields of the Polis legal pages that the operator fills in: address, hosting country, authority, retention and
  governing law.

## Settled

The Polis statement length limit is 140 characters as a target and 400 as the hard limit. Citizens pushes directly, with the import
call.

Aggregate results return through `citizens.polis-results/1` and the organizer-triggered `PULL_POLIS` job. Deduplicated versions can
be selected for the unified text/PDF report; frozen/public reports change only through explicit republication. Polis holds no table
information and votes are never linked to a table, so no per-table Polis breakdown is possible.

Repeated conversations are supported as stable `cycle_id` cycles: Citizens-first statement pushes, Polis-first attachment, empty
pre-assembly starts, result refreshes and deterministic draft briefing rounds. Briefings use no AI.

Optional consented xid links and cluster-based table assignment are built (migration 0047), without a global whitelist. Mixed and
homogeneous previews include ungrouped participants and apply only to empty, not-started rounds. No vote history or participant-cluster
mapping is shown to participants.
