---
layout: post
title: "Is an agent that is just code still an agent?"
date: 2026-12-02 09:00:00 +0900
lang: en
ref: day-29
days: "2026-12-02"
permalink: /en/day-29/
summary: "I asked how the five agents in the case study were implemented and got an honest answer: one of them had no model at all. A design for a new LLM agent was drafted and deleted, and what replaced it was a definition, plus three gaps closed in code."
---
Ask how a number is calculated before asking whether it's right: that was where [the last entry](../day-28/) closed. This time the question was how the agents themselves were built. The case study behind this capstone names five agents, each with an autonomy level: Data Assembly, Underwriting, Early-Warning, Collections and Consent Lifecycle. I had been building for weeks without lining the code up against that table. On the afternoon of the 2nd I finally asked:

> How are the agents in the requirements implemented? Especially the data assembly agent?

## The honest answer

The agent didn't dress it up. Data Assembly was a function, `assemble()`, with no language model in it. It collects sources within the consent scope, retries the ones that are unavailable, and decides whether the set is complete. There had been an LLM data-assembly agent earlier, in the KRW version of the product. It was removed at the USD cutover because its reports didn't agree with the code's judgment: in an earlier analysis it reported `complete` on only 17 of 161 traces, and the deterministic safety net behind it had been filling in the gaps every time.

The rest of the map was mixed. Underwriting had an analyst, a reviewer and a transaction classifier. Early-Warning had an investigator. Collections only proposed messages. Consent Lifecycle was a deterministic workflow plus an agent that writes the notices.

The agent offered two ways forward: justify the code-only design in a decision record, or keep the collection in code and add an L3 agent that judges data quality. I picked the second, and the agent drafted a spec: quality signals, a tool to re-fetch a source, a readiness check.

Then its own builder check took the spec apart. One staleness signal would have fired on every application. Several signals had nothing realistic to react to. The re-fetch tool had nothing to show in a live demo. The design kept shrinking as it went.

## "Does it mean anything?"

So I stepped back:

> What are the roles of the Data Assembly agent and the Consent Lifecycle agent? Does it mean anything to make them agents rather than code?

The answer was that the mechanical parts, pulling sources, checking completeness, deleting on expiry, belong in code. Where a model adds value is judgment and communication, and in a synthetic demo even that value is limited. Reasonable, but it felt like an argument for doing nothing, so I asked once more:

> Please think about it again.

The second pass changed the frame. The case study defines an agent by the work it owns and how much it may do on its own, not by whether it calls a language model. Read that way, the question isn't "where is the LLM?" It's "who is responsible for this outcome, and how far can it act without a person?"

Before going further, I made two small decisions. Consent at loan execution would be valid for one year, and a few minutes later the underwriting consent too. Then:

> Please delete the pending Data Assembly design doc. I'll think about it again.

It had never been committed, so deleting it cost nothing. I liked that. A draft that the agent writes in ten minutes is cheap to throw away, as long as nobody has started building on it.

## Three gaps

With the ownership frame, I asked for the current state against the requirement of five agents. The table that came back was the most useful thing that day:

| Agent | Required | As built |
|---|---|---|
| Underwriting | L2 | OK |
| Early-Warning | L4 | OK |
| Data Assembly | L3 | Code only, with no record of why |
| Collections | L3 | Every message needed officer approval, so in practice L2 |
| Consent Lifecycle | L4 | Deletion only on expiry or withdrawal; a declined applicant's data stayed for a year |

I asked for a detailed analysis of fixing the three gaps. One finding stopped me: making Collections L3 would reverse a rule from a design three weeks earlier, that no collections message goes out without an officer's approval. Back then that was a safety decision. Now it was the thing keeping the agent at L2.

I chose all three: an early end for consent, a decision record for Data Assembly, and staged autonomy for Collections. The builder check then raised a question I hadn't thought of. Every demo scenario that leads to a missed payment is a hardship case, and hardship always goes to an officer. So the new auto-send path would never appear in the demo. I chose to keep the rules strict and prove auto-send with tests only, rather than loosen them for the stage.

The design document listed ten judgment calls the agent had made on its own, so I reviewed those rather than the whole text, and approved the design.

## What shipped

The plan had nine tasks, and the agent ran them subagent-driven: an implementer and a reviewer per task, fix rounds where the reviewer found something, then one review of the whole branch, which produced its own wave of fixes.

- **Consent purpose end.** When an application is declined, closed without a decision or fails, or a loan is fully repaid, deletion moves up to 30 days later (or the original expiry if sooner), and no renewal notice is sent. The console shows the scheduled deletion and the reason.
- **Collections staged autonomy.** Deterministic code, not the model, decides whether a message can go without an officer. Everything has to hold: first miss, a pre-approved script, no hardship signal or high alert, an agent draft rather than a fallback, all policy checks passing, the kill switch on, and contact hours and the weekly limit checked again at send time. Otherwise it waits for an officer, with the reason shown.
- **ADR-013.** An agent is defined by the work it owns and its autonomy level. Data Assembly's L3 work is done by deterministic code, and the record says why, including the 17-of-161 history.

## Seven conditions, in code

[ADR-013](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-013-agent-autonomy-mapping.md) and the [design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-02-agent-autonomy-gaps-design.md) write the auto-send conditions as seven lines: first miss, a pre-approved script (`check_in`, `payment_reminder` or `missed_payment`), no hardship signal, an agent draft, all policy checks passing, the switch on, and the send-time re-check. The first six are decided by one function in [`collections.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/collections.py). Shortened, it reads:

```python
def autonomy_for(case, proposal, *, enabled):
    reasons = []
    if not enabled: reasons.append("auto_send_disabled")
    if case.missed_count != 1: reasons.append("not_first_miss")
    if proposal.get("script_id") not in AUTO_SEND_SCRIPTS: reasons.append("script_needs_officer")
    reasons += [f"hardship_signal:{s}" for s in signals]  # hardship signals from the draft and the latest alert
    if proposal.get("by") == "fallback": reasons.append("fallback_draft")
    reasons += [f"check_failed:{k['id']}" for k in proposal.get("checks") or () if not k.get("ok")]
    return {"mode": "officer" if reasons else "auto", "reasons": reasons}
```

What I noticed is the return value. It isn't a single "can't send" boolean but a list of reason codes. The console turns each code into a sentence, like "Hardship signal: sales_slump", under "Why officer approval". Hardship signals come from the draft's hardship category, the latest alert's primary and secondary causes (a sales slump, a settlement hold, a return spike, high-cost borrowing) and an alert severity of high. The seventh condition is checked again at the moment of sending: contact hours (08:00 to 21:00 Korean time) and a limit of seven contacts in seven days. If that blocks a message, `send_time_check:<code>` is added as the reason. The model never takes part in this decision. The agent's job ends at picking a draft from the approved scripts and writing the reason.

The switch, `COLLECTIONS_AUTO_SEND`, is on by default; turning it off sends every contact back to officer approval. The ADR also says explicitly that this decision replaces the anti-goal from the November 11 design, "a collections message goes out without officer approval". The old rule wasn't changed quietly; the record says it was changed.

## Consent whose purpose has ended

On the consent side, one command was added on top of the lifecycle from [the post about when deletion is complete](../day-21/). When an application orchestration ends as declined, closed without a decision or failed, or when a post-loan replay ends with every installment paid, a `purpose_end` command goes onto the `consent-commands` queue. The lifecycle moves the expiry to whichever comes first, the original expiry or 30 days later, and on that day deletes through the existing path.

```python
CONSENT_TTL_DAYS = 365        # both underwriting and monitoring consent: one year
PURPOSE_END_GRACE_DAYS = 30   # grace between purpose end and deletion
```

Why 30 days instead of deleting at once is in the ADR too. Immediate deletion is simplest, but the evidence for a dispute or a ledger check would disappear with it. The command isn't sent after approval or withdrawal: approval leads to a loan, and withdrawal is already on the deletion path. A fully repaid loan keeps a `repaid_at`, and an attempt to restart a replay on it is refused with 409.

## Deploy and live check

The live check had three scenes. First, a renewal notice was sent to a consent that had been running since before the deploy; 32 seconds later "Renewal notice" appeared. A lifecycle instance that was already running had handled the command under the new code. Consent lifecycle orchestrations live for close to a year until expiry, so whether a new deploy breaks old instances was the first thing to check. Next, a new application was declined, and the consent tab showed "Scheduled deletion: 2027-01-01 (purpose ended: Application declined)", exactly 30 days after December 2. Pressing the demo's `Expire now` turned the deletion proof to `Complete`. Last, a sales-slump seller's first collections case in week 13 of its replay arrived awaiting approval, with "Hardship signal: sales_slump" among the reasons. The rule had sent this case to a person, as intended.

That was PR 49, deployed the same evening, and live checks passed. One thing in the live check looked off: a hardship seller's collections card said "Fallback draft (agent unavailable)". We put it down to the gateway's token limit and moved on. That guess turned out to be wrong, and it's the next post.

## Takeaway

When you ask an agent "is this really an agent?", the first answer may be a defence of what exists, and it's worth asking again. The useful question wasn't whether something uses a model, but what work it owns and how far it can act alone. Keep drafts cheap until the frame is right; deleting a design is a normal step, not a failure.
