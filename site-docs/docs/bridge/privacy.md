# Privacy across the bridge

This page shows what crosses from Citizens to Polis, what stays, and who is responsible. Each tool's own page covers the rest:
[Citizens privacy](../privacy/index.md) and [Polis privacy](../polis/privacy.md).

## What crosses

| Datum | Crosses to Polis | Notes |
|---|---|---|
| Approved statement text | Yes | Public once on Polis: other participants vote on it |
| Statement positions | Yes | The order in the export |
| Assembly name | Yes | Becomes the conversation's topic, public on the voting page and, if listed, on the home page |
| Assembly description | Yes | Cut to 2000 characters; shown under the title |
| Assembly language | Yes | Recorded, not used by Polis |
| Export time | Yes | Part of the file |
| Findings, evidence, transcript excerpts, the Why trail | No | The Why panel's excerpt is for the organizer only |
| Audio, speaker labels, participant data, table numbers, Citizens ids | No | The file carries no such field |

Polis first returns the conversation id, three links and per-statement `tid`. When an organizer refreshes results, Polis returns
versioned aggregates only: participation and vote counts, statement totals, consensus, opinion-group sizes and group-level results.
No individual vote, vote history, participant/user id or cookie is accepted or stored by Citizens. Only when an organizer or
participant explicitly opts into personal linkage does the separate cluster endpoint return xid-to-group assignments; these are not
part of the aggregate results endpoint.

## Two lines of defence

1. Citizens writes statements to a style card: no names, no table numbers, no quotations, no "our table". The organizer reads
   and approves every statement before anything leaves.
2. Polis refuses the whole call if a statement contains an e-mail address, a phone number, a table reference or is wrapped in
   quotation marks; see [Contract](contract.md#rules). The refused statements are marked in Citizens.

Neither rule can recognize a name written into a sentence. The organizer's review is the control for that.

!!! warning "The organizer is responsible for what is published"
    Statements and the assembly name and description become public on Polis, in a conversation anyone with the link can read and vote
    on. Read the statements, the name and the description as if they were already published.

## Anonymous, open voting

Polis voting is open to anyone with the link. Participants need no account or name; a random cookie identifies a browser so votes
count once. This remains the default. With explicit organizer/participant consent, Citizens can instead issue a cryptographically
random personal voting xid. Only its SHA-256 hash and a Fernet-encrypted vault value are stored in Citizens; it expires after 30 days
and is deleted with the participant, cycle or assembly. The xid is linked to the Polis opinion group, never to a name, email, vote
history or table at Polis. A cluster-based table assignment is created in Citizens only by an explicit preview/apply action.
Participants see their own table number, never a cluster. Revocation erases the stored credential and future mapping but cannot erase
a vote already recorded anonymously by Polis. No global xid whitelist is enabled.

Votes on statements about public issues can reveal political opinions (GDPR Art. 9). The Polis privacy notice tells
participants what is recorded and states consent by voting after reading it.

## Consent context for assemblies

The consent a table gives in Citizens is recorded against the Citizens [notice](../privacy/consent.md), which concerns the recording
and its processing. Treat Polis voting as a separate, public and anonymous act with its own notice on Polis. Say so in your own
information to participants: the statements derived from their discussion will be published, in anonymised form, for a wider vote.

## Where each datum lives

| Datum | Lives in |
|---|---|
| Audio, transcripts, findings, statement drafts and the Why trail | Citizens (its storage and database) |
| The conversation id, three links, push time and per-statement `tid` | Citizens database, deleted with the assembly |
| Aggregate Polis result snapshots (counts, consensus and opinion groups) | Citizens database, deduplicated by content within each cycle and deleted with the assembly; only an explicitly selected version is republished in a frozen report |
| Cycle ids, conversation ids, direction/origin, status, links and timestamps | Citizens database, deleted with the assembly; participant/table relationships exist only through an explicit consented link or applied plan |
| Process step order, configuration, state, linked round/cycle and pinned source snapshot id | Citizens database (migration 0048), deleted with the backing assembly; reports contain only this sequence and provenance, never raw votes, reusable codes or participant cluster identities |
| Consented xid hash, encrypted vault value, consent/expiry/revocation and current group | Citizens database (migration 0047); 30-day expiry and cascade deletion; no plaintext reusable code is stored |
| API key (Polis side) | Polis database; revoked with `delete-apikey.sh` |
| API key (Citizens side) | Citizens Settings, stored as sensitive configuration, never returned by any API or logged |
| Conversation, statements, votes, participant cookies | Polis database, kept until the conversation is deleted by hand (the purge is off) |

Deleting an assembly in Citizens deletes its seeds, result snapshots, process steps and stored links; it does not delete the Polis conversation. Removing a future process step likewise deletes no external data. Withdrawing
the poll from the devices does not close it either. Close or delete it on Polis.
