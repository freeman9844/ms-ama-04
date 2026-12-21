---
layout: post
title: "When can a deletion proof say “complete”?"
date: 2026-11-24 09:00:00 +0900
lang: en
ref: day-21
days: "2026-11-24"
permalink: /en/day-21/
summary: "The same 404 confirmed one deletion and proved nothing about another. Anything we couldn't confirm stayed visibly pending."
---
[The last entry](../day-20/) ended on knowing which check proves which claim, and this time a similar question came up in a deletion proof. It was the day of the English/USD cutover. Late in the afternoon, the cutover branch had 5,797 offline tests passing. The final review still held the merge. The blocker wasn't dollars or cents. A borrower could withdraw consent, and the deletion proof could say “Complete” while some of the data the system had created was in an unknown state.

## What the proof promises

When consent ends, AMALend deletes the raw data collected under it and keeps a deletion proof. The proof lists each item: the raw Blob container, the consent-registry token, Foundry conversations and Code Interpreter containers. Each item has an outcome and a verified flag. The proof is complete only when every item is verified, and only then does the borrower get a completion notice. The decision records stay, so the credit decision can still be explained.

Why delete some things and keep others is in [ADR-009](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-009-deletion-vs-explainability.md). Under Korea's Credit Information Act and MyData principles, when consent ends we must delete the raw data and **prove we deleted it**. At the same time, automated assessments come with a right to an explanation, so the decision has to stay explainable afterwards. So the raw transaction, tax and PG data goes, and only derived features, reason codes, model and rule versions and the officer's decision stay in Cosmos DB. Deletion marks the consent `expired` or `revoked`, then removes the raw Blob container (recording a sha256 manifest), revokes the registry token and deletes Foundry conversations and containers, in that order. Proofs live in the `deletion_proofs` container, and the `repair_consent_deletions` timer retries incomplete ones every five minutes.

That design was older than this day. The question that came up on cutover day was narrower: **which response counts as verification?**

## Same status code, different evidence

| What we observed | What it actually tells us | Recorded as |
| --- | --- | --- |
| DELETE on the container succeeds | We removed it | `deleted`, verified |
| DELETE fails, then GET on that container returns 404 | It's gone, but this attempt didn't remove it | `absent`, verified |
| GET returns 403, a server error, or the network fails | Nothing about whether it exists | failed, pending |
| Registry revoke returns 204 | The registry persisted a tombstone | `revoked`, verified |
| Registry revoke returns 404 or another 2xx | No acknowledgement of a tombstone | retry, pending |
| A Foundry call times out with no IDs | Remote work may or may not exist | inventory unknown, pending |

The first trap came from a race. A worker deletes a Code Interpreter container successfully. It then tries to record the success in the proof, but another worker updated the same proof first. The ETag doesn't match and the write fails. An ETag is the version marker Cosmos DB changes on every write to a document. Send the ETag you read along with your write, and if someone changed the document in between, the write is rejected with 412 ([optimistic concurrency control](https://learn.microsoft.com/azure/cosmos-db/nosql/database-transactions-optimistic-concurrency)). That prevents an overwrite, but it doesn't undo a deletion that already happened elsewhere. On retry, DELETE answers “not found,” the adapter returns false, and the item stays failed forever. The container is gone. The proof can't say so.

The tempting fix is to treat any “not found” as success. We didn't. On retry, the worker now calls GET for that recorded container ID, and only a 404 from that endpoint confirms absence. Forbidden, server and network errors stay unverified. The item is recorded as `absent`, not `deleted`, so the audit trail doesn't claim a deletion that this attempt didn't perform.

The check that went into [`src/agents/runtime.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/runtime.py) returns `bool | None`, not `bool`.

```python
def container_exists(self, container_id: str) -> bool | None:
    """Only a 404 from this container's endpoint confirms absence."""
    status = self._status("GET", f"/openai/v1/containers/{container_id}")
    if status == 404:
        return False
    return True if status is not None and 200 <= status < 300 else None
```

`False` means “gone,” `True` means “still there,” and `None` means “don't know.” [`consent.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/orchestrator/journey/consent.py) records a verified `absent` only on `False`; on `None` it leaves the item failed and waits for the next retry.

The registry went the other way. Consent tokens are signed, so a token's signature stays valid after revocation. The registry's job is to remember which tokens are revoked. Earlier that afternoon the review found that those revocations lived only in memory. A restart or another replica could forget them. That was fixed with durable storage, and the API now answers 204 only after writing the tombstone. The final review then found that a 404 from the revoke call was still accepted as success. A 404 from this registry means “I have no record of it,” not “I've recorded that it's dead.” The token could still be accepted. Now only 204 counts as verification. 404, unexpected 2xx responses and transport errors are retried.

So a 404 from the container endpoint answers “does this exist?” A 404 from the revoke endpoint doesn't answer “is the token revoked?” The same status code carried opposite evidence.

## An empty list is not proof that nothing was created

Foundry was the hardest item to verify because we only know what to delete if the run tells us. The assessment, early-warning and collections workers call Foundry agents. A run can create a conversation remotely and then time out before returning its ID. With Code Interpreter enabled, it can also create containers. [Code Interpreter](https://learn.microsoft.com/azure/ai-foundry/agents/how-to/tools/code-interpreter) lets an agent run Python in an isolated sandbox, and that sandbox is the container. Files used in the calculation can stay inside it, so it's a deletion target too.

The fix was a fence. Each worker now records the attempt on the consent *before* calling Foundry. Known IDs are kept as cleanup targets, but the fence clears only when the response gives a complete, itemized inventory. A successful redelivery doesn't clear an earlier fence: a clean second run says nothing about what an interrupted first run created.

The next two review rounds found adjacent response shapes rather than repeating the old one. First, a missing `output` list was treated as empty, and a top-level text answer was accepted. A response could release the fence without listing anything. For interpreter-enabled agents, a missing, null or malformed inventory now counts as incomplete. Text-only agents that don't use the interpreter still work as before. Next, a message could cite a container that no tool call listed. Cited IDs are now collected across rounds; an unmatched citation becomes a cleanup target and marks the inventory incomplete.

The person reading the proof can see the result. It shows **Incomplete** with “Foundry target inventory is not yet confirmed. The deletion notice is on hold.” Resolving that state requires an authorized inventory of the same Foundry project. The cutover runbook lists it as an operational step, not something a timer can do.

## Four hours of the afternoon

Line the commit times up and you see a review moving one gap sideways at a time.

| Time | What changed | Tests |
| --- | --- | --- |
| 15:01\~15:10 | Upload fence; record deletion evidence before cleanup | |
| 15:17 | After an ETag conflict, a container GET 404 confirms absence (`absent`) | |
| 17:34 | Foundry inventory pending; registry accepts 204 only | |
| 17:56 | Interpreter agents must return an itemized inventory | 346 related; full suite 5,835 passed, 141 skipped |
| 18:09 | Track containers that appear only in citations | 366 related; full suite 5,855 passed, 141 skipped |
| 18:36 | PR #3 (`feat/english-usd`) merged | |

## What the checks prove

Synthetic tests reproduced each failure before its fix. They covered the deletion lost to an ETag conflict, a revoke returning 404 or an unexpected 2xx, a timeout with partial IDs, a malformed inventory after a known container, and citation-only container IDs. By evening the full offline suite was 5,855 passing. These tests prove the decision rule for the response shapes we wrote down. They don't prove that the live Foundry service or the registry returns exactly those shapes. One race also remains and is written in the runbook: checking consent and sending the next [Service Bus](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-messaging-overview) message aren't atomic. Consumers therefore recheck consent and the replay ID before reading raw data. That's recorded in the [cutover runbook](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/usd-cutover.md).

The same rule also shaped that evening's data reset, done at my request in the demo environment. The 483 consent documents held 2,686 references to Foundry conversations. Delete those documents first and you also delete the only list of what to clean up. The approved order was to delete those conversations and confirm they were gone, then remove the database documents. The existing deletion proofs were kept.

## Takeaway

When a check comes back “not found,” ask which question that endpoint answered. On this day the same 404 confirmed one item and proved nothing about another. A proof that stays **Incomplete** and says why is more useful than a **Complete** we can't back up. The 5,797 passing tests didn't cover those paths. A review that asked how each item became “verified” found them.
