# The AI Benchmark That Measured Nothing

*Why agent evaluations need evidence of execution*

We created 152 sandboxes and deleted all 152 successfully. Between those two operations, how many times did our AI analyst ask a sandbox to run Python?

**Zero.**

That number wasn't in the results table I looked at first. That table said the smaller model's review pass rate had dropped by 11.8 percentage points with Azure Container Apps Sandbox. Its p95 analysis time was also 25.6% shorter. I could already picture the question at an architecture review: was the speed worth the loss in quality?

We had no business answering that question. We had measured how long the analyst took and how often its work passed review. We had measured the time to create and delete the environments. What we hadn't measured was the one thing we wanted to compare: how the two runtimes performed **when the agent ran code**.

The most useful result of four evaluation runs and an estimated $32.95 in model usage was a change in how I read an AI benchmark. Before I look at the score, I want to see one trace in which the component under test actually did the work.

## The branch we thought we were testing

Our analyst drafts a credit assessment for a human loan officer. It can retrieve cash-flow metrics, look up individual transactions and check how a merchant's settlements reconcile with deposits. It can also write and run Python if it needs a calculation that those tools don't provide.

We wanted to know whether to move that last capability from Microsoft Foundry Code Interpreter to Azure Container Apps Sandbox. In one configuration, Foundry offered the built-in `code_interpreter` tool. In the other, we exposed a function called `run_python`. If the model requested it, our application would send the code to the sandbox and return the result to the conversation.

The [agent definition](../src/agents/underwriting_specs.py) changed one tool in the list. The [application runtime](../src/agents/runtime.py) opened the corresponding environment **before** asking the analyst what it wanted to do. That order matters.

```text
ANALYST_CODE_RUNTIME     Prepare environment     Offer tool
  foundry  ------------> Foundry container ----> code_interpreter --+
  sandbox  ------------> ACA Sandbox ----------> run_python --------+
                                                                  |
  Analyst chooses on each turn <----------------------------------+
    +-- Read evidence  (observed)
    +-- Run code       (not observed)
    +-- Return draft   (observed)
```

The analyst could read evidence several times before returning a draft. It didn't have to visit the middle branch. A successful sandbox creation told us that the application was ready to run Python. It told us nothing about what the analyst would choose.

Consider a request to explain why a merchant's cash position weakened. `get_monthly_series` already returns monthly cash flow, `get_settlement_summary` returns reconciliation metrics, and `query_transactions` supplies the entries behind a claim. An analyst might have everything it needs after those calls. Skipping Python would be a perfectly reasonable way to complete the assignment.

That was the mismatch. We had given the analyst a task that rewarded a well-supported explanation. We had given ourselves an experiment that required a calculation. Only one of those requirements was in the assignment.

## Three places to look for a tool call

We alternated Foundry and Sandbox twice, using the same evaluation image. Each run included 17 synthetic underwriting cases for each of two analyst models, along with other evaluation suites. All four runs finished without hitting the evaluation budget. No underwriting run reported an unavailable analyst.

To understand what actually ran, we compared three records. Each answered a different question.

**1. What did we configure?** The evaluation job's `ANALYST_CODE_RUNTIME` value matched the intended runtime in all four runs. That ruled out a simple deployment mistake. It didn't prove the agent had received the intended tool.

**2. What did the agent see?** In Application Insights, we inspected the tool definitions on Foundry's `invoke_agent` spans. Every analyst span we examined listed the expected computation tool. Had we stopped there, we could have reported 100% coverage for both configurations.

**3. What did the agent request?** We looked at the tool calls in the analyst's `chat` outputs, not the list of tools in its input. Here is the [count by run](../eval/reports/sandbox-compare-20261219/metrics.json).

| Run | Configuration | Analyst conversations | Spans listing expected tool / `invoke_agent` spans | Computation calls observed |
|---|---|---:|---:|---:|
| 1 | Foundry | 71 | 559/559 | 0 |
| 2 | Sandbox | 73 | 574/574 | 0 |
| 3 | Foundry | 66 | 532/532 | 0 |
| 4 | Sandbox | 79 | 600/600 | 0 |
| **Total** | | **289** | **2,265/2,265** | **0** |

A conversation can span multiple turns, and an assessment can require another draft. The 2,265 spans weren't 2,265 independent tests. We grouped analyst activity by `gen_ai.conversation.id` and counted 289 conversations. Across them, we saw calls to all four evidence tools, including 1,117 requests for `query_transactions`. We saw none for `code_interpreter` or `run_python`.

Those other tool calls were a useful check: we weren't looking at an empty stream. They didn't prove that a built-in tool and an application function would leave identical traces. For a repeatable benchmark, I'd first run a known calculation through **each** integration and verify where its invocation and result appear. If a known call disappears from telemetry, the honest label for that path is *unknown*, not *unused*.

We did have a separate [Sandbox timing test](../eval/reports/sandbox-compare-20261219/compare.md). An operator's workstation submitted 15 Python calculations. All exited successfully, with a p95 of 189 ms. That's evidence that Sandbox could execute those scripts from that client. It isn't evidence that the analyst used it. Adding those 15 calls to the agent evaluation would have answered a different question.

## Why we kept Foundry without declaring it the winner

The review scores still mattered. We had to decide whether to change the default. Our rule allowed a drop of at most five percentage points in review pass rate, applied separately to each model configuration. Each column below combines two runs of the same 17 cases per model.

| Analyst | Foundry configuration | Sandbox configuration | Difference in percentage points |
|---|---:|---:|---:|
| `gpt-5.6-sol` | 32/34 | 33/34 | +2.94 |
| `gpt-5.6-luna` | 33/34 | 29/34 | −11.76 |
| Both models | 65/68 | 62/68 | −4.41 |

Pooling the models would have put the change inside the limit. Looking only at the incumbent analyst, `gpt-5.6-sol`, would have suggested an improvement. The smaller model missed the threshold. Its first two runs, one on each configuration, both passed 16 of 17 cases. In the second pair, Foundry passed 17 and Sandbox passed 13. Four cases in one run accounted for the entire gap.

And the apparent speedup? For the smaller model, p95 fell from 35.216 to 26.202 seconds. We timed each analyst conversation from the first `invoke_agent` span's start to the last one's end. That interval included the time spent retrieving evidence. It excluded environment creation and deletion. It contained no observed Python execution to time.

We [kept Foundry as the default](../eval/reports/sandbox-compare-20261219/compare.md). The proposed configuration hadn't cleared our release criteria. That decision didn't require us to explain why the scores differed. With only two runs per configuration, we couldn't separate ordinary model variation from the possible effect of showing the model a different tool description. We certainly couldn't attribute four failed reviews to Python running in a sandbox.

**A release decision and a causal claim need different evidence.** We had enough evidence to decline the switch. We didn't have enough to rank the execution engines.

## Give the benchmark a way to say “not measured”

I would now split the original question into two tests. They can use the same agent and the same data, but they shouldn't share a success criterion.

**Does the workload need this capability?** Give the agent representative tasks and let it choose its tools. Count the conversations in which it requests computation, including failed attempts. Keep the conversations that skip it in the denominator. In this test, zero is an informative result. It tells us to examine how often these particular tasks need a runtime we're preparing in advance. It doesn't tell us how often a different workload would need one.

**How well does the capability work when exercised?** Give both paths a small, identical calculation with a known answer. For example, take four monthly cash-flow values of 80, 120, 80 and 120. Ask the agent to use the assigned computation tool to calculate the population coefficient of variation and cite the result in its assessment. The mean is 100, the population standard deviation is 20 and the answer is 20%.

That example is deliberately easy enough to solve without Python. A correct answer with no tool call should pass the arithmetic check and fail the execution check. A tool call that returns an error counts as an attempted execution, not a successful one. A successful result that never makes it into the assessment exposes a third failure. These are proposed checks, not additional results from our four runs.

For each test case, I'd retain the case ID, conversation ID, tool name, call ID where available, completion status and a check against the expected result. I'd correlate those records with the final assessment rather than storing raw prompts or generated code. If either runtime has no verified executions, I'd report **“runtime comparison: not measured”** instead of a speedup. One verified execution on each side is enough to start collecting samples, not enough to declare a winner.

The question I wish I'd asked before starting all four runs was simple: *If we removed the ability to execute Python but left the tool description in place, which test would fail?*

For our observed workload, I couldn't point to one. That was the missing benchmark.
