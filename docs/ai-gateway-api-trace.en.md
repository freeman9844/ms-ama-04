# We Were Already Using the Responses API. Why Did the Model Ask Us to Switch?

The model returned HTTP 400 and told us to use `/v1/responses`. I opened the [Python code](../src/agents/runtime.py) that had sent the request. Here was the call I was supposed to change:

```python
response = self._call(
    "POST", "/openai/v1/responses", body, conversation_id, throttle_retries=spec.throttle_retries
)
```

We were testing replacements for an analyst agent that drafts credit assessments. The existing model worked. Several candidates rejected the combination of function tools and reasoning on Chat Completions. Yet I couldn't find a call to Chat Completions in the code that ran the agent.

The clue was one argument to that call: `body`. It contained an `agent_reference`, a conversation ID and the next input. It didn't name a model deployment. **I was looking at the request that started an agent turn. The error described the request that ran the model.**

Those requests had different senders, different destinations and, as it turned out, different APIs. To find the setting that mattered, I had to follow the agent reference rather than the URL.

## Follow the reference to the next HTTP client

Our application asks Microsoft Foundry Agent Service to run a particular version of an agent. The analyst can look up monthly cash flows and supporting transactions before drafting an opinion. When it asks for a function, our application runs the handler and sends the result back into the conversation. A single assessment can involve several such exchanges.

On the first leg, the application is the HTTP client. On the next leg, Agent Service is the client. It uses the model configured on the agent definition to select a connection to Azure API Management (APIM), our AI gateway. That connection tells the service how to address the model.

Here's the path for one candidate, `gpt-6.2-sol`, reconstructed from the runtime and deployment configuration. I've left off hostnames and query strings. The two branches are alternatives, not successive calls or an automatic fallback.

```text
Application
    POST {foundry}/api/projects/{project}/openai/v1/responses
         (agent_reference + conversation + input)
    |
    v
Foundry Agent Service
    |
    +-- Before: gw-analyst
    |   POST {apim}/openai/deployments/gpt-6.2-sol/chat/completions
    |       -> APIM -> model: Chat Completions
    |
    +-- After: gw-analyst-v1
        POST {apim}/openai/v1/responses  (body: "model": "gpt-6.2-sol")
            -> APIM -> model: Responses
```

Notice the shared suffix `/openai/v1/responses` after the change. The application's [project endpoint](../infra/resources.bicep) already includes `/api/projects/{project}`. The first request goes there and identifies an agent by reference. The second goes to the **gateway** and identifies a model in the body. Log only the suffix and a correct trace can look like the same request twice.

Before the change, APIM received a Chat Completions request from Agent Service. It didn't take a Responses request from the application and translate it into Chat Completions. In fact, the application's request never went to APIM. That distinction ruled out two tempting fixes: changing the application's URL and adding a rewrite policy to the gateway.

## The deployment name moved from the URL to the body

In our [routing code](../src/agents/gateway.py), the agent definition's model field takes the form `<connection>/<deployment>`. The original value for this candidate was `gw-analyst/gpt-6.2-sol`. The part to the **left** of the slash determined how the part to the right would travel.

These are the relevant properties from the two [Foundry connections](../infra/modules/foundry/gateway-connections.bicep), with credentials and the deployment list omitted:

```bicep
// gw-analyst
target: 'https://${apimName}.azure-api.net/openai'
metadata: {
  deploymentInPath: 'true'
  inferenceAPIVersion: '2025-04-01-preview'
}

// gw-analyst-v1
target: 'https://${apimName}.azure-api.net/openai/v1'
metadata: {
  deploymentInPath: 'false'
  upstreamSurface: 'responses'
}
```

On the original connection, the deployment occupied a segment of the URL. On the new connection, Agent Service appended `/responses` to the target and sent the deployment as `model` in the JSON body. Adding `/v1` to the target alone would have left the deployment and API settings unexplained.

The receiving end had to agree. Under the APIM API with `path: 'openai'`, we kept the first POST operation and added the second. These are the [operation templates](../infra/modules/apim.bicep), relative to that shared prefix:

```bicep
// chat-completions
urlTemplate: '/deployments/{deployment-id}/chat/completions'

// responses
urlTemplate: '/v1/responses'
```

There was a less obvious dependency in the same file. Our token metric took its `model` dimension from the matched `deployment-id` parameter. Which value would that expression find in `/v1/responses`? There is no such parameter. The policy now checks for the path parameter and otherwise reads `model` from the body with `preserveContent: true`. That lets the backend still read the request.

The policy that measures prompt length also needed attention. It had to account for `instructions`, `input` and tool results in `output`, rather than looking only at `messages`. A route can work perfectly in a single-call test while the gateway measures the wrong thing. **When a field moves, look for every policy that reads it.** That turned out to be a more useful migration checklist than a list of URLs.

We changed the model reference to `gw-analyst-v1/gpt-6.2-sol` for this test. The routing rule selected the new connection only for the underwriting analyst and an explicit list of five deployments. Both connections used the same APIM product subscription and shared its token limit. The incumbent, `gw-analyst/gpt-5.6-sol`, stayed on the original route. We could test the new contract without moving every agent or allocating another token budget.

## What a 200 settled, and what it left open

The [first comparison](../eval/reports/compare-20261216T233751Z/compare.md) marked all six new candidates `incompatible`. In our evaluation code that label meant **zero completed assessments**. It said nothing about which HTTP status we received.

For the five GPT-6 candidates, the analyst requests combining function tools and reasoning hit the 400 on the Chat Completions route. The sixth candidate, `MAI-Thinking-1`, returned HTTP 200 responses on that route and still produced no assessment in 17 synthetic cases. A dashboard grouped by the evaluation verdict would have hidden the difference. A dashboard grouped by HTTP status would have made the sixth candidate look promising.

We then ran a [small probe](runbook/deploy-history.md) (`job-eval-178px1v`) through the new gateway operation with function tools and Code Interpreter. `gpt-6.2-sol`, `gpt-6-luna` and the incumbent `gpt-5.6-sol` returned 200. `MAI-Thinking-1` returned 400. The probe established that three deployments accepted that request. It didn't establish that the analyst could choose the right transaction, cite it accurately or revise a rejected claim.

For example, suppose an analyst says that a merchant's deposits fell in March. A successful model call might only ask for the monthly figures. The application still has to return them, the analyst has to use the right months, and the final draft has to support the statement. A successful tool request is a useful place to stop debugging an endpoint. It's a poor place to stop evaluating an analyst.

## The faster call and the cheaper assessment both lost

We put two candidates through the [full workflow](../eval/reports/job-eval-mwr34cq/report.md) on the Responses route. We kept the reviewer model fixed and compared them with a [previous run of the incumbent](../eval/reports/job-eval-vt80bia/report.md). Each run used 17 synthetic underwriting cases. Code checked the draft against the supplied evidence and policy constraints before an independent reviewer agent saw it. The analyst could revise the draft.

| Analyst | Assessments / cases | First drafts passing grounding | Review passes / cases with drafts | Foundry request p95 | Estimated USD / case |
|---|---:|---:|---:|---:|---:|
| `gpt-5.6-sol` (baseline) | 16/17 | 17/17 | 16/17 (94.1%) | 27.187 s | $0.134976 |
| `gpt-6.2-sol` | 7/17 | 12/16 | 7/16 (43.8%) | 11.066 s | $0.271890 |
| `gpt-6-luna` | 16/17 | 14/17 | 16/17 (94.1%) | 28.264 s | $0.010270 |

The two fractions starting with seven are deliberate. One case never produced a draft. Our [evaluator](../src/evals/suites/underwriting.py) counted it when measuring delivery across all 17 cases, but it had no draft to check for grounding or review. Only 16 cases entered those two denominators. Cost, by contrast, was spread over all cases attempted, including failures. The estimates use token prices without cache discounts, not billed amounts.

The p95 measures the **first leg** in the diagram: individual requests from the application to Foundry, not model inference alone or time to a completed assessment. The [meter](../src/evals/metering.py) groups these requests by model across the run. For the baseline and `gpt-6.2-sol`, that includes safety evaluation requests as well as underwriting requests. For `gpt-6-luna`, it includes only underwriting requests.

`gpt-6.2-sol` had the shortest p95, but it delivered only seven assessments and exceeded our cost ceiling of $0.269952 per case, twice the baseline. `gpt-6-luna` was much cheaper and matched the baseline review rate. It was the harder decision. Three first drafts failed grounding. All 17 ultimately passed grounding, but our [selection rule](../src/ops/model_compare.py) required every draft to pass on the first round too. We wanted to know how often the workflow depended on correction. A final pass rate alone would have erased that distinction. A second condition also held `gpt-6-luna` back: it ran only the reduced evaluation, so counterfactual consistency was never measured, and the [comparison](../eval/reports/compare-20261217T034807Z/compare.md) also recorded `needs_counterfactual` (a full confirmation run is required).

We [kept `gpt-5.6-sol`](../eval/reports/compare-20261217T034807Z/compare.md). These small runs compared different models on different routes. They cannot tell us whether Responses makes a given model faster, cheaper or more accurate. They did tell us which combinations we could evaluate and which met our requirements.

## What I would ask in the next architecture review

I would start with one failed turn and ask the team to write down **who sent each request, to which host, using which operation, and where the deployment name appeared**. Check the agent version and connection against the gateway operation that actually matched. Record identifiers and field names, not prompts, customer data or keys.

Then send the smallest request that still needs the features the application depends on. For this analyst, that means keeping a function tool and the reasoning setting together. Carry one tool result back into the conversation. A plain text greeting can succeed while testing neither the failing combination nor the return trip.

Finally, run representative cases and count how many usable outputs came back, how many needed correction, how long the work took and what each attempt cost. Decide the thresholds before seeing which model is cheapest.

When the error told us to switch APIs, the application was already using the right one. The change we needed was in the configuration of the **next client**. Finding that client got us past the 400. Following the request all the way to a usable assessment told us not to switch models.
