---
layout: post
title: "A chart that drops where the data ends"
date: 2026-11-30 09:00:00 +0900
lang: en
ref: day-28
days: "2026-11-30 – 2026-12-01"
permalink: /en/day-28/
summary: "The post-loan replay went from 13 to 26 weeks so the early-warning lead time could actually be measured. Then a forecast line kept falling for five weeks while sales rose, and every test was green. The cause was the edge of the simulated data, not the seller."
---
[The last entry](../day-27/) began with my request, on the afternoon of the 30th, to use the classification model on the USD path too; this one picks up that evening. After a loan is approved, the demo, [USD-only since the KRW product was removed](../day-26/), replays the seller's next weeks one by one. Each week the detectors look at the bank feed and the marketplace settlements, the early-warning agent investigates anything they flag, and installments come due. Until the 30th that replay was 13 weeks long. That evening I started to doubt the number:

> To reflect the early-warning lead time properly, should we extend the 13 post-loan weeks? Please analyse and advise.

## Asking before extending

The agent didn't touch the replay first. It looked for where "13" actually came from, and found that the lead-time backtest, the one that measures how many days of warning come before a first missed payment, already ran 26 weeks. Thirteen was only the default for the demo and the console.

Then it re-ran the old backtest at 13, 26, 39 and 52 weeks. The mean lead barely moved past 26 weeks, from 54 to 57 days. The explanation was the part I learned from. Lead time was bounded by when the shocks started, about two or three weeks into the loan, not by how long we watched. What a longer window really fixed was right-censoring: a seller whose trouble would turn into a miss in week 15 was counted as a false alarm in a 13-week window, because the miss never happened inside it. At 52 weeks, precision fell instead.

So the advice was that 26 weeks is enough. It came with four suggestions: vary when the shock starts, add scenarios that actually lead to misses, separate "stressed but recovered" from false alarms, and publish a table of how the numbers change with the horizon. My reply was short:

> Convert the demo to 26 weeks too, and apply 1, 2, 3 and 4.

## Twenty-eight tests that knew the old number

Changing one constant broke 28 tests. None of them were wrong about the behaviour; they had simply written "13 weeks" into their expectations. Fixing them was tedious, and a reminder that a demo default leaks into more places than you think.

The new backtest ran 900 synthetic paths: twelve sellers, nine scenarios (including two new ones that lead to misses, a sales decline and a payout freeze), shock onsets shifted by 0, 28 and 56 days, three seeds each. At the "watch" level, warnings came on average 66 days before the first miss, with precision 0.353. At "high", precision rose to 0.733 and the lead dropped to 28 days. Later shocks gave shorter leads, from 74 days down to 60. And the horizon table justified the choice: 13 weeks would have reported 42 days, while at 52 weeks every benign path eventually raised an alarm. That last one wasn't a finding about the detector. It was a seasonality artifact in the synthetic data around week 43.

The agent wrote those caveats into the docs itself: detector only, synthetic data, and a number that depends on the scenario mix we designed. That was PR 36. Live, a 26-week replay now takes about two minutes.

## The numbers in a bit more detail

The backtest is a local computation with no model calls, so it can be re-run as often as you like; the code is in [`usd_lead_time.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/evals/usd_lead_time.py). Side by side with the earlier version run that afternoon:

| Setup | Paths | Paths with a first miss | Caught at watch | Mean lead | Precision |
|---|---|---|---|---|---|
| Earlier (fixed shock onset) | 252 | 39 | 39/39 | 57.0 days | 0.219 |
| PR 36 (onsets 0/28/56 days, new scenarios) | 900 | 257 | 257/257 | 66.0 days (median 67) | 0.353 |

The two versions have different scenario mixes, so their precision can't be compared directly: more scenarios that lead to misses also means more chances for a warning to be right. That's why false alarms were looked at separately. On paths with no shock at all, the watch-level false alarm rate was 0.396, and 0.083 at high. Mean lead per scenario ranged from 17.3 to 89.2 days. A number that spread out is hard to state as one average, which is why the table is published with it.

It was checked live too. Two 26-week replays took about 128 and 112 seconds, and all six installments appeared on screen. At 13 weeks only three of the six had fit inside the replay, so this was the first time the demo showed a loan through to its end.

## Folding the quiet weeks

The next morning I asked for two things:

> Make the loan term at least 6 months and up to 12. … The table and graph in the Agent watch journal are good, but please think about whether there's a more effective way to show the weeks at the bottom.

Twenty-six rows, most of them saying nothing happened, was a lot to scroll.

The term change had a subtle edge. The new range is enforced when an application comes in, but stored applications are still read with the old, wider range. Durable Functions replays an orchestration by re-reading its stored input, and an existing three-month loan would otherwise fail validation in the middle of its own history.

```python
# Loan term in months. Enforced only at the intake for new applications (customer/officer forms, start queue).
MIN_TENOR_MONTHS = 6
MAX_TENOR_MONTHS = 12
# Lower bound for reading stored USD applications/loans and running orchestrations; also reads the old 3-6 month product.
READ_MIN_TENOR_MONTHS = 3
```

A Durable Functions orchestrator runs from the top again every time it wakes up, and takes the results of finished steps from its stored history. So orchestrator code has to be deterministic, and the rules for reading its input mustn't change mid-flight ([replay and code constraints](https://learn.microsoft.com/azure/azure-functions/durable/durable-functions-code-constraints)). The two constants in [`contracts.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/shared/contracts.py), one for writing and one for reading, were how we kept that rule.

For the journal, consecutive quiet weeks now fold into one row, like "Weeks 1–3, no signals for 3 weeks in a row", and the chart and the journal point at each other. The highlight is CSS only, because the site's content security policy blocks inline scripts. The CSS [`:target`](https://developer.mozilla.org/en-US/docs/Web/CSS/:target) selector matches the element whose id equals the fragment after `#` in the link, so clicking a week on the chart highlights its row in the journal, and the other way round. One live journal went from 26 rows to 9. That was PR 38.

The deploy got a 403 from the deployment endpoint halfway through, because the office network's outbound address changed while the access window was open. Reopening the window fixed it. A flaky review step failed smoke twice before the third run passed.

## "Is that right?"

With 26 weeks on screen I started actually reading the monitoring page, and asked a plain question first:

> How is the projected lowest balance (28-day outlook) in post-loan monitoring calculated?

The answer: start from the latest balance, add the average daily ordinary inflow of the last 28 days, add the platform payouts already scheduled (discounted by how reliably settlements have matched before), use the platform's average beyond the known schedule, subtract installments on their due dates, and take the lowest point.

Knowing that, the chart in front of me looked wrong. Twenty minutes later:

> Is it right that the projected lowest balance keeps falling from week 22 to week 26? Bank sales and settled orders went up.

On the live loan, the projected low went from about $3,600 in week 21 to $743 in week 26. Revenue was healthy, and all six installments had been paid. The pending settlement amount fell to zero along the same curve.

The agent traced it to the edge of the simulation. The mock post-loan flow ended its settlement ledger at day 182. The largest platform pays out 20 business days after the order, so from about week 22 every payout that should have arrived after day 182 simply didn't exist. Those settlements were already excluded from the ordinary inflow average, so they counted as zero twice over. The forecast wasn't seeing risk. It was looking past the end of the data.

It offered two fixes: make the mock generate the payout tail beyond the end, or make the forecast fall back to the platform average when it runs out of schedule. I chose the first. The problem lived in the mock, so the fix stayed there, and the forecast code didn't change.

The simulator already had the pending settlements in hand, so the fix appended their payouts after the end date, still held if they fell inside a hold window. Data up to the end and the random sequence didn't change.

```python
def _payout_tail(pending, end, hold):
    tail = []
    for s in pending:
        if s.settled_on <= end:
            continue
        if hold and s.platform_code == hold.platform_code and hold.held_from <= s.settled_on <= hold.held_to \
                and s.net_cents > 0:
            s = s.model_copy(update={"held_cents": s.net_cents, "net_cents": 0})
        tail.append(s)
    return tuple(tail)
```

Accounts and orders are still cut at day 182. The only thing that extends past the end is settlements for orders already sold but not yet paid out, and never further than each platform's payout lag. The code is in [`postloan.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/mockapis/postloan.py). The new test says the projected low in weeks 23–26 must stay at least 90% of week 20, and it fails without the fix. After PR 40 and a re-run, weeks 22–26 stayed between $3,167 and $3,437, and the pending settlement amount, which had fallen from $4,190 to $0 over the same weeks, held steady between $4,738 and $4,819.

What stays with me is that nothing was red. The detectors were correct, the forecast formula was correct, and 3,000 tests passed. The only signal was a line going down while everything behind it went up, and a person who knew the shop was doing fine.

The rest of that day went into wiring Application Insights to the remaining services and adding two more marketplaces, which was quieter work.

## What the quiet work was

Application Insights is Azure Monitor's application performance feature; it collects requests, dependency calls and logs in one place. PR 42 made the console, the mock API, the evaluation job and the operations job send data through the [Azure Monitor OpenTelemetry distro](https://learn.microsoft.com/azure/azure-monitor/app/opentelemetry-enable), each under its own role name: `console`, `mockapi`, `eval` and `ops`. Each managed identity got the Monitoring Metrics Publisher role.

The deploy taught one thing. The ops tool's `ops deploy all` only swaps container images. This change put environment variables and role assignments in Bicep, so it took a separate `azd provision` (4 minutes 38 seconds) before anything actually changed. A successful deploy didn't mean the configuration had changed.

## Takeaway

A simulated world has an edge, and anything that looks forward will fall off it. When a forecast drops while everything feeding it rises, check where the data ends before you suspect the model. And ask how a number is calculated before you ask whether it's right. The first answer is what made the second question possible.
