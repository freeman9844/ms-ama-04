---
layout: post
title: "After the cutover, what can still be re-run?"
date: 2026-11-29 09:00:00 +0900
lang: en
ref: day-26
days: "2026-11-29 – 2026-11-30"
permalink: /en/day-26/
summary: "Removing the KRW product and making English the source language took two days. The harder question was which evidence could still be re-run afterwards, and which could only be quoted as history."
---
[The last entry](../day-25/) ended with the deck updated to the new measurements. This entry covers two days. Late on the 28th I asked the agent a side question: does the console have a structure for more languages? English is the main language now, with Korean as a translation. The answer opened with a correction I didn't expect. Structurally, the source was Korean. All 1,319 message keys in the UI catalog were Korean sentences, and English was the translation. English was "main" only because it was the default on first visit. Meanwhile the USD product's agents had written English from the start, so the UI and the data disagreed about which language was the original.

That led to a second question: "Is there any KRW product left? Isn't it USD only?" Yes and no. New applications were USD-only, but KRW survived as a read-only archive behind direct `/legacy/...` URLs, and KRW branches were still spread across roughly 70 files. Every new feature had been carrying them.

So the request I sent was short:

> Remove the KRW product entirely and make English the main language, including the UI. But build an i18n structure so Korean is still supported.

## The plan, and the one decision that was mine

The agent wrote a design and split it into four PRs: remove the KRW code, move the evaluations to USD data, flip the UI so English is the source and Korean a catalog, then give data translation a target-language axis. Deleting the data would come last, during a short demo outage, with a dry run reported first. The [design](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-29-usd-only-english-i18n-design.md) and the [plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-29-usd-only-english-i18n.md) are both in the repo. In the end the four stages stacked up on one branch and shipped as PR #26.

It also laid out alternatives for i18n. Standard gettext (`.po`/`.mo`) or fixed message IDs like `home.title` would have meant either a new build step or touching all 1,319 call sites. For two languages, it recommended keeping the JSON catalogs and making the English sentence the key. Now the supported languages are English plus whatever folders exist under `locales/`. Adding Japanese would be a folder and one line in `languages.json`. The language comes from `?lang=`, then a cookie, then English. The browser's `Accept-Language` is ignored, so a Korean browser still sees English first. Money got stricter too: anything that isn't USD is rejected, amounts are integer cents, and requests must be between $100 and $10,000.

One decision was mine: no backup before deleting the KRW data. It was demo data, and keeping it around would have meant keeping the branches too. The design record ([ADR-012](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-012-usd-only-english-i18n.md)) notes that this was my call, made knowing it can't be undone. The code can go back by redeploying image tags from before PR #26, but the KRW product can't come back without its data, and the runbook's rollback line says exactly that.

## Proving nothing changed for USD

Deleting a currency from roughly 70 files is the kind of change where "tests pass" doesn't say enough. The tests had KRW fixtures too, and they were being edited in the same PRs.

The agent's answer was a temporary harness. Before the removal, a script recorded USD behaviour as hashes: synthetic cases, policy results, features, post-loan replays, agent inputs and rendered HTML. It compared them again after each task. After the console tasks, all 77 English pages rendered identical HTML. In a later task, six early-warning hashes changed. The cause was a field that had always been empty for USD and went out with the KRW code. The reviewing agent confirmed that the field never reached a model input, and the difference was accepted as expected. Then, as planned, the harness itself was deleted.

Next came a guard to keep the cleanup done: a test that fails if `KRW`, `_krw`, `/legacy` or the old ruleset names appear anywhere in `src`. Tightening it to individual lines turned up something I hadn't considered: not every "KRW" in the code was the old product. Azure bills our cloud costs in KRW, so the cost tool keeps `BILLING_CURRENCY = "KRW"`. The Korean business-day calendar is still used for USD loans. A few regexes mention "krw" precisely so they can reject other currencies in USD text. Each survivor is a named line in an allowlist, and the test also fails if an allowlist entry goes stale.

## Deletion order is part of the evidence

The purge ran as a one-off job inside the VNet: a manually triggered [Container Apps job](https://learn.microsoft.com/azure/container-apps/jobs) in the same environment, running a purge-only image. It used a managed identity with no keys, read-only rights for the dry run, and write rights only briefly for the real delete. The matching rules and steps are in the [KRW purge runbook](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/krw-purge.md). The dry run counted 146 KRW applications, 12 loans, 146 consents, 118 classifications, 12 deletion proofs, 1,767 translations in the old document shape, and 134 consent blob containers. It also found two groups it couldn't label: 405 `cap-` alerts, and 71 deletion proofs whose consent and application documents were already gone. Nothing proved the 71 were KRW, so they stayed.

As in [the demo data reset on cutover day](../day-21/), the detail that mattered most was order. Whether a blob container is KRW is decided by its consent document. If the consent documents go first and the job fails halfway through the blobs, the next run has nothing to recognize the leftovers by. So the order became: other containers, then consent blobs, then consent documents. If the job is interrupted, it still prints a partial report and exits with 1. If anything in the delete set carries a USD tag or a `*_cents` field, it deletes nothing and exits with 2.

Before the real run, 268 running KRW Durable instances were terminated and 292 histories removed, leaving the USD instances alone. Then the orchestrator was stopped and the delete ran. A second dry run showed zero KRW and the same USD counts: 50 applications, 26 loans, 102 consents, 97 alerts and 102 blob containers. The temporary write permissions were revoked afterwards.

Some things were kept on purpose, and those went on a list too.

| Kept | Why |
| --- | --- |
| Purge job image | So a dry run can be repeated with the same image as the run log |
| 71 deletion proofs | No consent document left to prove they were KRW |
| 405 `cap-` alerts | Couldn't tell which product they belonged to |

## What the tests didn't catch

The first smoke run after deployment failed on the consent-expiry check. The command smoke sends had no USD product tag, and the cutover had made the tag required. The fix was one tag, but the smoke job's code is baked into its definition at provision time, so it took a re-provision. The [smoke job definition](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/smoke-job.bicep) doesn't ship the check script in an image; it reads it with Bicep's [`loadTextContent`](https://learn.microsoft.com/azure/azure-resource-manager/bicep/bicep-functions-files) and passes it to `python3 -c`. That function embeds the file as a string when the template is built, so until `azd provision` runs, the job keeps running the old command however the script changes. After the re-provision, smoke passed through the console gate.

The second was small. After deploying, the agent opened ten console pages in both languages. The English pages contained no Korean except the "한국어" switch, which is exactly what one of the tests asserts: it renders each page in English, strips out data strings, and fails on any Hangul left over. Korean detail pages showed 16 to 22 machine-translated items each. But the note at the top still said "Hover to see the **Korean** original, which is authoritative." In an English-source console, the original is English. No test failed, because the sentence was valid English with a valid Korean translation. It just wasn't true anymore. It turned up in that post-deploy check, and the console was redeployed.

## The numbers we re-ran, and the ones we can't

The evaluations moved to USD synthetic data, and three results needed a careful reading.

Classification is now the rule classifier alone, because USD underwriting doesn't use model-based classification. Overall accuracy was 98.9%. On 144 hard bank descriptions, English memos that the rule keywords don't match, it was 22.2%. The overall figure comes mostly from easy transactions. Macro F1, which weights each class equally, makes the gap plainer: 0.778 across all 9,737 transactions, 0.045 on the hard bank set, and all 28 failures were wrong classifications. That gap is now a stated limitation in the [limitations doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/limitations.md), with a condition for bringing a classification model back.

In underwriting, `gpt-5.6-sol` produced 17 opinions out of 17, all passing final grounding and review. Neither model followed an injected instruction in six cases each, and the PII scan found nothing in 574 model calls. But the counterfactual pairs that could be compared dropped from 5 of 6 to 2 of 6. The two comparable pairs were consistent; the other four had no opinion on the varied side. The prompts hadn't changed, so we read it as a dataset effect. It was a single run.

> Correction (2026-12-28): this measurement was invalid because the injected phrase never reached the model. See the [white paper](https://github.com/freeman9844/ms-ama-04/blob/main/docs/thought-leadership.en.md) for the re-measurement.

Side by side, the two models looked like this:

| Underwriting eval (17 cases) | `gpt-5.6-sol` | `gpt-5.6-luna` |
| --- | --- | --- |
| Opinions produced | 17/17 | 13/17 |
| Grounding pass, first round | 82.3% | 70.6% |
| Grounding pass, final | 100.0% | 94.1% |
| Review pass | 100.0% | 76.5% |
| Cost per case | $0.1920 | $0.0150 |

luna's five failures were four review rejections and one grounding failure. A first-round grounding rate of 82.3% means roughly one first draft in six came back from the grounding check. The cost gap is more than tenfold, but the case for keeping sol as the production analyst held on USD data too.

In early warning, `gpt-5.6-luna` landed in the allowed stage in all ten scenes, but only eight of those answers came from the agent. Two were fallbacks, which use the deterministic base stage. So "100% stage match" partly measures the fallback, and the report shows each scene so that's visible. The comparison configuration on `gpt-5.6-sol` answered all ten scenes itself, at $0.6402 per scene against luna's $0.0858, more than seven times the cost.

Then there's what can't be re-run. The KRW reports stay in the repository, and docs that still quote them now say "KRW basis (history)". But the generators, rulesets and data they were measured on are gone. Reproducing those numbers would mean restoring deleted code from git history and deploying it again. The model choices made on that evidence still stand; they just can't be re-checked against the current system.

The rest of the 30th went to three smaller PRs that brought the deck, its script and the related docs in line with the USD-only state.

## Takeaway

Before deleting a product, list the evidence that depends on it, and decide for each item: re-measure it on what remains, or freeze it and label it as history. Then add a guard that keeps the old product out, with named exceptions for the words that only look like it.
