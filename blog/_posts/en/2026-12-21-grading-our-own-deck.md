---
layout: post
title: "Grading our own deck against the rubric"
date: 2026-12-21 09:00:00 +0900
lang: en
ref: day-47
days: "2026-12-21 – 2026-12-22"
permalink: /en/day-47/
summary: "All 45 blog episodes were enriched and the subnet-diagram story was added as a new one, and a runtime exception alert turned out to be a single transient connection delay counted three times by SDK retries. The core docs, threat model, ADRs and runbooks were brought to the December 21 state, the white paper went to v1.5, and its README entry was renamed White paper. Grading the pitch deck against Section A (technical excellence) of the rubric filled the gaps, mostly in the appendix, so six technical slides moved into the main section. Checking those slides against their source docs found a Cosmos DB row in the architecture doc that had been wrong since it was first written."
---
[The diagram episode](../day-46/) ended with three rounds of repository review turned into PRs #141–#151, a docs-and-decks sync that found the architecture diagram still showing a subnet deleted that afternoon, and a Dependabot update redeployed live with the App Gateway stopped again afterwards. The next two days were almost all about prose and slides, not code. Wrong numbers kept turning up anyway.

## Rereading 45 episodes

> Enrich each of the blog articles a bit more. And update them to the current state.

The first question was what "the current state" should mean. Slipping what I know today into an old entry would stop it being a record of its date. So the existing entries only got what was true at the time: background, code, tables, and Learn and repository links that were checked to open. Nothing learned later was written back into them. The current state went into one new episode, the subnet-diagram story, and into the episode count in the README and evidence index (45 → 46).

#155 touched 95 files and added 2,904 lines. Existing entries grew 47% on average. The site check and the sensitive-data scan passed, and so did 380 blog and docs tests.

Looking for sources while enriching turned up sentences that couldn't be backed up. The agent left the text as it was and listed them instead.

- [Day 35](../day-35/) says a deploy went through "on the third try". The deploy record says it failed once and succeeded on the retry.
- [Day 37](../day-37/) says "about 9 minutes worst case". That doesn't match the value computed from the spec.

Making the entries longer turned into checking them. Whether to fix those was left to me.

## An alert that had already cleared

In the afternoon an Azure Monitor notification arrived. It was a Sev2 alert that fires when the workers and the wake job, which runs every minute, log three or more exceptions in an hour. By the time it arrived it was already Resolved.

> A warning like the one below came in. Please analyze it.

> Set things up so I can test the console.

A [log search alert](https://learn.microsoft.com/azure/azure-monitor/alerts/alerts-types) runs a KQL query on a schedule (here every 15 minutes) and fires when the result crosses a threshold. The cause was a Cosmos DB account lookup the wake job made as it started at 12:13 KST. The connection timed out (3 seconds) three times within a few seconds, and the SDK retried and recovered. Cosmos and Key Vault calls were normal afterwards, and it was the only such event in 24 hours.

Why it fired was the more interesting part. The Azure SDK logs an exception on every retry, so one [transient fault](https://learn.microsoft.com/azure/architecture/best-practices/transient-faults), recovered by retries, filled the threshold of three exactly. Nothing had failed; the alert definition was counting retries. An improvement (ignore exceptions that recovered, or alert on job failures instead) was left as an option, and the triage steps went into the [troubleshooting runbook](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/troubleshooting.md) as a new section. The key query checks whether failures sit only in the alert's bucket and drop to zero after it:

```kusto
AppDependencies
| where TimeGenerated between (datetime(<alert time>) - 1h .. datetime(<alert time>) + 30m)
| where AppRoleName == "<wake job>" and Target contains "documents.azure.com"
| summarize calls = count(), failed = countif(Success == false) by bin(TimeGenerated, 5m)
```

This time the 5-minute bucket holding the alert time had 6 failures and the buckets after it had 0. The query was run live before it went into the runbook, and that run caught a syntax error, which was fixed.

For the console, the stopped App Gateway was started. The WAF IP rule was off for this period, so the demo password is the gate. From then until that night, every one of the agent's answers ended with the same line: the App Gateway is still running and costing money, so tell me when testing is done.

## Docs to December 21

> Please update docs/business-case.md, docs/architecture.md, docs/agents.md, docs/adr/README.md, docs/security/threat-model.md and docs/thought-leadership.md.

> Update the other documents too.

#156 put the changes of the previous two days (#142, #145, #146, #148, #150) into the six core documents and the ADRs. The [threat model](https://github.com/freeman9844/ms-ama-04/blob/main/docs/security/threat-model.md) gained five [STRIDE](https://learn.microsoft.com/azure/security/develop/threat-modeling-tool-threats) threats (S4, T4, T5, I6, D4), such as forging another role's messages with a stolen worker identity, a late worker overwriting a result, and KQL injection through the ops CLI. About 30 code line numbers cited as evidence had gone stale and were corrected.

What wasn't fixed stayed in the report too. The line the threat model cited as evidence for an expiry date now held nothing but `}`; that was out of scope and left alone. The transaction-classification macro-F1 figures (0.778 and 0.920) predate #145's change to how it's computed, and the report said a re-run would come out the same or lower.

The [white paper](https://github.com/freeman9844/ms-ama-04/blob/main/docs/thought-leadership.md) became v1.5. Per-role managed identities, trace propagation, protection against late workers and the AI add-on cost each went in under their principle, and one line was written plainly: Cosmos, Blob and Foundry permissions are the same across the six identities, so this is not data-plane separation.

#157 covered the other 27 files: the English white paper, limitations, the cost model, 6 runbooks, 11 ADRs and 7 demo docs. Writing the runbook exposed code that disagreed with it. When the console returned 403, the console gate in `ops smoke` said to run `window open` and then `window close`. But `window open` only sets the allowed IP when it's empty, so following that hint wouldn't clear the 403. The runbook said so, and about 20 minutes later #158 fixed the message in [`console_gate.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/console_gate.py):

```python
-               "`python -m ops window open`으로 갱신한 뒤 `window close` 하세요.")
+               "`python -m ops waf ip-filter on`으로 현재 IP로 갱신하거나, "
+               "`python -m ops waf ip-filter off`로 IP 규칙을 끄고 데모 비밀번호로 막으세요.")
```

The new hint says to update the rule to the current IP with `waf ip-filter on`, or turn the IP rule off with `waf ip-filter off` and rely on the demo password. The same PR brought four speaker notes in line with current operations (the App Gateway is stopped between demos, among other things), which moved the 40-slide deck's script estimate from 82 min 56 s to 83 min 02 s.

> Update the "thought leadership" entry in the README to White paper.

#159 renamed the README entry and also bumped the version on the same line, still v1.4, to v1.5. The evidence index still used the old name in four places. The request was about the README, so the agent left those and asked; I hadn't answered by the end of these two days.

## Grading with the rubric

> Check whether the deck reflects Section A — Technical Excellence of the rubric well.

Like [the day the speaker notes were rewritten](../day-42/), this was deck work, but with a different yardstick. Section A of the rubric looks at technical excellence through seven criteria, A1 to A7. The deck's tests already had a map of which slides back each criterion, so the gaps were where that map was thin. #160 filled six of them.

| Criterion | What was added |
|---|---|
| A1 architecture and scale | New appendix A19: scaling path, impact per failure domain, measured faults |
| A2 technology choices | Alternatives the ADRs considered and rejected, on appendix A7–A9 |
| A3 security and responsible AI | New appendix A18: status of 25 STRIDE and 9 AI threats, controls per legal clause, pilot gates |
| A5 operations and cost | SLO targets against measured values, trace and resilience patterns, on appendix A12 |
| A6 AI design and evaluation | Call p95 latency and failure types on slide 26 and A13 |
| A7 autonomy and orchestration | An autonomy level (L1–L4) column in the agent table on slide 11 |

The deck came to 57 slides (36 main, 21 appendix), with the main part estimated at 49 min 54 s, inside the 50-minute target.

## When the tech lives in the appendix

Looking at that table again, most of the new material had gone into the appendix. In the main section, only a column on slide 11 and some numbers on slide 26 changed. So I asked:

> Isn't too much of the technical content going to the appendix? Add technical slides to the presentation itself too.

An appendix opens only when someone asks. The person grading technical excellence sees the main section for those 50 minutes. #161 added six technical slides to act 4: network and keyless auth (25), orchestration flow (26), threat model and regulation (31), SLO and resilience (33), scale and failure domains (34), and technology choices and their costs (36). The main-section column of the rubric map now points at them.

Six more slides blow the time budget. The main target went up to 53 minutes, and sentences in other slides' notes that overlapped with the new slides were trimmed. That decision is now numbers in [the deck test](https://github.com/freeman9844/ms-ama-04/blob/main/tests/docs/test_capstone_pitch.py):

```python
-    assert 47 * 60 <= sec["main"] <= 50 * 60, sec
-    assert all(abs(sec[str(a)] - m * 60) <= 60 for a, m in {1: 8.5, 2: 5.5, 3: 15.5, 4: 12.5, 5: 8}.items()), sec
+    assert 50 * 60 <= sec["main"] <= 53 * 60, sec
+    assert all(abs(sec[str(a)] - m * 60) <= 60 for a, m in {1: 8.5, 2: 5, 3: 15, 4: 17, 5: 7.5}.items()), sec
```

Act 4 grew from 12.5 to 17 minutes, and the other acts each gave a little. The deck became 63 slides (42 main, 21 appendix), with the main part at 52 min 53 s. Rendered in PowerPoint, slides 26 and 33 looked like they had empty boxes, so they got the same centered alignment the appendix uses.

## Checking the new slides against their sources

> Please review and check it.

That request came just after midnight. Every number on the six new slides was checked against its source document: 9 private endpoints, 11 private DNS zones, 5 NSGs, 14 managed identities, 25 STRIDE and 9 AI threats, a 2.7-minute SLO, KEDA caps of 3 to 10, 3 policy-engine faults, 14 ADRs. All of them matched.

What was wrong was around the slides. #162 fixed five things. The summary table on slide 2 didn't reflect the new act 4. The evidence column on slide 24 and the evidence for "data leaves to a SaaS" on slide 35 pointed at old slide numbers (slide 23). The notes on slides 37 and 38 both said "now, the last part". Insert slides, and numbers and transitions shift.

The fifth was on the source side, not the deck. The new slide 34 listed the data scaling axis as "Cosmos serverless". The scaling table in [the architecture doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/architecture.md) said "Cosmos DB default RU". [`cosmos.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/cosmos.bicep) had used `EnableServerless` since October 31, so that row had been wrong from the day it was written, November 3. It had also survived #156 updating the same document to the December 21 state that morning. [Serverless](https://learn.microsoft.com/azure/cosmos-db/serverless) means you don't reserve throughput and pay for the request units (RUs) you use, so the scaling path isn't "raise RUs" but "switch to provisioned throughput".

```diff
-| 데이터 | Cosmos DB 기본 RU | 컨테이너별 RU 상향·자동 확장 |
+| 데이터 | Cosmos DB 서버리스(`infra/modules/cosmos.bicep`의 `EnableServerless`) | 프로비저닝 처리량(컨테이너별 RU·자동 확장)으로 전환 |
```

The rebuilt deck had 63 slides and a main section of 52 min 51 s, and the 319 docs tests passed. Two things were still open: my answer on renaming the white paper entry in the evidence index, and stopping the App Gateway again once console testing was done.

## Takeaway

A rubric shows its gaps when you grade with it, not when you write with it. But filling a gap and making it visible are different things. Put the evidence in the appendix and the rubric map is satisfied, while the main section the grader actually watches stays the same. And checking new slides against their sources doesn't only test the slides. Sometimes the slide is right and the source has been wrong for seven weeks. "Bring the docs up to date" naturally means fixing what changed; a line that was wrong from the start only shows up when you read it from a different angle.
