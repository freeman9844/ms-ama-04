---
layout: post
title: "The safety check that refused big questions"
date: 2026-12-06 09:00:00 +0900
lang: en
ref: day-34
days: "2026-12-06"
permalink: /en/day-34/
summary: "The underwriting assistant answered every free question with \"This question cannot be answered.\" The model never saw them. A content-safety check in the gateway refused requests above about 64,000 characters, and three days earlier we'd made every question that big."
---
So there would be a known-good state to come back to if the demo went wrong, [the last entry](../day-33/) ended with an operations baseline tag. On the afternoon of the 6th I opened a test application in the console and typed a question into the underwriting assistant on the decision tab:

> On [the application page URL], I asked the Underwriting assistant in natural language, 'the score agent recommened ?', and it gave the error 'This question cannot be answered.' Please debug this.

The assistant has two kinds of questions. The suggested chips are answered from data, with no model call. Free questions go to a model through our API gateway. Only the free ones were broken.

## The refusal came from before the model

The agent read the gateway logs first. The request never reached the backend. The gateway's `llm-content-safety` policy answered in 11 to 43 milliseconds with a 403, `ContentSafetyPolicyViolated`, and a message that said exactly what was wrong: "Request is too large to perform content-safety check." Our runtime maps any gateway refusal to `GatewayBlocked`, and the console shows that as "This question cannot be answered." So the polite message was hiding a size limit.

Why size? Three days earlier, PR 57 had made free-question answers grounded: every request now carries the application snapshot plus 149 or more evidence facts. Even for a small case the user message was about 33,000 characters, and tens of thousands in general. The last successful free question was just before that deploy. All three free questions after it failed.

The agent's first suspicion was the 10,000-character text limit of Prompt Shields. But the policy already skipped Prompt Shields above 10,000 characters, so that wasn't it. Instead of guessing from the docs, it measured. With a temporary gateway subscription key, deleted afterwards, it sent requests of increasing size. 64,009 characters in total passed. 65,546 and above were refused, whatever the number of messages.

The fix was in the gateway policy: run `llm-content-safety` only when the prompt is 60,000 characters or less. Above that, the model deployment's own default content filter still applies, so big requests aren't unfiltered, just checked once instead of twice. The provision took six minutes and the smoke test passed. To check it, the agent sent an 80,000-character request with a deliberately bad parameter. It got the backend's 400 instead of the gateway's 403, which meant it had reached the model. That was PR 77.

## A warning that never ended

Later that afternoon I was looking at a loan's watch journal:

> Looking at [the loan page URL], the Medium warning keeps going. Shouldn't it be cleared next month if there are no issues?

The loan was for a snack-box seller. From week 5, its settlement reconciliation sat at about 0.39 against a floor of 0.95, so the strong "approval basis broken" signal fired every week. The rule for clearing a Medium alert is two signal-free weeks in a row, counted in weeks, not months. This loan never had one.

> Would it be a big change to clear it after a single signal-free week?

About ten files, the agent said, and this loan still wouldn't clear, because it never had even one quiet week. It also named the risks: incidents flapping open and closed, and a stage-2 counter that would reset. So the alert wasn't wrong. The journal just didn't show why it went on. I chose the smaller change:

> Show "same signal for N weeks in a row".

That was PR 79, a console-only change. After the deploy the agent checked the page's HTML and found "Approval basis broken · 24 weeks in a row". It said plainly that it hadn't opened a browser to look.

The same day another session made demo videos with a Korean subtitle bar, recording guides for each scenario, and an update to the deck, which went from 35 to 40 slides (PR 81 to 83). One of those PRs carried the real resource suffix in three docs, seven lines. It was masked before the merge.

## Takeaway

A friendly error message is also a place where causes hide. "This question cannot be answered." sounded like a content decision, but it was a size limit in a layer before the model. When the docs give one number and you suspect another, measure where the limit really is. And when a rule is right but looks stuck, sometimes the fix is to show the reason, not change the rule.
