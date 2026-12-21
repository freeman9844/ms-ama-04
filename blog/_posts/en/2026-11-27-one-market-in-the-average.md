---
layout: post
title: "An average that hides one marketplace"
date: 2026-11-27 09:00:00 +0900
lang: en
ref: day-24
days: "2026-11-27"
permalink: /en/day-24/
summary: "We folded several marketplaces into one weighted score. A single market could fall a long way without moving it, so the alert reads two numbers."
---
In [the last entry](../day-23/), fewer fallbacks meant the weekly journal kept the agent's own sentences more often. This time I looked at a chart instead of the sentences. The marketplace row in the watch chart showed one chip per week: the grade of the seller's largest marketplace. I pointed out two problems. Sellers often sell on two or three marketplaces, and performance is more than a grade: rating, cancellations, returns, warnings. I asked for one number that I could read at a glance and that would also feed the early-warning stage, not just decorate the chart.

## One number, two jobs

The design gave every marketplace a score from 0 to 100, where 100 is the seller's own state at loan time. A market loses points only when it gets worse than its own pre-loan weeks. Cancel rate costs 6 points per percentage point above that baseline, returns 2, rating 5 per 0.1 below it, and grade 15 per step down. A sales warning costs 20 and a suspension 40, in the week it happens and the three weeks after. Each metric has a cap, and a market can lose at most 100. The seller score is the average of those market scores, weighted by each market's share of pre-loan sales.

The [design](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-11-27-usd-market-score-design.md)'s numbers went straight into constants at the top of [`usd_market_score.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/agents/usd_market_score.py):

```python
SCORE_DROP = 85  # weighted score or worst major market at or below this: market_score_drop (weak)
SCORE_CRASH = 60  # same at or below this: market_score_crash (strong), replaces the drop
MAJOR_SHARE = 0.20  # a market with at least this share of pre-loan gross counts for the worst market
CANCEL_PER_PP = 6  # points per percentage point of cancel rate above the baseline
CANCEL_CAP = 40
RATING_PER_STAR = 50  # 5 points per 0.1 under the baseline average
PENALTY_POINTS = {"warning": 20, "suspension": 40}
PENALTY_DAYS = 21  # a penalty counts in its own week and the three weeks after
```

Because the rules read these constants, PR #16, deployed the same day, built the console's market-score legend from them too. The on-screen explanation can't drift from the alert thresholds.

Two choices in that paragraph are deliberate. Measuring against the seller's own baseline means a seller with naturally high returns doesn't start the loan at 70. Fixing the weights at pre-loan share means a market whose sales collapse keeps its weight. If we weighted by this week's sales, the failing market would shrink in the average and the score would look *better* as things got worse.

The score replaced the old market signals for cancel rises, rating drops and grade downgrades. Warnings stayed a strong signal. The stage rules themselves didn't change; the marketplace is still one source alongside bank and settlement data.

## A dilution check before any code

Before [planning](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-27-usd-market-score.md), a separate reviewer read the spec with the code and replayed the scenes. In three of the four marketplace-driven scenes the weighted score barely moved. Here's the shape of it, using the numbers from the regression test we wrote later:

- Main market: 70% of pre-loan sales, unchanged, 100 points.
- Second market: 30%, cancel rate up from 1% to 4%. That's 3 points × 6 = 18 points off, so it scores 82.
- Seller score: 0.7 × 100 + 0.3 × 82 = 94.6, shown as **95**.

With a drop threshold of 85, the weighted score says nothing. Yet a market carrying almost a third of the seller's sales just lost 18 points. In the scenes the reviewer replayed, a one-grade downgrade on the main market left the weighted score around 95.

I chose to keep the weighted score as the number on screen but to raise the signal if *either* the weighted score or any major market (at least 20% of pre-loan sales) crosses the line: 85 for a drop, 60 for a crash. I turned down two alternatives. Defining the score as the worst major market would have taken sales share out of the number entirely. Accepting the diluted score meant scenes built to show an early marketplace warning would stop showing one.

The chip follows the same rule. Its number is the weighted score, but its colour comes from the week's market signal, so a 93 chip can be amber. The tooltip then names the market that crossed the line and the largest deductions.

After deployment we replayed all seven scenes live. Here's how the pairs came out:

| Week in scene | Weighted / lowest major market | Weighted score alone | Signal raised |
| --- | --- | --- | --- |
| Main-market grade downgrade | about 93 / 85 | nothing | drop |
| One-week cancel spike | 86 / 83 | nothing | drop |
| Cancel rise on main market, early | 84 / 68 | drop | drop |
| Same, later weeks | 77–74 / 55–47 | drop | crash |
| Returns spike on every market | 74 / 73 | drop | drop |

The last row is the useful contrast. When every market worsens together, the two numbers barely differ. When one market goes, the gap opens. That's exactly the case an average is built to smooth over.

## A cost accepted on purpose

Returns weren't in the weekly marketplace data; we saw them only through a settlement signal. I chose to add returns to the score *and* keep the settlement signal. The design recorded the trade: one surge in returns can now light two sources and push the stage one step higher.

It did. In the quality-problem scene, the old ladder was watch at week 3, medium at week 4. Now it goes straight to medium at week 3, with a weak settlement signal and a weak marketplace signal. It still never reaches high, and it still resolves. We moved the evaluation pin from week 4 to week 3, so the suite still covers “two weak sources → medium” and still refuses high without a strong bank signal. But I'd read that pin carefully. It proves the stage rule works. It doesn't prove the two sources are independent, because in this scene they share one cause.

## The number the agent couldn't say

The final branch review found a gap between the instructions and the checks, much like the prompt and validator that disagreed in [the last entry](../day-23/). The investigator's instructions told it scores run from 0 to 100, with 100 at loan time, and pointed it at the deduction breakdown. But the text check only accepted the seller score and the lowest major market score as grounded numbers. A sentence like “76 (100 at loan)” was rejected on the 100; “lost 18.0 points” was rejected on the 18.0. We widened the grounded set, but only when the rows carry a score: 100, each market's score, and each deduction. A made-up 37.5 is still rejected. Tooltip deductions are now also scaled to the market's capped total, so they can't add up to more than 100.

## One field that set the deploy order

Adding returns to the score meant the mock API's weekly marketplace snapshot needed a new field, `returns_cents`. The catch was on the receiving side. The orchestrator's `UsdMarketWeek` is a Pydantic model declared with `extra="forbid"`, so an unknown field doesn't get dropped quietly; the whole record is rejected. That strictness set the deploy order.

| Step | Deploy | Roll back |
| --- | --- | --- |
| 1 | Orchestrator (able to accept the new field) | Console |
| 2 | Mock API (sends the new field) | Mock API |
| 3 | Console | Orchestrator |

Roll back only the orchestrator while the new mock API is live, and the old model rejects `returns_cents` and the screen shows “No marketplace data.” The runbook spells out the reverse order for rollbacks. Earlier that day, during a console deploy, stale image values in the azd env had made a provision put two services back on old images. So before this deploy we first compared the azd env images with the running ones. They matched.

## What each check proved

The unit test shows that a 30% market alone can raise a drop while the weighted score stays at 95. The offline replay pins the stage order for every scene. The live replay showed the same signal weeks on real infrastructure, with all seven replays completing without errors. Investigator fallbacks were 5 of about 23 calls, close to the 23% of [the previous re-measurement](../day-23/). In one scene the high stage moved from week 7 to week 8, but the bank shortfall signal behind it doesn't use the market score. A later check traced it to the mock API building its cash flow from the container's start date. A new test now pins that scene's ladder for three different start dates.

## Takeaway

When you merge several sources into a single number, work through one example where only one of them collapses. If the merged number barely moves, decide which number drives the alert and which one is for display, and test each separately.
