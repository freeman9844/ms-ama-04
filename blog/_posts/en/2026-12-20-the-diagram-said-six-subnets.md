---
layout: post
title: "The diagram still said six subnets"
date: 2026-12-20 09:00:00 +0900
lang: en
ref: day-46
days: "2026-12-20 – 2026-12-21"
permalink: /en/day-46/
summary: "Three rounds of whole-repository review became PRs #141–#151: one identity per worker role with Service Bus rights limited to its own queues, login CSRF protection, a fix so a late worker can't overwrite a recorded result, and a fixed-cost method that moves usage-proportional meters into a per-application add-on. Five open PRs were trial-merged against main one at a time. A docs-and-decks sync found the architecture diagram still showing a subnet deleted that afternoon. Last, a dependency update was redeployed live and the App Gateway was stopped again between demos."
---
[The last entry](../day-45/) ended with three representative sellers going down the real path after Durable Functions was deleted, and the README updated to the new structure just before midnight. The structure had changed. The next two days went to checking whether everything around it had kept up.

On the 20th I asked the same kind of question three times.

> Check whether there's anything to improve overall.

> Review the repository piece by piece and analyze what could be improved.

> Analyze everything again and review what could be improved.

Each round came back as a list of findings, I said "go ahead", and the list became PRs. By evening that was #141 through #151.

## Round one: one identity per role

Until then, all five workers and the one-minute job shared a single user-assigned managed identity. A [managed identity](https://learn.microsoft.com/entra/identity/managed-identities-azure-resources/overview) is an identity Azure manages for an app, so the code never holds a password or key. Sharing one is convenient, but it means every worker can do what any worker can do. A worker that only needed one queue could still read or send on all of them.

#142 split it into six: one for each worker role, plus one for the wake job. Service Bus permissions also moved from the whole namespace down to the queues, topics and subscriptions each role actually uses ([Service Bus RBAC](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-managed-service-identity) can be assigned at entity scope). The grants live in [`infra/modules/servicebus.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/servicebus.bicep).

The deploy started at 15:04, with 8 minutes 50 seconds of provisioning. After it, the live system had 30 queue-scope grants (9 Receiver, 21 Sender) and 9 topic- or subscription-scope grants (2 Receiver, 7 Sender). The old shared identity was deleted only after checking that no app or job still used it: 9 Azure role assignments, 1 Cosmos SQL role assignment, then the identity itself. That left 14 user-assigned managed identities. At namespace scope only 4 Senders and the autoscaler's Owner remained. Smoke passed before and after the cleanup.

The same PR made workers continue the sender's trace from each message. One hour after the deploy, all 33 `ServiceBus.process` spans in App Insights had a parent, and for 26 of them the parent was found as another worker's send span. The other 7 probably came from paths whose send side isn't instrumented, like the smoke job. That's a guess, and it went into the record as one. A single trace ran across 8 roles: four worker types, the mock API, the policy engine, APIM and Foundry ([how Service Bus tracing works](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-end-to-end-tracing)).

The summary came back in English, so for the third time in this part I sent:

> Please always answer in Korean.

Then:

> So is all the work done?

All the work it had agreed to do was done, but it listed two optional items. The diagram text still said 9 managed identities, and trace propagation had only been checked in code and tests, not live. I said yes to both, and #144 fixed the diagram box to "×14". The trace check above is what that live run turned up.

## Round two: the login door, and three tries to deploy

The second round split its findings into groups. #145 took docs and code robustness: an agent-step message whose `step` isn't a string is now rejected as an invalid message (and dead-lettered) instead of raising a TypeError, macro-F1 now counts predicted labels that aren't in the answer key, and `ops/jobs.py` checks a run name's format before putting it into KQL. Local tests: 4,244 passed, 183 skipped.

#146 took infrastructure, the console and cleanup.

- Login CSRF: a double-submit cookie plus a form token ([OWASP's write-up](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) of the pattern), and logout became `POST` only.
- Caps on console queries: the home status query at 5,000 rows (showing "latest N" when capped), and per-applicant lists at 100.
- The App Gateway now overwrites `X-Forwarded-For` with the client address. That closes the weakness [the security review found four days earlier](../day-43/), where changing the header got around the login rate limit.
- The App Gateway's Key Vault access was narrowed from the whole vault to the one certificate secret it needs.
- The empty Functions subnet and its NSG were removed from Bicep.

The deploy took three tries. The first failed at the ACR login with an IP denial, because the firewall change hadn't propagated yet. The second built the images, but provisioning failed with APIM `ServiceLocked`: removing the subnet meant a VNet update, and APIM was still mid-transition from it. The third, after APIM was back to `Succeeded`, went through at 17:34. Then came a live check from the operator IP: a `POST /login` without the token got 403, and `GET /logout` got 405. The vault-scope assignment was deleted only after confirming the new secret-scope one existed.

## Round three: who records the result

The third round found a race. An agent step that runs past 30 minutes can be handed to a replacement worker. If the original worker finished late anyway, it overwrote the result the replacement had already recorded. #148 made the late worker resend the recorded result instead of writing its own ([`agent_steps.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/orchestrator/journey/agent_steps.py)). The test that reproduces it failed before the fix. The same PR made mock API errors keep only `HTTP <status>`, not the response body, so no upstream text gets stored in Cosmos. It also deleted unreferenced artifacts: two demo videos (105 MB), diagram versions 1 to 3, and an old deck.

One finding was left alone on purpose. The review suggested allowing only 200 on the App Gateway health probe. But in Entra mode, Easy Auth answers `/healthz` with a 302, so a 200-only probe would mark the console unhealthy. The deploy passed smoke at 19:35.

## Fixed cost that wasn't fixed

What remained was re-measuring cost after the cutover. `ops metrics` used to treat everything except model calls as fixed monthly cost. But two meters in there scale with model calls: Content Safety text records and Defender for AI tokens. On the 19th, the load-test day, those two came to $54.70, more than the same day's model bill of $31.23. Left in fixed cost, one busy day would inflate a 7-day window's fixed cost by about $234 a month.

#150 grouped Cost Management by meter ([cost analysis](https://learn.microsoft.com/azure/cost-management-billing/costs/quick-acm-cost-analysis)) and moved them into a per-application "AI add-on", a ratio to model cost ([`src/ops/costs.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/costs.py), [cost model](https://github.com/freeman9844/ms-ama-04/blob/main/docs/cost-model.md)).

```
cost per app = AI per app + AI add-on per app + (fixed per month ÷ apps per month)
             = $0.2430   + $0.2430 × 1.5733  + ($1,206.97 ÷ 1,000)
             ≈ $1.83     (old definition: $1,253.15 fixed → $1.50)
```

Fixed cost went down and cost per application went up. That's not a regression, it's the old method hiding volume-sensitive cost inside a flat number. The window (December 11 to 17) is from before the cutover, though. After the cutover, Functions billing showed $0 (it had been $2.68 a day before the cutover), and idle cost is estimated at about $1,150 a month, but that's a calculation. A formal 7-day measurement can only happen after the 27th.

Between demos, the App Gateway was stopped. The console URL stops working, and `ops smoke` starts it again. The decks weren't touched this time: the December 9 figure ($1.48) appeared consistently on 8 slides, and changing only some of them would make them disagree with each other.

## Trial-merging five PRs

That night I asked:

> Check the PRs and whether they can be merged without conflicts.

Five were open. Instead of judging each against the main it was opened from, the agent checked each one against the current main, with the tests.

| PR | What happened |
|---|---|
| #134 Actions version bump | No conflict, CI passed, merged |
| #126 demo guide and English narration | No conflict, tests passed on the merged state, merged |
| #137 pip updates (PyYAML among them) | A test pinned PyYAML to a constant, so every bump broke CI. Changed the test, then merged |
| #133 pitch deck | Its test read an old deck that #148 had just deleted. Restored the file, then merged |
| #135 | An older version of #137, conflicting on a requirements file deleted with Functions. Closed |

#137 had a history. [A week earlier](../day-41/) the same test had broken the same way, and that entry's takeaway said to test the pins against each other rather than against a constant. But the fix then only moved the constant to the new version. This time the test itself changed ([`test_dockerfile.py`](https://github.com/freeman9844/ms-ama-04/blob/main/tests/console/test_dockerfile.py)):

```python
-    assert pin("requirements-console.txt") == pin("requirements-api.txt") == ["PyYAML==6.0.4"]
+    console = pin("requirements-console.txt")
+    assert len(console) == 1 and console == pin("requirements-api.txt")
```

Writing down a lesson and applying it are two different steps. CI on main came back green.

## Matching every document to the current version

> Review the repository and update the README, every document and every deck to the current version.

The agent split this across four parallel agents: the 40-slide deck, the pitch deck, the docs, and a scan for stale code. What they found:

- The architecture diagram said "6 subnets" and "NSGs ×6", but the live system and Bicep had 5. The diagram was drawn just after midnight on the 20th, when it was true. At 17:34 #146 removed the empty Functions subnet, and from then on the picture was wrong. It was fixed and rebuilt ([v6 spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/diagrams/architecture-v6-en-agents/amalend-architecture-agents-en.yaml)).
- The pitch deck's architecture image was replaced with the v6 diagram.
- The README and evidence index said the deck took "about 64 minutes". [The script](https://github.com/freeman9844/ms-ama-04/blob/main/docs/deck/capstone.script.md) says 64 min 02 s for the main part, 18 min 54 s of appendix, 82 min 56 s in all. The pitch deck's main part came to 49 min 48 s.
- The old deck restored a few hours earlier was deleted again. This time the pitch figure test reads the current cost, evidence and architecture docs, the latest load report and the script, so it no longer needs that file.

A regression test also went in ([`test_capstone_pitch.py`](https://github.com/freeman9844/ms-ama-04/blob/main/tests/docs/test_capstone_pitch.py)). The figure test checks that the deck agrees with the source docs. This one checks that the old numbers are gone from the main section.

```python
STALE_MAIN = ("$1.48", "$0.2804", "$1,195", "2.9분", "98.97%", "Durable", "Functions")

def test_main_has_no_pre_servicebus_values():
    main, _ = split(load()["slides"])
    hits = sorted({(s["id"], v) for s in main for t in surface(s) for v in STALE_MAIN if v in t})
    assert hits == []
```

The full suite passed with 4,325 tests, and #152 merged at 23:06. Old values kept as history, and the blog's dated entries, were left as they were.

## One more dependency, one more deploy

Just past midnight I asked if there was anything more to improve, and from the options I picked merging the new Dependabot PR and redeploying live. #153 (fastapi 0.168.2 and azure-cosmos 4.17.2) merged at 00:49 after CI.

The deploy window opened at 00:49, and five images went out in order: runtime (00:50), console (00:55), mock API (00:58), policy (01:00) and eval (01:02). Each ACR build took about 1 min 10 s to 1 min 25 s. Smoke passed, and as it does, it restarted the stopped App Gateway. At 01:20 the gateway was stopped again, and the record went in as #154 at 01:27 ([deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md)).

Two things were still left: the formal 7-day fixed-cost measurement after the 27th, since the current number comes from a window before the cutover, and a timed rehearsal, which doesn't exist yet.

## Takeaway

Documentation drift is a test you haven't written yet. The diagram was right when it was drawn. It went wrong that afternoon, when a change elsewhere deleted a subnet, and no test connected the two. So count from the live system, not from the picture, and when you find a stale value, add a check that fails if it comes back. The same goes for PRs: one that was fine against the main it was opened from can break against today's main, so merge it against the current main and run the tests before you call it mergeable. And a lesson written in a takeaway isn't applied until the code changes. The PyYAML test needed a second break to get there.
