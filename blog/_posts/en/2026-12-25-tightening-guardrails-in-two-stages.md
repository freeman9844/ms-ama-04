---
layout: post
title: "Tightening the guardrails in two stages"
date: 2026-12-25 09:00:00 +0900
lang: en
ref: day-50
days: "2026-12-25"
permalink: /en/day-50/
summary: "The day after worker permissions were split per role, a full review found nine places where the docs said a guardrail existed and the code did not quite behave that way. The five that block things (console login, consent expiry, auto-adjust withdrawal, rule integrity, error strings) shipped first, the four about recovery and verification second, both deployed and checked live. The technical and business docs were matched back to their sources. SRE Agent had stopped after going over its monthly usage cap, so the cap was raised just long enough to load the new prompt. A 24-hour recount found zero worker 403s, and three sellers went from application through a 26-week replay to 6/6 repaid."
---
[Last time](../day-49/) each worker got read and write access only to the data it uses, and a worker 403 alert was added to catch any grant we had missed. Around 10 p.m. that night I asked for one more pass:

> Review everything again overall.

The review came back split into topic bundles. I picked code (bundle 1), technical docs (bundle 3) and business docs (bundle 4). Bundle 1 had nine items with one thing in common: the docs and the deck said "there is a guardrail", and the code did not quite behave that way. If a panel asks "does it really block that?", the answer has to come from the code.

We did not fix them all at once. The five that a question would hit directly were blocked and deployed first, and the four about recovery and verification went to a second PR ([design](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-24-guardrail-hardening-design.md)). During design the agent asked one thing: what should happen to an application waiting for the officer when consent ends? Option A ends the application on both revocation and expiry. Option B blocks only revocation and lets an expired one be decided on the retained evidence. Under B we could approve a loan with no data left to monitor.

> A

## Stage 1, "block": five items

| What the review found | What changed |
|---|---|
| With an empty demo password the console accepted any password | Login and every session page return 503, and Bicep `fail()` stops that combination at deploy time |
| An application waiting for the officer stayed there after consent expired | Expiry ends the application like revocation (reason `consent_expired`), and consent is re-read just before the decision |
| An automatic notice could still go out right after auto-adjust was turned off | The setting is re-read right before the irreversible notice. If it is off, the step ends as `auto_adjust_withdrawn` with no notice |
| A rule hash mismatch kept the previous rules in use with no time limit | An integrity error is an immediate 503. Only a communication failure may use the last good rules, for up to 15 minutes |
| Stored error strings could carry source input values | A shared `safe_error` keeps only the location and type of validation errors |

The rule store came from [moving the rules into WORM storage a few days earlier](../day-48/). The docs promised a `503` on a hash mismatch, but the code treated a mismatch and a passing network failure as the same thing and just marked the old rules `stale`. Now they are separate. A tampering signal is blocked at once, and only a brief network outage gets 15 minutes of grace. An integrity error writes a `rules_integrity_failed` log, fires a new alert `alert-rules-integrity`, and every decision now carries the hash of the rules it used, `rules_sha256` ([`store.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/policy/store.py)).

The error string fix looks small, but there is a reason for it. A Pydantic validation error puts the input value in its default message, and an application document is kept longer than the consented source data. A value could survive in an error string after the consent was gone ([`errors.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/shared/errors.py)).

```python
def safe_error(e: BaseException, limit: int = 300) -> str:
    if isinstance(e, ValidationError):
        errors = e.errors(include_input=False, include_url=False, include_context=False)
        parts = ", ".join(f"{'.'.join(map(str, err['loc']))}({err['type']})" for err in errors)
        return f"ValidationError: {len(errors)}개 오류: {parts}"[:limit]
    return f"{type(e).__name__}: {e}"[:limit]
```

The full suite passed 4,597 tests (the 7 failures were known local environment failures), and #179 merged at 00:10. The deploy did not go through in one try this time either. At 00:18 the first runtime build was refused at ACR login. A firewall change had not propagated yet, so we waited 60 seconds and ran it again, then deployed runtime, console and policy in that order. Policy went last because the side that reads the new response field has to be there first.

The live check ran from 00:44 to 01:05 and covered four things:

1. Console login: the right password reached the dashboard, a wrong one got 422.
2. A pet supplies seller applied for $5,000: it reached the officer and was approved.
3. Another seller applied for $3,000: while it waited for the officer we expired its consent with `expire_now`, and about a minute later it was closed with the reason "Consent expired".
4. Policy reported `rules_stale=false`, the new alert was enabled, and there were zero rule error logs.

The policy `/healthz` is not visible from outside the VNet, so we read it by running the smoke job inside the VNet once with a different command. Around 00:51, partway through, the tenant's cost automation stopped the App Gateway. We started it again and, as usual, stopped it ourselves when we were done. Item 3 left one small mismatch. The reason said "Consent expired", but the status label said "Closed (revoked)". It was minor, so we put it off.

## Stage 2, "recover and verify": four items

I sent "Proceed" on the morning of the 25th, and #181 merged at 09:04.

- **Resending steps nobody picked up:** an agent step message has no running mark until a worker claims it. If it went to the [dead-letter queue](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-dead-letter-queues) before that, job-wake, which runs every minute, had nothing telling it to wake the step, and the application stalled. Now each send records a 30-minute claim deadline. If nobody claims the step by then, it is resent with a new MessageId, and after three resends the application ends as `dispatch_unclaimed`. A test confirms that when both the original and the resend arrive, only the one that claims the token first runs.
- **Policy manual manifest:** publishing now writes a list of hashes for the manual text to [WORM storage](https://learn.microsoft.com/azure/storage/blobs/immutable-storage-overview), and the console checks against it before showing anything. That Blob cannot be rewritten, so the reference holds even if the search index changes. A version whose manifest cannot be read shows no excerpts.
- **PII in free questions:** in the officer assistant's free questions, email addresses, phone numbers and account-like digit runs are masked. Date ranges and amounts are what the question means, so they stay. Account numbers split by dots are not masked, and that went into [limitations](https://github.com/freeman9844/ms-ama-04/blob/main/docs/limitations.md).
- **Foundry permission wording:** a comment said the Blob permission on agent storage was granted "only on this project's agent containers". In fact it covers the whole agent-only storage account, and the ABAC condition narrows only the tag and filter actions to those containers. The comment was corrected. The permission itself did not change.

The deploy started at 11:37. We republished the manuals for two rule versions (42 and 63 documents) to fill in the manifests, then deployed the console. The order mattered: the console hides excerpts when there is no manifest, so deploying it first would have made them disappear in between.

The check had one false start. The first application we opened was the one approved in stage 1, and pressing the "checks" chip added no manual lines. That was right: no rule had hit on that application, so there was nothing to show. On an application where R107 and R109 hit, three manual lines appeared, for R002, R107 and R109. A free question carrying a synthetic email, phone number and card number got a 200, and none of those values were in the answer. App Insights recorded one `manual_retrieval` and zero manifest warnings. The tests stood at 4,663 passed and 231 skipped.

## Two doc bundles

> Proceed

Bundle 3 was nine technical doc items (#183). The threat model's WAF false positive row said "no false positive tuning has been done yet", but two exclusions, applied to the chat body only, had been added two days earlier when the WAF managed rule sets were written into Bicep. We listed them in the threat model and left its rating at "partial mitigation". The fault domain table was missing the Container Apps environment and Cosmos DB. Neither has zone redundancy, and the Cosmos account is shared with the Foundry agent thread storage. Two cost baselines had been mixed, and only one was kept. The README got a reading order for reviewers. Four new doc tests read source values from Bicep or other docs and compare, and each was first seen failing on the unfixed docs. The review caught one more thing: `git add docs` had swept an untracked deck file into the commit, and it was removed before the push.

Bundle 4 was eight business doc items (#184). Before any real application there is now a stage 0 that uses synthetic applications only. The expansion gate no longer uses the real loss rate, which cannot be seen within six months. Instead it compares 30+ day delinquency in month 3 with the existing portfolio at the same age, and it must be no more than 1.5×. Some numbers stayed the same as the deck and only their labels changed. Multiplying the "900 paths" formula as written gives 972, so the condition "stable uses 0 days only" was added to six docs. The final review found one ops doc still missing it, because the new test did not read subfolders of `docs/`. The test was widened as well.

## Three deferred items, and SRE Agent's cap

The three items deferred in stage 1 were fixed in #185. A redundant except in the policy app was removed. `alert-rules-integrity` went into the SRE Agent daily check prompt, along with a test that every alert in the alert definitions appears in the prompt. The status label now follows the reason: expired, purpose ended, or no consent (revocation and unknown stay "revoked"). The code review found that the customer screen also told expired applications they had ended "because consent was revoked", and that was fixed too. After the 14:47 deploy, the application we had expired overnight showed "expired" in its detail, history and list. The two that customers had revoked themselves still showed "revoked".

The prompt did not go in. [Azure SRE Agent](https://learn.microsoft.com/azure/sre-agent/overview) is an operations agent that investigates alerts and runs scheduled checks, and its usage is counted in [AAU (Azure Agent Units)](https://learn.microsoft.com/azure/sre-agent/billing). Our monthly cap was 500, and usage this month was 771.49. The service stopped the agent after the cap was passed but not right at it, so actual usage reached about 1.5× the cap. `ops sre up` failed with "stopped", and the start request was refused for being over the limit. At first we left it there and only recorded it (#186).

> Apply it to SRE Agent.

From 15:21 to 15:27 we did this: raised the cap to 900 for a moment, started the agent, and reapplied only the automation settings instead of a full `sre up`, because redeploying the Bicep could overwrite the cap with its default. Once the live prompt showed the new alert and all nine `ops sre check` items were OK, we stopped the agent and set the cap back to 500. The PATCH right after the stop returned `OperationConflict` and went through when sent again 30 seconds later (#187). The prompt is in, but the check will not actually run until next month's usage resets. Asked whether to delete the agent, I answered "Proceed" and kept it. That came with a note: once the always-on billing exemption ends on 2027-01-03, it costs about $292 a month even while stopped.

## What's left? Recounting the 403s

> What's left?

There was one thing we could do now. Twenty-four hours had passed since the old grants were removed at 07:37 the day before, so we could recount data plane 403s from worker identities. We counted the same four sources as the alert, and, unlike the alert, included Blob read 403s (#188).

| Target | Requests | 403 | Worker 403 |
|---|---|---|---|
| Cosmos | 41,985 | 0 | 0 |
| Key Vault | 157 | 0 | 0 |
| Blob | 351 | 0 | 0 |
| Foundry | 2,748 | 10 | 0 |

All ten Foundry 403s came from the Defender for Cloud AI protection identity. They had shown up daily since December 10 and have nothing to do with the permission split. Through 16:10, a window that included two deploys and a smoke run, worker 403s stayed at zero. Nothing signaled a missing grant in the matrix. Service Bus and Sandbox denials are outside this count.

## Three sellers, from application to week 26

> Test the main scenario cases and confirm they work. The loan application and the 28 weeks after too.

First, a correction: the post-loan replay is 26 weeks, not 28. It is fixed in code as `WEEKS = 26` ([`monitoring.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/monitoring.py)). From 16:59 to 17:08 we submitted three $3,000, 6-month applications on the live console at the same time, and all three went from submission to approval and loan creation. Submission to the officer queue took about 3\~4.5 minutes.

| Scenario | Result |
|---|---|
| Cash advance after the loan | Week 3: the approval basis (settlement reconciliation rate) broke, Medium alert, 6/6 repaid |
| Settlement hold | Week 3 Medium alert, week 7 held funds paid out, resolved in week 9, 6/6 repaid |
| Missed auto-debit | Installment 1 missed → collections agent proposal → all policy checks passed → sent automatically with the pre-approved script, later 6/6 repaid |

All nine Service Bus queues had 0 active and 0 in the DLQ. One thing stood out. For one week each of two sellers (weeks 7 and 4), the screen showed "Agent unavailable · rule stage": the rule stage handled the week instead of the early warning agent. At the same moments, APIM's early warning connection (150K tokens per minute) had returned 429 twice under its [token limit policy](https://learn.microsoft.com/azure/api-management/azure-openai-token-limit-policy). Running three replays at once had gone over the limit. The fallback path built earlier kept the alert stage, and nothing showed as a failure. Run one at a time, as in the demo, this is unlikely to happen, so no code changed and it was only recorded (#189). The App Gateway was stopped again at 17:10.

## Takeaway

Check a guardrail on the path where it closes. All nine items fixed this time behaved fine on the normal path: the password was set, the hash matched, consent was still valid. The question was which way the code fell when that assumption broke, and in a few places it fell open. The checks work the same way. An application with no manual lines to show could not test the manual check. Only one that should show lines could. A cap is a guardrail too. SRE Agent's cap stopped the agent, but not right at the line. Don't trust a cap as a single number. Know how far usage actually goes once it is crossed.
