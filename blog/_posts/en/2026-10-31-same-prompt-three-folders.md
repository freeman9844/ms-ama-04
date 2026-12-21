---
layout: post
title: "How many model calls does this spec make?"
date: 2026-10-31 09:00:00 +0900
lang: en
ref: day-05
days: "2026-10-31"
permalink: /en/day-05/
summary: "I sent the same brainstorming request to three fresh folders, and each one asked different questions. In the one that became the project, a single question about how many model calls the spec makes changed part of the design while it was still cheap to change."
---
In [the last entry](../day-04/) I used the agent as a research partner on Attempt 2. This time I went back to building, and the records show I started three times on the same day. The three workspaces got the same request and came back with different design questions. The yardstick I ended up using wasn't how detailed each document was, but how many model calls one application would make. Working out that unit in the spec exposed a design choice while it was still cheap to change.

## Same goal, three starting points

The goal hadn't changed: understand the assignment and get a working demo on real Azure. At 10:03 a.m. a new folder got its first commit and a brainstorming request. I'll call it Attempt 3. Attempt 4 started the same way at 10:18–10:19 a.m., and a third folder at 1:06–1:07 p.m. From here on, this blog calls that third folder the main attempt.

The records don't say why I opened three folders, or why the third one became the project, so I won't guess. But the same words went into all three, which makes them easy to compare.

By midnight the three folders held 86 commits between them: 26 in Attempt 3, 4 in Attempt 4 and 56 in the main attempt. The log also shows 37 tool failures across the day.

## Same words, different questions

The request, translated:

> "/superpowers:brainstorming [assignment files] This is a capstone project assignment. I need to build a demo of these requirements on real Azure. Please understand the assignment and summarize the core requirements."

Attempt 4's copy asked for a "detailed" summary; otherwise the text was the same. The replies were not.

**Attempt 3** handed the reading of the assignment files to a research subagent and saved the result as a report. I attached a separate demo design document and asked it to fold that in. Then I told it: "This is for building a demo, so I'll be adding some assumptions. You don't need to worry too much about the legal side." After a long run of approval forms, it stopped at 11:47 a.m. with my answer "document review only for now."

**Attempt 4** asked four multiple-choice questions in about a minute: how deep the demo should go, which country to assume, which agent stack, and how much time I had. Then it walked me through a four-part design. My replies were "yes," six times. The spec was committed at 10:29 a.m., and a 19-task implementation plan at 11:17 a.m. At 11:37 a.m. I asked one real question: the plan pinned everything to Korea Central with an "Allowed locations" policy, so would a Global Standard model deployment be allowed? The agent said that policy alone wouldn't block it, called it a residency violation, and added a custom policy that denies non-regional model SKUs.

**The main attempt** asked six questions, including what the repository was for, how polished the credit officer's screen should be, and what cost and security level to aim for. After I picked an orchestration approach, it presented the design in five sections, asking for approval after each. I added feedback twice. On section 1: "Please strengthen the LLM's role in Underwriting and Early-Warning." On section 3: "With only regional deployments in Korea, models are hard to use, so we need to use Global Standard."

So the same day holds two opposite answers on the same topic. Attempt 4's plan blocked Global Standard at 11:43 a.m.; at 1:33 p.m. I told the main attempt it needed Global Standard. The records don't show how I got from one to the other.

## Where each folder got stuck

**Sending the request a second time.** At 1:03 p.m. I pasted the brainstorming request into Attempt 4 again. The agent didn't start over: "This assignment is already done through a design spec and an implementation plan. Rather than brainstorming again from scratch, I'll just re-summarize the core requirements you asked for, based on the original text." Four minutes later the same words went into the new folder. Attempt 4's records for the day stop after that reply. The agent reads the folder's history, so a "fresh start" in an old folder isn't fresh.

**A spec I didn't approve.** At 1:58 p.m. the main attempt committed a Korean spec and asked for approval. I didn't approve it. When it asked what to change, I quoted section 3.2 back to it. It said free-text bank transaction descriptions would be sorted into categories like sales, tax and payroll, with "bulk processing handled by a mini-class model." My question:

> "Then doesn't that mean there has to be one LLM call for every bank transaction?"

**The first real Azure bill.** The infrastructure plan ended with task T10, the real deployment. The agent flagged that Service Bus Premium alone was about $677 a month, and I chose "docs only." Then I asked, "Are there next steps after the real deployment?" A minute later I wrote, "Go ahead with the deployment." The records don't say what changed my mind in that minute. The deploy then hit three problems: a reserved word in a model deployment name, a private endpoint created too early, and a smoke check using the old Assistants API, which failed on the new Foundry project. A tenant policy also forced public access off for Key Vault, Cosmos DB and Storage.

**Attempt 3's reviews kept finding things.** In the evening Attempt 3 ran nine tasks, each sent to a fresh implementer subagent and then to an independent reviewer. Seven of the nine came back "NEEDS_FIXES" on the first review. One example: a cash buffer of exactly 30 days was judged *below* the 30-day threshold, because a rounded decimal division left it at 29.999….

## One question, separate approvals, and a review loop

**For the spec, one question was enough.** The agent proposed a tiered pipeline: rules first, then removing duplicates, then a batched LLM call, then a cache. I added: "For this kind of thing, a model like Microsoft-Decision-1 seems like a good option (cheap and fast)." The updated spec reads rules → deduplication → Microsoft-Decision-1 → mini LLM fallback → cache. It also gained metrics such as call count and cache hit rate, and a risk note that Korean classification quality was not yet verified. I approved at 2:07 p.m. I think that one question was among the most useful things I typed that day.

The reason shows up once you count. Six months of daily transactions means thousands per application, and a model call for each hits the per-deployment tokens-per-minute (TPM) limit before cost even becomes the issue ([quotas and limits](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/quotas-limits)). Condensed, the change to section 3.2 of the [spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-10-31-agentic-cashflow-lending-design.md) committed that day reads:

```text
Before: bulk processing is handled by a mini-class model
After:  no LLM call per transaction
 1. Rules: transaction type codes, known counterparties (tax office, social insurance,
    card/PG settlements, loan repayments to financial institutions)
 2. Normalize and dedupe: thousands of transactions, a few hundred unique descriptions
 3. Decision-1: one fixed choice per unique description, per-choice probabilities, may abstain
 4. Only low-confidence or abstained items go to a mini LLM; still unsure -> "unclassified" to the analyst
 5. Cache: descriptions containing pseudonym tokens are not cached
```

**For research, the agent fanned out.** After P1, the local domain core, was merged, I said "please proceed." The agent split its infrastructure research into five parallel threads (Foundry private networking, model availability in Korea Central, Container Apps, Durable Functions, and Content Safety plus pricing), then added a sixth on Data Zones. Meanwhile it asked me to make two decisions. The research turned up an Asia-Pacific Data Zone that had reached general availability on July 9, 2026, which contradicted a line in our own spec. The agent proposed switching the default to it; I answered "global." Later it found that my chosen networking option would cut the orchestrator off from the internal services, and proposed two Container Apps environments. I agreed.

Data Zone Standard processes requests only within a defined group of regions ([deployment types](https://learn.microsoft.com/en-us/azure/ai-foundry/foundry-models/concepts/deployment-types)). Per the note added to the spec that day, the Asia-Pacific zone covered Korea Central, Japan East, Australia East, Southeast Asia and South India, so it still didn't meet "processing stays in-country," and the gpt-5.4 quota was 100K TPM against 250K for Global Standard. So Global Standard stayed, with the deployment SKU pulled out into a Bicep parameter. And because a Container Apps environment is either internal (visible only inside the VNet) or external ([networking](https://learn.microsoft.com/en-us/azure/container-apps/networking)), the [P2 infrastructure plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-10-31-p2-azure-infra.md) put the Policy Engine, mock API and smoke job in an internal one and only the analyst console in an external one.

**For cost, approvals stayed separate.** I approved the infrastructure plan with "stop before T10," picked "docs only" when T10 came up, and only then said to deploy. The agent fixed the three deploy problems. It wrote the tenant policy into the README instead of working around it. Provisioning took 7.6 minutes and all 21 in-network smoke checks passed. Then it asked me what to do about Service Bus Premium, now running at about $22 a day. I chose to pause it.

**For Attempt 3, the loop did its job.** Each fix went to a reviewer who checked only that fix, with up to five rounds allowed. Three times an implementer stopped with "NEEDS_CONTEXT" rather than guess. One of those became a question for me, about what happens when a customer consents again after consent expires. I picked the recommended option. At 11:56 p.m. the last task was on its second fix round. The main attempt worked differently: the agent recommended "native" execution for P1 (doing the work itself, then one whole-branch review). The plan called for 95 tests. A "with fixes" verdict and two fixes later, 100 passed, and it merged by 2:56 p.m.

The folders weren't fully separate, either. At 4:33 p.m. I asked Attempt 3 to update its spec using the main attempt's spec, adding, "I especially like the agent design part in section 3." The file wasn't in Attempt 3's folder, so the agent asked me for the full path instead of guessing.

By 9:20 p.m. the main attempt's real Azure smoke test passed 24 of 24, and one application went from submission to "approved" in 52 seconds.

## What the deploy records kept

**Three snags.** First, ARM rejects resource names containing "Microsoft" as a reserved word (`ContainsReservedWord`), so the model deployment name dropped it. Second, right after a model deployment the Foundry account is still `Accepted`, so a concurrent [Private Endpoint](https://learn.microsoft.com/en-us/azure/private-link/private-endpoint-overview) request failed with `AccountProvisioningStateInvalid`; the order was fixed. Third, the classic Assistants API (`/assistants`, `/threads/runs`) failed on the new Foundry project with `invalid_engine_error: Failed to resolve model info`, so the smoke check moved to prompt agents and the [Responses API](https://learn.microsoft.com/en-us/azure/ai-foundry/openai/how-to/responses) (`POST {project}/openai/v1/responses` with `agent_reference`). Because of the tenant policy mentioned above, touching data from my machine returned 403, so data operations ran in a job inside the VNet.

**A monthly cost table** (rough figures as committed):

| Item | Monthly | Note |
| --- | --- | --- |
| Service Bus Premium, 1 MU | ~$677 | pause when idle (delete and restore) |
| AI Search Basic, ACR Premium | ~$74, ~$50 | |
| ~17 Private Endpoints | ~$125 | ~$7.3 each |
| App Gateway WAF v2 | ~$365 | documented only, not built |

Service Bus Premium alone cost more than the rest combined. And `azd provision`, first estimated at 45–60 minutes, took 7.6 minutes for the successful run (about 28 minutes in total including two early failures).

Looking back, the same prompt didn't produce the same project three times. The questions differed, my answers differed, and the folder's history mattered. I think what helped the main attempt most wasn't the prompt. It was reading what the agent wrote and asking a plain question about it.

## Takeaway

Read the spec before you approve it. One plain question, like "how many model calls does this make?", is cheaper than a redesign later.
