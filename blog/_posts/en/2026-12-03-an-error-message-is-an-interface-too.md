---
layout: post
title: "An error message is an interface too"
date: 2026-12-03 09:00:00 +0900
lang: en
ref: day-30
days: "2026-12-03"
permalink: /en/day-30/
summary: "Preparing the live demo, I added a scene where the collections agent sends a message on its own. On the first live run it fell back instead. The model was fine; the tool had rejected its proposal with an error that gave it nothing to fix."
---
[The last entry](../day-29/) ended with a fallback draft on a collections card in the live check, which we put down to the gateway's token limit. The demo is short, about two minutes, and on the 3rd I wanted a plan for it rather than a script I'd improvise from:

> I have to demo against the evaluation rubric. Please think about the best way to do it.

The agent proposed an outcome-first structure: submit a live application at the start and come back to its result at the end, and fill the middle with pre-staged cases. It also listed preparation for the day before and flagged two risks. The application gateway stops itself overnight to save cost, and the live replays share one token-per-minute limit with live underwriting. That limit, it said, was probably why the previous evening's collections card showed a fallback draft.

It also pointed at a gap from the day before. Collections now had staged autonomy, but it existed only in tests, because every demo miss was a hardship case. I chose to add a live scene for it, and to have the script rewritten and the pre-staged cases prepared.

## A miss that isn't hardship

The design problem was interesting. To show auto-send, the seller has to miss a payment without looking like they're in trouble. A funding shortfall would trip the early-warning agent, and an alert makes the case hardship. The agent checked one idea, a large one-off tax payment, and found it would need about $7,500 against a balance of about $8,000, which would raise an alert on its own.

So the scene became an operational failure instead. A pet-care seller's debit authorization lapses, the first installment's automatic debit is skipped, and it's retried five business days later. The balance stays healthy, no alert fires, the first miss qualifies for auto-send, and the retry clears the case.

The agent wrote the tests first and watched them fail. The full suite caught one more test that expected the scene list to have 15 sellers, not 16. That was PR 51. It was merged and deployed before noon, and smoke passed. In the [demo script](https://github.com/freeman9844/ms-ama-04/blob/main/docs/demo/demo-script.md) it became scene S3b, fifteen seconds long (1:25 to 1:40): a first miss with no risk signal, sent by the collections agent on its own, and a card stamped `Sent by agent (auto, pre-approved script)`.

## The first live run

Then live preparation. The pet-care application came back eligible, I approved it, and the agent started the 26-week replay. It paused at week 5 with the card I didn't want to see:

"Awaiting officer approval. Fallback draft (agent unavailable)."

Every policy check had passed. The rule worked exactly as designed: a fallback draft is never sent automatically. But the scene depends on the agent writing the draft.

The token-limit theory didn't survive the logs. The agent's calls to the agent service had all returned 200, and so had the model calls through the gateway. Nothing was throttled. The conversation itself wasn't readable, because the agent service only accepts traffic from the private network. So the agent read its own code instead. The collections run falls back in three ways: agents turned off, an error, or a run that ends without an accepted proposal. Only the last fit.

The `propose` tool checks the reason text before accepting it. Numbers and dates have to come from the allowed evidence, and a clause with a dollar sign has to be a plain statement of fact. A model explaining a missed installment will naturally write the due date and the amount. If it did, `propose` returned one thing:

```
{"error": "invalid_proposal_language_or_evidence"}
```

No list of what was wrong, no hint. From the model's side, that's a closed door. It stopped, the run ended with no proposal, and the system fell back, safely, quietly, and looking like an availability problem.

I should be clear that this was the most likely cause, not an observed one. We couldn't see the conversation. What made us confident was that the fix below worked on the next run.

## Giving the agent something to fix

The fix had two halves. When `propose` rejects a proposal, it now returns the specific `issues` and a `hint`: rewrite the reason as short plain English with qualitative grounds, and don't cite dates, dollar amounts or numbers other than the installment number and missed count, because the officer already sees those details. The installment number became an allowed number. The agent's instructions now say the same thing up front, and add one sentence: if `propose` returns an error, fix the text and call it again.

In code, only a few lines changed ([`collections.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/collections.py)):

```python
# before
if any(usd_language.issues(s, [amount], [missed]) or _banned_in(s) for s in texts):
    return {"error": "invalid_proposal_language_or_evidence"}

# after
found = [i for s in texts for i in usd_language.issues(s, [amount], [missed, installment_no])]
if found or any(_banned_in(s) for s in texts):
    # return the reasons so the model can fix the text and propose again
    return {"error": "invalid_proposal_language_or_evidence",
            "issues": found or ["banned_phrase"], "hint": PROPOSE_HINT}
```

The check itself didn't get any looser. The same sentence is still rejected; only what the rejection carries has changed. The new test shows the difference directly. For a case where installment 3 is missed, "Installment 3 due 2026-11-15 is unpaid; 7 days late." is rejected, and the returned `issues` must contain `7` and the `hint` must mention dates. Then "Installment 3 is the first missed payment (1 in total) with no recent alert." is accepted. The test is a miniature of the conversation the model will have.

This pattern wasn't new. On [the day the investigator's answers kept turning into fixed text](../day-23/), the choice was also between loosening the check and changing what we tell the model, and the check stayed as it was then too. What this day added is that "what we tell the model" includes not just the instructions but the tool's error responses.

Two new tests, a full suite of over 3,000 green, PR 52. The previous evening's card, the one I'd blamed on the token limit, most likely had the same cause, and the demo notes were corrected to say so.

## Deploying from a moving address

The Function code deploy failed with a 403 from the deployment endpoint, twice. A reachability check before the deploy passed. The deploy didn't, because the office network's outbound address was alternating between two, and the deploy call left from the one that wasn't allowed. The agent added a short-lived rule for the second address, deployed, and removed it. Smoke passed, the window closed, and the deploy history got a note about it.

To unpack that a little: code deploys to a Function App go to a separate SCM (Kudu) site, not the app itself, and this project puts [access restriction rules](https://learn.microsoft.com/azure/app-service/app-service-ip-restrictions) on that site too, blocking everything by default. A deploy opens a "window" that allows the operator's address for a while. The ops tool already had a pre-check: it sends one request to the SCM site, and on a 403 it adds the address reported in the `x-ms-forbidden-ip` response header as a rule. The trouble was that the pre-check request left from the allowed address and passed, and a few seconds later the actual zip deploy left from the other one. The assumption that the check and the action come from the same place had broken. So the deploy history now records the workaround: add the `x-ms-forbidden-ip` value from the 403 response to the Function access rules for a moment, and remove it after the deploy.

## Preparing again

The second pet-care replay ran all 26 weeks. At week 5 the card said "Sent by agent (auto, pre-approved script)", delivery result "Sent", with a reason in the agent's own words and no amounts or dates.

The hardship case went differently, as it should. It paused at week 9 waiting for the customer to pick a self-service plan, so the agent chose "keep the current schedule" on the customer's side and continued the replay. It paused again at week 13 with an agent proposal waiting for an officer, citing a sales slump. That one I left undecided on purpose, for the demo. The deletion-proof case finished about 13 seconds after its consent expired.

One surprise: three of the earlier pre-staged decision cases now said "Closed undecided". Applications without an officer decision close automatically after seven days, and those had been sitting there for about a week. The agent re-created four of them, checked that each showed the right rule codes, and added a note to the demo notes: these cases expire, so re-create them if the presentation moves.

Afterwards I asked which agents actually run during post-loan monitoring, and for more detail on the early-warning and collections agents. Two are central: the investigator, which looks into detector triggers and adjusts the stage, and the collections agent, which proposes within approved scripts. Around them sits a lot of deterministic code, from the detectors and forecast to the rule that decides auto-send. After the day I'd had, that split felt right.

## Takeaway

An error message is an interface, and the agent is one of its readers. A tool that only says "invalid" teaches the model to give up, and a safe fallback then makes the failure look like a slow service. Return what was wrong and how to fix it. And check your explanations: "it was the token limit" was a guess I accepted for a day because it sounded right.
