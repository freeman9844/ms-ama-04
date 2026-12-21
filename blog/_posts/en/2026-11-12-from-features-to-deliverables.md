---
layout: post
title: "From features to deliverables: who owns a shared phrase?"
date: 2026-11-12 09:00:00 +0900
lang: en
ref: day-15
days: "2026-11-12 – 2026-11-16"
permalink: /en/day-15/
summary: "Five days of shifting from finishing features to deliverables: a slow application that wasn't the model's fault, a whitepaper and deck, and two parallel agents with separate files colliding over shared phrases."
---
In the evening of [the last entry](../day-14/), I asked to redefine the two post-loan agents: when a payment is missed they should only propose, and nothing should happen until an officer approves, edits or rejects it. That work was still running late that night. These five days began with that kind of finishing work, but the weight slowly moved to the things I would actually hand in, since a working demo needed a presentation and a written piece beside it. Along the way, two of the agents that split up the Korean and English screens ended up flip-flopping on the same phrases. Separate files weren't enough; a phrase shared across screens needed its own owner. These five days are busy, so I'm picking three moments that taught me something about working with the agent.

## Finishing features, and what was still missing

Two things, in order. First, close out the features. On 11/13, for example, I asked it to make collections approval send "only the message, without the counselling request," and chose to change the whole system rather than one case. In that one case, approving the proposal as written had also applied the rescheduling consultation the agent had added, which created a counselling request and paused the replay. After the change, both approve and modify send only the message by default; a counselling request is created only if the officer ticks "also create a rescheduling consultation request" on the decision form (unticked by default).

Second, step back and ask what the capstone still needed. A working demo is only part of it. There is also a presentation and a written piece. The deck and a recording didn't exist yet, and the written piece was only a Korean draft.

## A slow application, the gap analysis, and bilingual screens

**A slow application.** On 11/12 I filed a new loan application on the live site and waited. Then I asked:

> "I applied for case `<application-id>`, and computing the underwriting metrics is taking a long time. Is there a particular reason?"

The answer split the time apart. The metrics themselves had finished in 4 seconds. The slow part was the next step, the agent evaluation: 5 minutes 4 seconds, because the analyst agent wrote its draft three times before it passed. It added that its reasons for each round were an estimate from matching the code flow to the logs, and that it hadn't checked the detailed reasons yet.

My next question was the obvious one: "To make this faster, which model would be better to switch to?"

**The gap analysis.** On 11/14 I pointed it at the original assignment text and the evaluation criteria and asked it to "analyze what's built so far and suggest, by priority, what else to build or do." Its answer: most of the original requirements were implemented and running, and the remaining risk sat in the presentation and thought-leadership parts, not in the technology. The slide deck and other presentation materials weren't in the repository yet.

So I asked: "Please create the thought-leadership deliverable and the slide deck."

**Bilingual screens.** That evening I asked what the best way would be to switch the site between Korean and English. It laid out a design and I said "Yes"; it then restated what it thought I wanted, and I said "Go".

## A cause that wasn't the model, a change of mind, and agents at cross purposes over the same words

**My question pointed at the model, but the cause was elsewhere, and the agent's first guess missed too.** The agent didn't just pick a faster model. Its answer opened by saying it was hard to promise that changing only the model would make things faster; this time the five minutes came more from the repeated rounds than from model speed. It went through the candidates: a lighter model might need more rounds, another's capacity was reserved for officer chat, and a third failed on the gateway path when tools and reasoning were combined. Then it named a different likely cause: a recent change that had made the summary longer. I chose to look at the rounds.

Three minutes later: "I found the cause. Earlier I guessed the summary-number check was the main cause, but measurement shows it wasn't (correcting myself)." Of the 16 most recent applications, 6 passed in round one. Of the 10 that needed more rounds, 9 had been rejected for the same reason: a seasonal-index comparison such as "February is the lowest of the 12 months." The reviewer agent only received the index for the month the claim cited, so it had no way to confirm "lowest" and rejected it. The agent also said slow model responses at that hour were a big part of why this one case took 304 seconds.

**I changed my mind mid-run.** While the deck tool's runtime installed (it failed at first on a PDF library that needed a build on ARM64 Windows), the agent handed the whitepaper, in English, to a background agent. Three minutes later I wrote: "Do the whitepaper in Korean first."

**Four agents, two translation files, the same words.** For the language switch, the agent built the shared plumbing itself and then split the screens across four parallel subagents: monitoring, application detail, home and ops, and customer and privacy. Each brief listed the files that area owned plus a new English translation file for it, and said not to touch anything outside the area. As far as I can see in the briefs, though, nothing said who owned a phrase that appeared on more than one screen.

So two of them collided. The home and detail agents both had entries for common words like "정책 판정" (policy decision) and "검토 에이전트" (review agent). Each changed its values to match the other's at the same moment, so they swapped places instead of agreeing. The home agent's log says: "The detail agent switched to my original values at the same moment, so I'm restoring them." The detail agent then messaged the home agent directly: "we just flip-flopped on shared keys."

## Fewer rounds, a course change that reached the background, and one owner per shared phrase

**Rounds, not the model.** The proposed fix left the model alone. When a claim cites a monthly seasonal index, the reviewer now gets all twelve months plus the definition (1.0 = the monthly average over the period), and the analyst is told to cite every month it compares. I picked "go" in the form. After the deploy, a re-test with 8 new applications showed round-one passes going from 6/16 to 5/8 and seasonal-index rejections dropping to 0. A new application from the seller whose case had taken 303.7 seconds passed in one round, in 54.6 seconds. Of the 8, the five round-one passes took 43.7–68.5 seconds and the three that needed more rounds took 108.0–142.8 seconds. The remaining rejections were recorded too: two claims about the policy decision or rate band that cited IDs not in the evidence catalog, like `P:decision` and `P:rate_band`, and one officer check that concluded repayment-date alignment from cash conversion days alone. This time they didn't pile up on a single cause the way the seasonal index had.

**Course corrections reach the background.** I didn't have to stop anything. Within three minutes the agent sent the background writer a "CHANGE OF SCOPE" message: don't create the English file, delete it if it already exists, remove any links to it, and upgrade the Korean draft in place instead. Seven minutes later the [Korean whitepaper](https://github.com/freeman9844/ms-ama-04/blob/main/docs/thought-leadership.md) was done, the English file was gone, and no link to it remained.

One answer I'm glad I gave earlier. In the question form before writing started, I answered the "cases" item with "spell out in detail which cases should go in." The whitepaper had to rest on my own experience, so instead of inventing stories the agent left nine marked author-case boxes, each describing what to write and what to leave out. That evening the whitepaper and a 45-slide deck with a presenter script on every slide were committed locally. The agent estimated about 49 minutes without the optional slides, against my 45-minute slot, and listed a timed rehearsal as remaining work. The nine boxes were mine to fill.

**One owner per shared phrase.** The flip-flop ended when one side gave up ownership. The home agent removed the contested keys from its own file: "detail.json is now the sole owner, so whatever value you keep there wins and can't conflict." The reply in the log is "That works," followed by cleanup and a final test run. The switch was committed, deployed and pushed that night with 5,091 tests passing. I don't see myself anywhere in that exchange; I think I only saw the result.

The next two days repeated the pattern on a smaller scale. On 11/15 the English screens still showed Korean for up to about 30 seconds on first load, so I asked: "Is there a more effective way to handle the English version?" That turned into a pre-translation pipeline: eight implementation tasks, each done by a subagent and each reviewed, then a deploy. Before planning, a fresh agent read the design only to list the questions it still had. That step surfaced that the on-demand translation already deployed was sending text to the model with real names restored, against the project's own rule (on synthetic data), so the fix went into the design. On 11/16 I asked for the architecture on one slide, then again in English, then: "Redraw the architecture with a bit more emphasis on the agents." Each time, the agent called its accuracy check a model reading back its own image, not an independent review.

Looking back, these five days were less about writing code and more about deciding what the code was for. The most useful thing I did was ask "why is it slow?" before "which model?", and let the agent measure instead of guess. The most useful thing the agents did was end their collision with a simple rule: one owner per shared item.

## Postscript: how 30 seconds on the English screens became pre-translation

The "30 seconds" on 11/15 came from the first approach to English, which had two layers. Fixed phrases such as seller names and policy reasons came from a data catalog (`locales/en/data.json`, 125 entries). Text that differs every time, such as the agent's opinion and summary, was translated after the page loaded: `mt.js` called `POST /i18n/translate` and swapped it in. A dedicated translator agent did the work on its own gateway connection with 50K TPM, and the officer chat connection sharing the same model deployment went from 250K to 200K to keep the total within it. Right after the deploy, the same thing happened as in [episode 13](../day-13/): the batch of texts to translate (`texts`) matched WAF rule 942430 with an anomaly score of 15 and got a 403, and again an exclusion for just 942430 on that argument fixed it. Live, the first call for a screen with 14 texts took 30.4 seconds. Later visits were instant from the cache, but whoever opened a page first saw Korean for half a minute.

So translation moved from when a screen opens to when the data is written ([spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-15-en-pretranslation-design.md), [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-15-en-pretranslation.md)). The Cosmos DB [change feed](https://learn.microsoft.com/azure/cosmos-db/change-feed) emits documents as they are created or changed in a container, in order, and the Functions [Cosmos DB trigger](https://learn.microsoft.com/azure/azure-functions/functions-bindings-cosmosdb-v2-trigger) reads it while recording its progress in a separate lease container. Each source container got one trigger (`pretranslate_<source>`) that translates up to 20 documents per call and stores the results in a `translations` container. The console uses a stored translation first and falls back to the old `mt.js` only when there isn't one. What goes to the model is text masked with pseudonym tokens, nothing more.

The backfill, translating the existing data in one go, didn't finish in one pass.

| Run | Applications | Alerts | Failures |
|---|---|---|---|
| First backfill | 844 translated | 254 translated | 18 (409 Conflict) |
| Rerun with lease generation g2 | 855 skipped | 40 translated, 255 skipped | 0 |

The 18 failures were 409s from two triggers creating the translator agent's version at the same moment on a cold start. Bumping the generation in the lease prefix makes the triggers read from the start again, skipping documents already translated. After that, a new application showed up in English on first open about 30 seconds after underwriting finished.

## Takeaway

When you split work across parallel agents, give every shared item, not just every file, exactly one owner.
