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

TPM in the table means tokens per minute. Every agent model call goes through the APIM gateway, and the gateway caps each connection's tokens per minute with the [`llm-token-limit` policy](https://learn.microsoft.com/en-us/azure/api-management/llm-token-limit-policy) (250,000 for the analyst). Past the cap it returns 429, and the agent waits and calls again. When applications pile up, processing time is set by this cap and by model response time, not by how fast the code runs.

The language isn't in any of the three rows. Time goes into LLM calls, and failures come from the LLM and external calls. On top of that, the orchestrator ran on Python Durable Functions, there's no Durable SDK for Rust, and Azure SDKs like Service Bus were beta or missing in Rust. Porting the roughly 26,000 lines under `src` would have left all three numbers where they were. The agent offered three approaches, and I chose "fix the real causes".

> If needed, switching to the latest models served on Foundry is also possible.

That produced a design combining an analysis-model swap with an overload test. The candidates started as three top-tier models, and I added one more thing.

> Shouldn't we also compare fast and cheap models? Something like luna or MAI.

That made six candidates. Each evaluation run pairs a large and a small model: round 1 gpt-6.2-sol with gpt-6-luna, round 2 gpt-6.2-astra with gpt-6.1-terra, and round 3 gpt-6.3-astra with MAI-Thinking-1. gpt-6-luna costs $0.10 input and $0.50 output per million tokens, one fortieth of the current analysis model, gpt-5.6-sol ($4/$20).

The agent also proposed an order for picking. First a candidate has to pass on quality (review pass rate at least the current one, grounding 100%), safety metrics and GA status. Among those, the fastest wins, and then the cheapest. A model that's cheap but below the bar adds review rejections and ends up less stable. MAI-Thinking-1 is in Preview, so it was compare-only. The budget cap was $80 with about $55 expected, and I said yes.

## Lines drawn in the design up front

These decisions went into a [design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-17-model-upgrade-resilience-design.md) and an [implementation plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-12-17-model-upgrade-resilience.md). The design has a separate "anti-goals" section: things that count as failure even if they technically work. Loosening the review bar to raise the success rate, a swap that worsens safety metrics, claiming an improvement that wasn't measured, and leaving the TPM cap unrestored after the overload test.

The swap caps were pinned as numbers too. Even a candidate that clears the quality gate must cost at most 2x the baseline and be at most 1.5x slower. Prices came from the Azure Retail Prices API (USD per million tokens).

| Model | Input | Output |
|---|---|---|
| gpt-5.6-sol (baseline) | 4 | 20 |
| gpt-6.2-sol | 2 | 10 |
| gpt-6.2-astra | 8 | 40 |
| gpt-6.1-terra | 1 | 5 |
| gpt-6-luna | 0.10 | 0.50 |
| MAI-Thinking-1 (Preview) | 2 | 8 |

No price could be found for gpt-6.3-astra. All evaluation deployments were created at capacity 250.

## All six candidates, 400

On the morning of the 17th the tools went in first (#128): evaluation options to pick candidate models, a comparison report that never treats a missing value as 0, and an overload scenario that lowers the analyst gateway TPM to a tenth (25,000), pushes in 24 applications, and restores it at the end. The live check turned up a small bug. Reading the APIM policy returned XML with a BOM, and `az` died with an encoding error printing it to the Korean-locale console. It now asks for JSON instead (#129).

```python
# Before: BOM-prefixed XML comes back and az dies on the cp949 console
az(["az", "rest", "--method", "get", "--url", url, "--url-parameters", "format=rawxml"])
# After: get JSON and read properties.value (the policy XML) and format
raw = az(["az", "rest", "--method", "get", "--url", url, "--headers", "Accept=application/json"])
props = json.loads(raw)["properties"]
return props["format"], props["value"]
```

[`src/ops/overload.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/overload.py) reads the policy back after writing it and checks that the TPM value is what it expected. Failing to restore the cap was one of the anti-goals, after all.

Somewhere in there the agent started answering in English, so I sent one line.

> Please always answer in Korean.

The result of the three evaluation rounds fit on one line: all six candidates "incompatible". The gpt-6 family returned HTTP 400 on every analysis-agent call. The route through the gateway was chat completions, and that route doesn't accept a request that combines function tools with reasoning. It said to use `/v1/responses`. MAI-Thinking-1 returned 200s but produced no assessment for any of the 17 cases, and later got a "not supported" 400 on the Responses route too.

Chat completions is the older API: send a list of messages, get one answer back. The [Responses API](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/responses) came later and handles tool calls and reasoning state in one flow. If a new model family won't take the old route, changing the model name alone can't swap it in. A 400 burns no tokens, so the three chat-route rounds cost $0 in model usage. It was the same wall gpt-6.1-sol hit on that route [in early November](../day-11/).

## A second route, and measuring again

The agent added a Responses API route (`POST /openai/v1/responses`) and one more Foundry connection to APIM, and sent only the gpt-6 family that way. It ran a probe inside the VNet first. The same request got 400 on the old route and 200 on the new one for gpt-6.2-sol, gpt-6-luna and gpt-5.6-sol alike.

Routing is decided in [`src/agents/gateway.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/gateway.py). The new connection name is used only when both the agent and the model are on the list.

```python
RESPONSES_CONNECTIONS = {"underwriting-analyst": "gw-analyst-v1"}
RESPONSES_MODELS = frozenset({"gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.3-astra", "gpt-6.1-terra", "gpt-6-luna"})

if model in RESPONSES_MODELS and agent in RESPONSES_CONNECTIONS:
    return f"{RESPONSES_CONNECTIONS[agent]}/{model}"
```

The APIM operation went into [`apim.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/apim.bicep). The new connection uses the same APIM subscription key as the existing analyst connection, so the two share one TPM cap. The production model, gpt-5.6-sol, isn't on the list, so production calls take the old route as before.

The first re-evaluation hit the one-hour limit and didn't finish. When I asked why it took so long, the answer was that evaluation runs calls one at a time, in order. Even the baseline run spent 46 of its 47 minutes waiting on model responses. The limit went up to 7,200 seconds, and the rerun finished at $6.35. The running Job got it right away with `az containerapp job update --replica-timeout 7200`.

| Candidate | Review pass rate | Cost per case | Verdict |
|---|---|---|---|
| gpt-6.2-sol (large slot) | 0.4375 | $0.272 | Below quality, over the cost cap |
| gpt-6-luna (small slot) | 0.9412 | $0.0103 | Round-1 grounding 0.8235, below the 1.0 bar |

gpt-6-luna was the interesting one. Its review pass rate matched the current large model's December 2 record (94.1%), at a much lower cost. But its first-round opinions weren't 100% grounded, and that's a bar this system doesn't bend. I decided not to swap. The analysis model stays gpt-5.6-sol (#130). The other three candidates were not re-measured on the Responses route.

I chose to skip the overload test. So the December 9 retry path is still unmeasured under real overload, and the docs say so (#131). This phase cost about $9.4, of which $3.0 is an estimate for the run that didn't finish.

The new route wasn't removed. `gw-analyst-v1` and the `responses` operation are used only by the gpt-6 family, so they don't touch the production path, and the steps to remove them are in the [deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md). That includes the note that Bicep doesn't delete a Foundry connection it already created, so the connection has to be deleted separately.

## Takeaway

"Performance and stability" is a symptom, not a solution. Because the agent asked why instead of starting on a language change, the current numbers could be read as three separate things, time, failures and overload, and the language wasn't in any of them. The model comparison worked the same way. Before choosing a bigger or cheaper model, check that it accepts the shape of your calls at all, and a fast, cheap model that misses the grounding bar costs you stability. And "don't change anything" is still a result, if you measured your way to it.
