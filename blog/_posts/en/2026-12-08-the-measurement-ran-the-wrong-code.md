---
layout: post
title: "The measurement ran the wrong code"
date: 2026-12-08 09:00:00 +0900
lang: en
ref: day-36
days: "2026-12-08 – 2026-12-09"
permalink: /en/day-36/
summary: "I asked why the credit-assessment step succeeded only 89.5% of the time. Overnight the agent built text-free diagnostics and measured. The first run deployed the old code, measured 59.8% anyway, and still told us something true: the failures were overload, not reviews."
---
In [the last entry](../day-35/), the review kept the items I hadn't picked, and I also asked what the setup costs a month. The 8th started with a review from a judge's point of view:

> /superpowers:brainstorming Please review everything from a judge's point of view.

Most of the findings were about evidence. The main part of the talk ran 47 minutes 41 seconds in the script, and there was no timed rehearsal on record. The human-review sample was still empty. The docs said the monthly cost was $822.74, while the bill said about $900. And the agent-step success rate in the evidence was 89.5%, against an SLO of 99%.

The day went to the presentation first. The agent made an English version of the deck, 40 slides with notes, translated in four parallel parts and then checked against the Korean original. That was PR 90, with 29 fixes to terms and translations. PR 91 rewrote the business case in my words: bank and card data alone aren't enough, so we judge with marketplace seller data, and four limits of the old way became this system's requirements. PR 92 put the dev diary first in the README's document map.

Late in the evening I came back to the numbers:

> In the A5·B7 evidence the agent-step success rate is 89.5% and the SLO is 99%, and the actual monthly cost differs too. Is there a way to improve this?

## Reading the 89.5% first

The agent didn't start with a fix. It first read how the 89.5% was counted. It was counted per attempt. In that run 9 of 48 applications failed review on their first credit assessment, 7 recovered on the second try, and 2 ended as failed. So the first-pass rate was 81% (39 of 48), and 95.8% (46 of 48) reached an underwriter. Then it found a defect. The field meant to hold the failure reason held only the word "The", because the helper that strips sensitive detail kept just the first word. We had a failure rate and no reasons.

Spelled out: the agent steps are transaction classification and credit assessment, and 89.5% meant 94 of the run's 105 attempts succeeded (48 classifications, 57 credit assessments). Within one credit-assessment attempt, the analyst (`gpt-5.6-sol`) writes and the reviewer (`gpt-5.6-luna`) checks for up to three rounds (`MAX_ROUNDS = 3`), and if it still doesn't pass there's one more attempt. So the same run reads as three numbers: the per-attempt success rate, the per-application first-pass rate, and the share that reached an underwriter. Five days after I wrote that [a dashboard has to say what it counts](../day-32/), the same question came back for an SLO number.

The "The" came from this function in [`metering.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/orchestrator/journey/metering.py):

```python
_DETAIL_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_.=-]*")

def safe_detail(detail: str) -> str:
    """Step records keep only an exception type or standard code (messages may carry source values)."""
    m = _DETAIL_TOKEN.match(detail.strip())
    return (m.group(0) if m else "error")[:DETAIL_MAX]
```

An exception name or a code like `review_not_passed` survives intact. But a failed credit assessment passed the sentence "The opinion did not pass grounding or independent review.", and its first token was "The". The guard meant to keep source values out had wiped out the reason too.

The cost gap turned out to be a matter of definition. The doc's fixed cost leaves out model usage, because that's counted per application. $896 on the bill minus $72 for models is about $824, effectively the $822.74 in the [cost model doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/cost-model.md). What the docs did miss were two other things: the SRE Agent, still on at roughly $292 a month, and December's rise to an average of $40.5 a day.

I chose to diagnose, fix and measure again, to correct the cost docs now and cut cost later, a $70 budget with one retry, and an automatic rule for what to fix: any rejection category with a share of 20% or more.

Those choices went into a [design doc](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/specs/2026-12-08-agent-step-slo-diagnosis-design.md) and an [implementation plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-12-08-agent-step-slo-diagnosis-plan1.md). The part of the design that stands out is its "anti-goals", things that count as failure even if they work technically. Don't raise the pass rate by loosening the reviewer. Don't drop or hide failed attempts from the numbers. Don't keep the raw rejection text in reports or logs, because even synthetic data can carry metric values; keep only categories and counts. The first is the same conclusion as [the day I weighed loosening the check against rewriting the prompt](../day-23/). The reviewer's rejections were sorted into six categories: summary, score, missing verdicts, claims, officer checks and review language.

The budget was written down too. The default path was two load runs ($20 guard each) and one quality evaluation ($5), $45 in all. Going as far as the second fix would add one more evaluation and one more load run, for a ceiling of $70.

## The run that measured main

Overnight the agent worked task by task with a reviewer after each one. Each review round now records rejection categories and failure codes, never the text. Each attempt is kept in the application document, not overwritten. And the operations report gained a credit-assessment diagnosis section. The cost doc fix became PR 93, the instrumentation PR 94.

The first live run came back at 59.8%. Then the agent noticed it wasn't measuring the new code at all. It had run our operations CLI from the worktree, but the shared virtual environment's editable install pointed at the main checkout's source. The CLI's `ROOT` was main, so it built and deployed main, without the instrumentation. The run was invalid.

The cause was one line. The deploy tool works out the repository root from its own file location ([`src/ops/deploy.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/deploy.py)):

```python
ROOT = Path(__file__).resolve().parents[2]
```

An [editable install](https://setuptools.pypa.io/en/latest/userguide/development_mode.html) doesn't copy the package; it points at the source where it was installed. The install pointed at the main checkout, so `ops.deploy`'s `__file__` was main's file, and `ROOT` was main even when the command ran in a [worktree](https://git-scm.com/docs/git-worktree). The image build context came from there as well. There was no error. The deploy succeeded; it was just different code. Like [the measurements that stopped at a budget](../day-25/), whose remaining results looked like a sample but were whatever happened to come first, this number wasn't what it looked like.

It still taught us something. The application logs showed why it failed: 59 model timeouts from overload (424), 11 connect timeouts, and 18 token-limit refusals from the gateway. The 424s were `RequestTimedOut` from the Foundry model gateway, the connect timeouts were client-side `httpx.ConnectTimeout`, and the token limits were APIM's `OpenAITokenLimitExceeded`. Put 48 applications in at once and analyst calls pile up; three layers each said "not now" in their own way. The failures were infrastructure overload, not reviews rejecting the analysis. 25 of 74 credit assessments succeeded, and 23 applications never reached the queue. AI cost was $6.76.

The [deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md) now says to run these two lines first when deploying from a worktree:

```powershell
$env:PYTHONPATH="$PWD\src"
python -c "import ops.deploy as d; print(d.ROOT)"
```

If the printed path isn't the worktree, don't deploy. The second run, with the right code, came back at 100% (96 of 96), p95 2.6 minutes, 48 of 48 passing the first time and reaching an underwriter. Of the 23 review rounds that had problems, 18 (78.3%) rejected claims and 15 (65.2%) rejected the summary, both over the 20% rule. Only one round (4.3%) failed the grounding check. The metrics most often cited by rejected claims were the revenue trend (`revenue_trend_ratio`, 8 times) and the requested amount (`requested_amount_cents`, 7). Without any raw text, we could now tell which metrics to look at. AI cost was $12.60, about $0.26 per application, an upper bound that ignores the cache discount.

The agent was careful with the 100%. Three runs had given 89.5, 59.8 and 100. With 48 applications per run, that's a trend, not a guarantee.

## Takeaway

Before you trust a measurement, check which code it measured. A tool that finds its own root through an editable install can quietly deploy another checkout. Still, don't throw the invalid run away until you've read its logs. Ours told us the real enemy was overload, which is where the next fix came from. And if something filters your failure reasons, look at what it actually keeps at least once. "The" hid nothing, and told us nothing either.
