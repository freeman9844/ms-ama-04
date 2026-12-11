---
layout: post
title: "76% fallback: loosen the check or rewrite the prompt?"
date: 2026-11-26 09:00:00 +0900
lang: en
ref: day-23
days: "2026-11-26"
permalink: /en/day-23/
summary: "Most investigator answers were replaced by fixed text. We allowed week numbers, kept the guard against new loan amounts, and narrowed where the prompt lets money appear."
---
[The last entry](../day-22/) ended with Azure replays confirming that the deployed pipeline stores the approval basis and records both tracks. This time, in the same post-loan monitoring, I looked at the sentences the investigator agent writes. After the new post-loan early warning went live, we replayed seven synthetic USD loans for 13 weeks each. The stages, alerts and officer contacts all followed the design. The sentences in the weekly journal mostly didn't come from the agent, though: 22 of 29 investigation calls (76%) failed validation and were replaced by fixed fallback text.

## What a fallback does, and doesn't, change

Some context first. Each week, rules turn bank, settlement and marketplace signals into a base stage: watch, medium, high or resolved. The investigator agent may move that stage by one step and write the explanation: why now, what to expect, and, when it raises an alert, a summary, a check for the officer and a sentence per signal. Deterministic code checks all of it. If the output fails, the week falls back to the base stage and a fixed English sentence with no digits in it.

So the 76% was not a decision problem. A fallback week still gets the rule-based stage and alert. What the officer loses is the specific sentence: which source moved first, by how much, in which week. For three out of four investigation calls, the journal had only the generic version.

## Two rejections that looked like one

The first suspect was the English-language check. Then even the simplest alert text, “Basis breach in week 3.”, was rejected, so language couldn't be the only cause. The agent reproduced the rejection offline with the same arguments and found two separate causes.

- **Cents.** Evidence stores money as integer cents, so `68869` means $688.69. The model sometimes wrote the raw cent figure instead, as in “68869 cents”, which the USD sentence check rejects.
- **Week numbers.** The alert check only allowed numbers that appear as evidence values. The `3` in “week 3” isn't a metric value, so it counted as an ungrounded number.

The first fix was narrow. Week numbers became allowed, but only those taken from the evidence rows for that loan and only on the USD path. The prompt asked for dollars with two decimals, converted from cents. One test pins the boundary with deliberately bad inputs, too: “Week 3 ratio 0.7.” must still fail because 0.7 is not in the evidence. The implementer chose 0.7 because 0.5 happened to be a real value in the test catalog and would have passed.

## The guard that also rejected good sentences

The implementer then raised a concern. Even with dollars, “Settlement of $688.69 in week 3.” would still fail. The reason was a different check: the guard that stops the agent from proposing new credit terms, such as a counter-offer or a smaller loan. For USD text, once a `$` appears, every clause must match a narrow fact form such as “Settlement of $688.69.” Anything else around a dollar amount is treated as a possible proposal.

The easy move was to widen that pattern. The agent didn't, and I agreed. The guard exists because a monitoring note shouldn't suggest a new amount to the officer, and the case we were fixing was a sentence about past evidence. Loosening a safety check to make a journal sentence read better was the wrong trade. The fix went into the prompt instead.

The follow-up instruction contained a mistake of its own. It assumed that a fact sentence followed by a normal sentence, “Settlement of $688.69. Basis breach in week 3.”, would pass. The implementer tested it and reported that the premise was wrong: if any part of the text contains `$`, every clause must be a fact form, including “Basis breach in week 3.” The test was changed to pin what the code actually does, not what we'd expected.

| Text in one field | Result | Why |
| --- | --- | --- |
| `Basis breach in week 3.` | Pass | Week number from the evidence rows |
| `Week 3 ratio 0.7.` | Fail | 0.7 is not an evidence value |
| `Settlement of 68869 cents.` | Fail | Cents are not allowed in USD text |
| `Settlement of $688.69.` | Pass | One fact-form sentence |
| `Settlement of $688.69 in week 3.` | Fail | Extra words beside a dollar amount |
| `Settlement of $688.69. Basis breach in week 3.` | Fail | Same text, a non-fact clause |
| `Basis breach in week 3, ratio 79.8%.` | Pass | Week plus a percentage, no money |

## Making the prompt agree with the validator

The reviewer for this fix got one constraint I'd now write into every prompt change: *a prompt that tells the model to write something the validator rejects is a defect.* The reviewer ran the sentence check on every label the prompt lists (Settlement, Balance, Revenue, Sales, Deposit, Payment) in the `<Label> of $X.XX.` form and confirmed they pass. It also found two contradictions in our own wording. One line still said “Do not write week counts as digits” while another now said week numbers were allowed. And the prompt allowed money in fields where the guard would reject the result if anything else was written.

The final wording is about where money is allowed, not just how to format it. Why-now, outlook, the reasons, the alert summary and the officer check must use ratios, percentages and week numbers. Money may appear only in a signal text, and that text must be exactly one `<Label> of $X.XX.` sentence. The guard itself wasn't changed.

## What each check proves

We redeployed only the orchestrator, because the console doesn't run the investigation, and replayed the same seven loans. Stage ladders, alerts and the two-step contact for the one high-risk loan matched the first replay. Fallbacks dropped to 6 of 26 calls (23%), mostly in weeks where the stage rises and an alert is raised. I accepted the remaining 23% as a known limitation, and we recorded it in the deploy history instead of adding a third round of prompt edits that night.

The checks prove different things. The seven-case test proves the validator's boundary: weeks pass, cents and ungrounded numbers don't, and dollar amounts can't sit beside other words. The reviewer's probe proves the prompt asks only for text the validator accepts. Neither proves the model will comply; only the live replay measures that, on one run of seven scenes. The denominators are investigation calls, not loans, and the two runs didn't make the same number of calls. Unchanged ladders show that the fix didn't touch the decisions. The lower fallback rate shows that the journal now contains the agent's sentences more often.

## Takeaway

When a validator rejects most of an agent's output, find out which rule rejects which sentence before changing anything. Some rules can be adjusted, like letting the model cite week numbers from the evidence. Others, like the guard against proposing loan amounts, should stay strict, and the prompt should change instead. Then test the prompt against the validator, not just the model against the prompt.
