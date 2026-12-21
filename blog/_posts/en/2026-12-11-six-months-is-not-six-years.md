---
layout: post
title: "Six months is not six years"
date: 2026-12-11 09:00:00 +0900
lang: en
ref: day-40
days: "2026-12-11 – 2026-12-12"
permalink: /en/day-40/
summary: "The diary was rebuilt as a serial with parts and a Previously box. Then a review under a different model turned into eight fixes in four stages. The underwriting number check passed \"6 years\" for a six-month term because 6 equals 6, and an evaluation report said 29/29 scored when the judge had failed 56 of 58 calls."
---
[The last entry](../day-39/) ended on the morning of the 11th with a list of sixteen PRs merged since the 9th. Later that morning I asked for the blog to catch up, and a subagent wrote day-34 to day-39 in both languages (PR 111). Then I read the blog as a whole and asked a different question:

> Please analyze the blog posts as a whole and check whether they could be changed into a more connected form, starting from the first day.

## Making the diary a serial

The agent found three breaks. The posts didn't link to each other, and the list showed the newest first. The voice changed twice: day-01 to 18 read like reports, day-19 to 26 were conversational, and from day-27 the Korean posts opened with a greeting. And threads that ran across days, such as consent deletion in day-21, 31 and 39, never pointed at each other.

> I'd like a first-time reader to read from episode 1 to the end like a story. And since it's still in development, the blog may keep growing.

Of three options I picked the middle one: navigation plus edits to the text. Every post now shows its part, a "Previously" box and links to the previous and next episode, and every first paragraph connects to the one before. For the early posts, which had been edited into report style on November 20, I chose to go back to the conversational originals and keep the technical points the edit had added. The rule was strict: no number, PR number or quote may change, and a connecting sentence may only use facts from the episode it connects to. The agent worked part by part, with a fact diff and a review after each, and stopped after part 1 for me to approve the voice.

The final review found one issue I wouldn't have spotted: day-27's summary said "the last post", and shown in day-28's Previously box, that pointed at day-27 itself. PR 112 was merged at 14:02. That night I asked again:

> Review the whole thing again - without reading the past content.

The fresh reviewer found six Minor issues (PR 113), and the review after that merge found two in the link checker: an image path like `assets/day-12/flow.png` counted as an episode link, and titled or reference-style links weren't checked at all (PR 114).

The serial structure is held together by one data file and one checker. Part names and order live in [`parts.yml`](https://github.com/freeman9844/ms-ama-04/blob/main/blog/_data/parts.yml), and each post points to its part in its front matter. [`check_site`](https://github.com/freeman9844/ms-ama-04/blob/main/blog/tools/check_site.py) checks that a link to another episode has the form `../day-NN/`, that the episode exists, and that part numbers are above zero and in order. After PR 114 only links whose last path segment is `day-NN` count as episode links, so image paths no longer trip it. Why it was stitched together this way is in the [serial design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-11-blog-serial-narrative-design.md).

## Six months, six years

On the afternoon of the 12th I had switched the model I work with, and asked for a fresh look:

> I've switched from the model I was using to a different model (GPT-6.3 Astra). Please go over and review the repository as a whole and analyze whether there's anything to improve.

Three read-only reviewers went through underwriting, post-loan and the evaluation metrics in parallel. The verdict was that the next step wasn't new features. It was how far the evidence and the operating metrics could be trusted. There were eight items, and we agreed on four stages.

The main item in stage 1 was the number check on underwriting opinions. The design spelled out what should pass. With a DSCR of 2, "2.0" passes and "-2.0" and "200" fail. With a return rate of 0.03, "3%" and "0.03" pass and "0.03%" fails. I also chose that the summary may only use metrics the opinion actually cites, plus the amount, the term and the policy limits.

The check learns the unit from the evidence ID. Per the [stage 1 design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-12-review-reliability-design.md), `M:` points to metrics and signals, `S:` to monthly values and `P:` to policy reasons, and each one's original field says what unit it's in. A ratio is compared with its value times 100 only when it's written with `%`, and a metric already in percentage points isn't multiplied again. Signs are never dropped. USD amounts are converted to integer cents and compared exactly.

The first review showed how far digit matching goes. With a requested term of 6 months, "The requested term is 6 years." passed, because 6 equals 6. "0.03 pct." passed too. The fix told months, days and counts apart. The re-review found "6 pending deposits" and "6 customer reviews" still passing as the term: a word between the number and the noun left the unit unknown, and an unknown unit skipped the check. Instead of listing every modifier, underwriting sentences now have to state the unit for monthly and daily evidence. The last review of the stage found "Threshold: 3 bps." passing for 3 percentage points, off by a factor of 100, and "2K reviews" passing for two. Units that change the scale are now rejected outright.

The rest of stage 1 was about what a metric counts. Transaction classification now reports the share of applications whose descriptions were all resolved, separately from whether the run raised an error: ten applications that each failed twice score 0%, and ten rescued by the fallback score 100%. The console also shows an officer reach rate. I chose every submitted application as the denominator, including those still in progress, and the screen says so. A record with a date but no time used to be read as midnight and counted as fast. It now counts as reached but stays out of the latency. The design doc's example display reads "reached p95 1 min · officer reach 20/40 (50%) · reached within 10 min 20/40 (50%) · including in progress". It's an example of the format, not a measurement. However good the p95 of reached applications looks, the fact that half haven't arrived sits on the same line.

## A deadline that must not move

Stage 2 closed a quieter gap. When a loan is repaid, or an application ends without a loan, the app sends a command that ends the consent's purpose, and the source data is deleted within 30 days ([day-31](../day-31/)). If the queue was down at that moment, nothing retried, and the data would wait until the consent's original expiry.

Now the app first writes a pending entry on the consent, with a deadline 30 days from the first request, and then sends. The existing five-minute recovery timer resends anything still pending, keeping that deadline. The [stage 2 design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-12-purpose-end-retry-design.md) calls this entry `purpose_end_pending` and writes it only with an ETag-conditional replace. An existing deadline, or an earlier end date already recorded, is never pushed later. If the write itself fails, the command isn't sent either: had it gone out without a record and then failed, nothing would be left to say it needs resending. The doc also notes that a successful send only means the command is on the queue, not that deletion is done. Each review found one more way for the deadline or the settlement to slip. If the first write failed and the retry came a day later, the deadline became 31 days. If saving the repayment time timed out after the command went out, the replay stayed stuck. The final review found three more of the same kind. Every fix went the same way: keep the first request time, and retry only the step that didn't finish.

## Reports that show their denominators

Stage 3 added evaluations that run only when asked for, so the default run and its cost stay as they were. One runs 29 synthetic applications, adding nine policy boundaries (89, 90 and 91 days since the seller stopped selling, return rates of 14.99, 15 and 15.01%, and the same around the 8% cancellation limit) and three cases with conflicting evidence. It repeats them under two different analyst models to see whether the recommendation holds. The other asks the officer assistant eight or more questions and checks the evidence and values each answer cites. No real model was called yet. `--fake` only checks the wiring.

```bash
python -m evals --fake --suite underwriting_extended --repeats 3
python -m evals --fake --suite officer_chat
```

The repeat count (`--repeats`) is accepted only by the extended underwriting suite; passing it to another suite fails before any call. The [stage 3 design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-12-evaluation-expansion-design.md) defines agreement narrowly: among cases where every planned round finished normally and there were at least two rounds, the share whose recommendation was the same every time. Cases that can't be compared are shown as a separate count, and disagreement isn't treated as a wrong answer.

The reviews found the same problem in new places. With three models in a round, the comparison used only rounds where one had failed, so it now requires exactly two. The assistant check scored an exact "1.65x" as wrong and "-1.65" as right. And when the judge failed 56 of 58 calls, the report still said 29/29 scored, no failures. It now shows each metric's numerator and denominator, and marks such a run as partial.

Stage 4 split three large modules by role ([stage 4 design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-12-maintainability-design.md)): the console routes, underwriting's definitions and evidence checks, and the loan replay's settlement, repayment, adjustments and collections. It also removed two model settings from paths that never call a model, and listed one model's unconfirmed price as unknown rather than free. The integration review still found a correct derived DSCR of "4.905x" being rejected, and a replay button that accepted a click on a loan waiting for settlement and then ignored it. After those fixes, 3,941 offline tests and 165 infrastructure tests passed, and at 23:25 it all went up as PR 115: 32 commits, 83 files.

## Takeaway

A check that compares digits will accept "6 years" for six months. Almost every fix that day made a check say what it compares: the unit, the denominator, the first deadline. And when it can't tell, it should refuse rather than pass. Unknown units skipped the check, unknown prices looked free, and failed judge calls disappeared from the count. Each time, "I can't tell" had been treated as "fine". Fresh reviewers kept finding these, on the blog and in the code, partly because they hadn't read the earlier passes.
