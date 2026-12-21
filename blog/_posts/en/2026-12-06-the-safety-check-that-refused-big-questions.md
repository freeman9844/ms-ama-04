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
[The last entry](../day-33/) ended with an operations baseline tag, a known-good state to come back to if the demo went wrong. On the afternoon of the 6th I opened a test application in the console and typed a question into the underwriting assistant on the decision tab:

> On [the application page URL], I asked the Underwriting assistant in natural language, 'the score agent recommened ?', and it gave the error 'This question cannot be answered.' Please debug this.

The assistant has two kinds of questions. The suggested chips are answered from data, with no model call. Free questions go to a model through our API gateway. Only the free ones were broken.

The API gateway here is Azure API Management (APIM). Every model call in this system goes through it, and at that choke point the gateway counts per-agent token limits, emits token metrics and runs a content-safety check. Why we put it there is in [the AI gateway ADR](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-010-ai-gateway.md). The flip side: when the gateway refuses, the model never even learns there was a question.

## The refusal came from before the model

The agent read the gateway logs first. The request never reached the backend. The gateway's [`llm-content-safety` policy](https://learn.microsoft.com/azure/api-management/llm-content-safety-policy) answered in 11 to 43 milliseconds with a 403, `ContentSafetyPolicyViolated`, and a message that said exactly what was wrong: "Request is too large to perform content-safety check." Our runtime maps any gateway refusal to `GatewayBlocked`, and the console shows that as "This question cannot be answered." So the polite message was hiding a size limit. It rhymed with [the scene three days earlier](../day-30/), where a tool's error gave the model nothing to fix. This time the screen's error gave a person nothing to go on.

Why size? Three days earlier, PR 57 had made free-question answers grounded: every request now carries the application snapshot plus 149 or more evidence facts. Even for a small case the user message was about 33,000 characters, and tens of thousands in general; a 12-month test case came to about 45,500. The last successful free question was just before that deploy, around 5 p.m. on the 3rd. All three free questions after it failed. Grounding the answers was the right call for quality, but it also moved another dial, request size.

The agent's first suspicion was the 10,000-character text limit of [Prompt Shields](https://learn.microsoft.com/azure/ai-services/content-safety/concepts/jailbreak-detection). Prompt Shields checks a prompt for jailbreak attempts, and in our policy it runs alongside four category checks: hate, sexual, self-harm and violence. We'd met that limit before. Long prompts had been blocked with the same 403, and the ADR records the fix: when `promptChars`, the total message length, exceeds 10,000, only Prompt Shields is switched off. So the policy already skipped Prompt Shields above 10,000 characters, and that wasn't it. The remaining category check had its own limit on total request size. Instead of guessing from the docs, it measured. With a temporary gateway subscription key for just the assistant's API, deleted afterwards, it sent requests of increasing size from inside the console container. 64,009 characters in total passed. 65,546 and above were refused, whatever the number of messages. One big message or several small ones made no difference, so the limit was on the total.

The fix was in the gateway policy: run `llm-content-safety` only when the prompt is 60,000 characters or less. In [`infra/modules/apim.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/apim.bicep) the existing check just got wrapped in one condition:

```xml
<choose>
  <when condition='@((int)context.Variables["promptChars"] <= 60000)'>
    <llm-content-safety backend-id="content-safety"
        shield-prompt='@((int)context.Variables["promptChars"] <= 10000)'>
      <!-- Hate, Sexual, SelfHarm, Violence, threshold 4 -->
    </llm-content-safety>
  </when>
</choose>
```

60,000 leaves headroom under the measured limit while keeping the existing agent requests checked; the largest agent request in the previous 30 days was about 52 KB, so nothing changes for them. Above that, the model deployment's own [default content filter](https://learn.microsoft.com/azure/ai-foundry/openai/concepts/content-filter) (`Microsoft.DefaultV2`) still applies, so big requests aren't unfiltered, just checked once instead of twice. The policy lives in infrastructure code, so it went out with the deploy window open and `azd provision`, which took 6 minutes 1 second; with the window closed again, the smoke test passed. To check it, the agent sent an 80,000-character request with a deliberately bad parameter. It got the backend's 400 instead of the gateway's 403, which meant it had reached the model. That was PR 77. The ADR, the threat model and the limitations doc also record the bypass: requests over 60,000 characters pass only the model filter, not the gateway check. It went down as a known limit rather than staying hidden.

## A warning that never ended

Later that afternoon I was looking at a loan's watch journal:

> Looking at [the loan page URL], the Medium warning keeps going. Shouldn't it be cleared next month if there are no issues?

The loan was for a snack-box seller. The watch journal is the screen that, after a loan goes out, re-reads the seller's settlements and sales every week and records which signals fired and what alert stage the loan is in. From week 5, its settlement reconciliation sat at about 0.39 against a floor of 0.95, so the strong "approval basis broken" signal fired every week. The rule for clearing a Medium alert is two signal-free weeks in a row, counted in weeks, not months. This loan never had one.

> Would it be a big change to clear it after a single signal-free week?

About ten files, the agent said, and this loan still wouldn't clear, because it never had even one quiet week. It also named the risks: incidents flapping open and closed, and a stage-2 counter that would reset. So the alert wasn't wrong. The journal just didn't show why it went on. I chose the smaller change:

> Show "same signal for N weeks in a row".

That was PR 79, a console-only change. The rule is simple. When the same signal runs unbroken for two weeks or more, that week's signal chip gets "N weeks in a row", and the header of an open incident shows the signal that's still running and for how many weeks. A week with no journal entry starts the count over. Five files changed: [`src/console/monitoring.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/console/monitoring.py), the page template, a translation file, tests and the demo script. Changing the clearing rule would have meant about ten files and the incident lifecycle.

After the deploy the agent checked the page's HTML and found "Approval basis broken · 24 weeks in a row". It said plainly that it hadn't opened a browser to look.

The same day another session made demo videos with a Korean subtitle bar, recording guides for each scenario, and an update to the deck, which went from 35 to 40 slides (PR 81 to 83). One of those PRs carried the real resource suffix in three docs, seven lines. It was masked before the merge.

## Takeaway

A friendly error message is also a place where causes hide. "This question cannot be answered." sounded like a content decision, but it was a size limit in a layer before the model. When the docs give one number and you suspect another, measure where the limit really is. A temporary key and a few requests of growing size were enough, and the key can be deleted afterwards. And after a big change lands, check whether what it grew, request size this time, now meets the limit of the next layer. And when a rule is right but looks stuck, sometimes the fix is to show the reason, not change the rule.
