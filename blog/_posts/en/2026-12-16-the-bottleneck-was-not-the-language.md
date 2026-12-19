---
layout: post
title: "The bottleneck wasn't the language"
date: 2026-12-16 09:00:00 +0900
lang: en
ref: day-43
days: "2026-12-16 – 2026-12-17"
permalink: /en/day-43/
summary: "A request to rewrite everything in Rust for performance and stability was split, against the current numbers, into three problems: model quota, opinion quality and overload resilience. Six candidate models were compared, fast and cheap ones included, but the gpt-6 family returned 400 on every chat-completions call. Even after a new Responses API route, no candidate cleared the bar, so the analysis model stayed as it was."
---
[The last entry](../day-42/) ended with the speaker notes rewritten as sentences to say, and with the locked deck file finally synced on the afternoon of the 16th. Around midnight that day I made a big request.

> /superpowers:brainstorming Analyze the whole source code and refactor it into Rust. A security review too, please.

## The security review first

A separate agent took the security review, and it found no exploitable vulnerabilities. Two weaknesses fell below the reporting bar.

- The login rate limit trusts the first `X-Forwarded-For` value, so changing the header gets around it. But the password is 20 random characters, so actually guessing it is hard.
- App Gateway passes the client's `X-Original-Host` through. But Entra checks the post-login return address against the registered list, so there's no way to abuse it.

The agent also stated its scope. It didn't read all 1,085 tracked files. It focused on the paths that could be attacked.

## Why Rust?

On the Rust part, it didn't start. It asked why first. I answered briefly.

> Performance and stability. Is it not possible to change?

The agent didn't say it was impossible. It showed the current numbers instead and split "performance and stability" into three problems.

| Problem | Current numbers | What actually moves it |
|---|---|---|
| Processing time | Latest 48 applications, p95 2.9 min. A run after raising the model quota went from 3.7 to 1.8 min | Model quota (TPM) |
| Agent step success (target 99%) | 98.97%. The one failure was an opinion that didn't pass review | Opinion quality |
| Overload resilience | [The retry added on December 9](../day-37/) was never measured under real overload. An invalidated run once fell to 59.8% | An overload test |

The language isn't in any of the three rows. Time goes into LLM calls, and failures come from the LLM and external calls. On top of that, the orchestrator ran on Python Durable Functions, there's no Durable SDK for Rust, and Azure SDKs like Service Bus were beta or missing in Rust. Porting the roughly 26,000 lines under `src` would have left all three numbers where they were. The agent offered three approaches, and I chose "fix the real causes".

> If needed, switching to the latest models served on Foundry is also possible.

That produced a design combining an analysis-model swap with an overload test. The candidates started as three top-tier models, and I added one more thing.

> Shouldn't we also compare fast and cheap models? Something like luna or MAI.

That made six candidates. Each evaluation run pairs a large and a small model: round 1 gpt-6.2-sol with gpt-6-luna, round 2 gpt-6.2-astra with gpt-6.1-terra, and round 3 gpt-6.3-astra with MAI-Thinking-1. gpt-6-luna costs $0.10 input and $0.50 output per million tokens, one fortieth of the current analysis model, gpt-5.6-sol ($4/$20).

The agent also proposed an order for picking. First a candidate has to pass on quality (review pass rate at least the current one, grounding 100%), safety metrics and GA status. Among those, the fastest wins, and then the cheapest. A model that's cheap but below the bar adds review rejections and ends up less stable. MAI-Thinking-1 is in Preview, so it was compare-only. The budget cap was $80 with about $55 expected, and I said yes.

## All six candidates, 400

On the morning of the 17th the tools went in first (#128): evaluation options to pick candidate models, a comparison report that never treats a missing value as 0, and an overload scenario that lowers the analyst gateway TPM to a tenth (25,000), pushes in 24 applications, and restores it at the end. The live check turned up a small bug. Reading the APIM policy returned XML with a BOM, and `az` died with an encoding error printing it to the Korean-locale console. It now asks for JSON instead (#129).

Somewhere in there the agent started answering in English, so I sent one line.

> Please always answer in Korean.

The result of the three evaluation rounds fit on one line: all six candidates "incompatible". The gpt-6 family returned HTTP 400 on every analysis-agent call. The route through the gateway was chat completions, and that route doesn't accept a request that combines function tools with reasoning. It said to use `/v1/responses`. MAI-Thinking-1 returned 200s but produced no assessment for any of the 17 cases, and later got a "not supported" 400 on the Responses route too.

## A second route, and measuring again

The agent added a Responses API route (`POST /openai/v1/responses`) and one more Foundry connection to APIM, and sent only the gpt-6 family that way. It ran a probe inside the VNet first. The same request got 400 on the old route and 200 on the new one for gpt-6.2-sol, gpt-6-luna and gpt-5.6-sol alike.

The first re-evaluation hit the one-hour limit and didn't finish. When I asked why it took so long, the answer was that evaluation runs calls one at a time, in order. Even the baseline run spent 46 of its 47 minutes waiting on model responses. The limit went up to 7,200 seconds, and the rerun finished at $6.35.

| Candidate | Review pass rate | Cost per case | Verdict |
|---|---|---|---|
| gpt-6.2-sol (large slot) | 0.4375 | $0.272 | Below quality, over the cost cap |
| gpt-6-luna (small slot) | 0.9412 | $0.0103 | Round-1 grounding 0.8235, below the 1.0 bar |

gpt-6-luna was the interesting one. Its review pass rate matched the current large model's December 2 record (94.1%), at a much lower cost. But its first-round opinions weren't 100% grounded, and that's a bar this system doesn't bend. I decided not to swap. The analysis model stays gpt-5.6-sol (#130). The other three candidates were not re-measured on the Responses route.

I chose to skip the overload test. So the December 9 retry path is still unmeasured under real overload, and the docs say so (#131). This phase cost about $9.4, of which $3.0 is an estimate for the run that didn't finish.

## Takeaway

"Performance and stability" is a symptom, not a solution. Because the agent asked why instead of starting on a language change, the current numbers could be read as three separate things, time, failures and overload, and the language wasn't in any of them. The model comparison worked the same way. Before choosing a bigger or cheaper model, check that it accepts the shape of your calls at all, and a fast, cheap model that misses the grounding bar costs you stability. And "don't change anything" is still a result, if you measured your way to it.
