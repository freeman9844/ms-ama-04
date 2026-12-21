---
layout: post
title: "Questions in another session, checks in the one that built it"
date: 2026-11-08 09:00:00 +0900
lang: en
ref: day-12
days: "2026-11-08"
permalink: /en/day-12/
summary: "While the main attempt built all day, I opened a separate session just for help-me-understand questions. The builder stayed on its plan, but the Q&A answers weren't checks of the running system, so the important ones went back to the builder."
---
In [the last entry](../day-11/) I asked what something would cost each month before asking for it. The questions on this day were of a different kind: how does the system I'd built actually work? This time I opened a separate session in another window just for them. That let the building session spend most of the day on its plan instead of on my curiosity. But the Q&A session's explanations weren't observations of the deployed system, so the answers that mattered had to go back to the building session to be checked, or be turned into one clear request.

## A long day in the main attempt, and questions mixed into it

The main attempt had a long day. Just after midnight I approved a spec that started collections from a missed installment instead of an early-warning alert; by 9:31 a.m. seven of its tasks were committed with the full suite's 3,046 tests passing, and the agent then deployed and verified it on Azure. At 1 p.m. a question about using the marketplace settlement data turned into a [design](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-08-settlement-ledger-policy-v3-design.md) and a 14-task [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-08-settlement-ledger-policy-v3.md), run with subagents. The evening brought a model change and, at night, a chat panel for the loan officer.

The problem was that I didn't understand my own system well enough anymore. Around noon I started asking in the main session: how often does the detail page refresh, what does the "declared revenue vs. bank revenue mismatch" rule mean, which policy rules exist, what does gpt-5.4-mini do in the data-assembly agent. The answers were good, but they were mixed into a session that was also provisioning and deploying. At 12:35 p.m. the agent wrote that it was opening the operations window (about 5 minutes), and at 12:37 p.m. my next message was a question about a model's role.

## Opening a session just for questions

At 1:37 p.m. I opened a separate Q&A session, on purpose. The main attempt was finishing the settlement design; I approved it at 1:42 p.m., and the agent went off to write the plan. My first message to the new session was:

> "Please explain the current architecture."

Then I kept going. Between 1:37 and 4:23 p.m. I typed 27 messages into that session. All but one were questions; the exception asked it to save a note. A few of the answers:

- "Paused" Service Bus means the namespace is actually deleted, because [the Premium tier](https://learn.microsoft.com/azure/service-bus-messaging/service-bus-premium-messaging) bills for reserved messaging units rather than message volume, so it costs about $677 a month even when idle; the flows run through a storage queue instead.
- The mock data isn't random: each seller comes from a persona, an archetype and a seed.
- The early-warning agent and the collections agent never call each other. They meet through an alert document stored in Cosmos, because only the orchestrator is allowed to hand work between agents.
- Collections messages need no officer approval; only a rescheduling decision does.

I didn't plan an order. One answer raised the next question. I think that was the point: I could follow my curiosity for three hours while, from 2:20 p.m., the main attempt ran its 14-task plan, an implementer subagent and then a read-only reviewer for each task.

## A leaky wall, a wrong answer, and a session that missed the morning

**The wall leaked.** At 2:39–2:41 p.m. I typed three of the same questions into the main session: the precise roles of the two agents according to the assignment documents, what the officer should do about an early-warning alert, and what "rescheduling review" really means. I had asked the Q&A session exactly these at 2:14, 2:18 and 2:20 p.m. The main agent was mid-task; just before my question it had written "Three failures, all expected fixture values (tenor 12). Updating them." It answered me anyway, between commits. A few minutes later, two messages further on (one of them comes up below), I asked:

> "Is the deployment all done now?"

The answer was no: of the 14 tasks only T1 and T2 were committed, two small side requests I'd added mid-run were waiting for the final deploy task, and nothing was pushed. Why I repeated the questions in the main session, the records don't say.

**An answer had mistakes in it.** At 2:28 p.m. the Q&A session answered "how can I tell which rescheduling option fits this business?" with a tidy table of metrics. It also said you could compare the options just by changing the arguments of the balance-forecast function. At 2:31 p.m. I asked it to save that as a note, and it did, uncommitted. At 2:42 p.m. I pasted the same answer into the main session and asked:

> "Is there an issue with the content below?"

The main agent said the direction and most facts were right, then listed problems. "Just change the arguments" was an overstatement: the function subtracts one installment amount on every due date, so split repayments and refinancing can't be expressed without code changes. "All of these values already exist in the forecast, detectors and ledger" was wrong; two of them live elsewhere. And with a 28-day forecast the options can barely be compared at all. What I did with the saved note after that, the records don't show.

**The Q&A session didn't know what the builder had done that morning.** At 3:00 p.m. I asked why a replay alert said the investigation agent "couldn't be used," so the alert came from the detector alone (`agent_error`). The Q&A agent dug through the gateway logs and found 16 errors with status 429 on the early-warning connection between 10:18 and 10:23 a.m., all `OpenAITokenLimitExceeded`. The numbers weren't news to the main attempt. At 10:27 a.m., during the deploy check, the main agent had reported the same thing (16 of 78 calls throttled at 50K tokens per minute), and by 11:30 a.m. it had raised the limit to 150K. Two sessions, one system, and I was the only one who saw both.

One thing stayed unconfirmed: in the later morning runs, the deploy log says week 7 fell back with `agent_error` with no HTTP error or 429 at all. The error text was never checked; the log only guesses a tool-round limit or a schema mismatch.

## A job for each session, one line back to the plan, and questions turned into one request

**I used each session for what it was good at.** The Q&A session took the wide, cheap questions; when an answer mattered, I asked the main session, which had the day's context, to check it. That's how the forecast overstatement got caught.

**I sent the builder back to its plan with one line.** After its "no, not deployed yet" answer, I wrote:

> "Please proceed as planned."

A minute later it wrote "Now resuming SDD at T3," and the subagent run continued through T13, the final review and the deploy.

**I turned three questions into one request.** In the afternoon the Q&A session had told me three more things. The investigation used gpt-5.4, and the docs didn't state why that model was the default. Twelve rounds was a cap, not a target; it had been six and was doubled because six wasn't enough on the gateway path. And on the direct path the model packs several tool calls into one response. At 7:30 p.m. I sent the main session this:

> "Change the early-warning investigation agent's model to gpt-5.6-luna, and if a 429 comes back, retry up to 5 times (with exponential backoff). Also, when tools need to be called, batch them into one call where possible."

I think those afternoon answers are where this request came from, but the records don't link them directly. By 8:15 p.m. it was deployed: in a live run all five investigations finished on gpt-5.6-luna with zero 429s and zero fallbacks. The deploy log adds that week 7, the one with no 429, now raised a normal alert. There was one catch: because of quota, the gateway's limit had to drop from 150K to 75K tokens per minute. At 8:19 p.m. I wrote, "I've secured more gpt-5.6-luna quota. Check the quota, then raise it further." By 8:34 p.m. the deployment was at 240 (all 250 of the quota in use) and the gateway was back at 150K.

The day ended, a little ironically, with a Q&A feature: a chat on the officer's decision tab for plain-language questions about cash flow, policy results and the agent's opinion. The [design](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-08-officer-chat-design.md) was committed at 10:38 p.m. and the [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-08-officer-chat.md) at 11:03 p.m. By the design, anything not in the application snapshot gets the answer "not in the data". By 11:57 p.m. its six tasks had passed review, the final review's two findings were fixed and re-reviewed, and the deploy was next.

Looking back, splitting the questions out did two things. The builder spent most of the day on its plan instead of on my curiosity, and I think it let me ask "dumb" questions in bulk without worrying about what I was interrupting. But the split had a cost. The Q&A session could read the code and the logs, but it didn't know what the other session had done that day, so anything it said about what *happened* had to be checked against the session that did it.

## Postscript: the day's 429s in numbers

Here are the 429s each session saw, put on one line. The "gateway" is Azure API Management (APIM), sitting between the agents and the model deployments. Each agent connection has its own APIM subscription, and the [`llm-token-limit` policy](https://learn.microsoft.com/azure/api-management/llm-token-limit-policy) counts tokens per minute (TPM) for that subscription. A request over the limit gets a 429 from APIM before it ever reaches the model. Why we chose this setup is written down in [ADR-010](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-010-ai-gateway.md).

| When | Early-warning connection TPM | Result |
|---|---|---|
| Morning, 1st check | 50K | 16 of 78 calls got 429; week 12 fell back to the detector alone |
| 2nd check | 100K | one 429, 1-minute peak 85.9K |
| 3rd check | 150K (inside the 200K gpt-5.4 deployment) | zero 429s, 1-minute peak 103.8K |
| Evening, switch to luna | 75K (luna deployment at 150) | 43 calls, zero 429s (the earlier gpt-5.4 replay made 56) |
| Night, more quota | 150K (luna deployment at 240) | luna gateway limits sum to 222K ≤ 240K |

The limit only bit because of the replay. It squeezes 13 weeks of investigations into a few minutes, so the 1-minute peak, not the average, hit the cap. The deployment capacity of 240 is in the same unit: on a standard deployment one capacity unit is 1,000 tokens per minute, so the per-connection limits (222K in total) were kept under the deployment's 240K ([quotas and limits](https://learn.microsoft.com/azure/ai-foundry/openai/quotas-limits)).

The evening commit's retry is short. This one function went into the runtime:

```python
BACKOFF_BASE_S = 1.0
MAX_BACKOFF_S = 30.0

def _backoff(response, attempt):
    return min(max(_retry_after(response), BACKOFF_BASE_S * 2**attempt), MAX_BACKOFF_S)
```

Before the nth retry it waits for the longer of the `retry-after` header and 1·2^n seconds, never more than 30. Using all five retries means waiting at least 1+2+4+8+16=31 seconds. A comment in the commit notes that a 429 produces no response, so resending can't duplicate input. The five retries applied only to the early-warning investigation; every other agent kept one. That's what the [retry pattern](https://learn.microsoft.com/azure/architecture/patterns/retry) recommends: retry only transient errors, and with a cap. The dated deploy records are in [deploy-history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md).

## Takeaway

Ask your "help me understand" questions in a separate session, and bring an answer back to the building session only to have it checked or to turn it into one clear request.
