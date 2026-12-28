# If the AI Agent Never Responds, What Do You Delete?

[한국어판](foundry-deletion.md)

Suppose an applicant withdraws consent after an AI agent has analyzed their cash flow. You delete the conversation. If the agent ran Python to check the numbers, what happens to the environment where it ran?

## One assessment, two places to check

We tested this design with synthetic loan applications.

![Azure Functions records Foundry conversation and container IDs in Cosmos DB.](diagrams/foundry-deletion.drawio.png)

Our Azure Functions app created a **conversation** in Microsoft Foundry for messages and replies. It knew the conversation ID before sending any case data.

### Where does Code Interpreter run the calculation?

[Code Interpreter](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/code-interpreter) runs Python written by the agent. The code runs in a **container**, an isolated workspace managed by Foundry, separate from our Azure Functions app.

Suppose monthly net cash flow was $1,200, −$300 and $900. The agent could write Python to calculate the average and count negative months. Code Interpreter would run it and return `600` and `1`. The agent could then explain: “Net cash flow averaged $600, but outflows exceeded inflows by $300 in the second month.”

The conversation holds the reply. The container processes the figures and may also hold files, such as a chart the agent generated. **Verifying that the conversation is gone tells us nothing about the workspace.**

We configured Foundry to create containers on demand. Our app read the container ID from tool activity in the Responses API output and recorded both IDs in Azure Cosmos DB for cleanup when consent ended. **One ID was known before the request. The other depended on the response.**

## What a successful retry can't tell you

In one test, the first call returned HTTP 424. We traced it to a downstream 500. The retry succeeded and we got the assessment. But when we ended consent, cleanup stayed pending. Had Code Interpreter created a container before the first call failed? The error didn't tell us.

A retry can replace the answer. It can't reconstruct the first attempt's tool activity.

We marked each attempt that might still add resources to the deletion list. The first attempt's marker remained because we couldn't confirm the list was complete.

Even after a successful delete, we checked that the conversation was gone. But verifying every deletion still left one question: **did we list everything we needed to delete?**

So we tried to reconstruct the list.

## Our expiry check kept a container alive

For one older record, scanning roughly 7,300 containers took about four and a half minutes. Other tests shared the project, so creation times alone couldn't reliably tie a container to an attempt.

Then we found 16 containers that the list still showed as `running` well after we expected them to expire. When we fetched them individually, they reported `expired`. We changed the cleanup job to check individual candidates.

In a later test, a different problem surfaced. The job ran every five minutes. When it fetched a container **before** its idle period had elapsed, we saw `last_active_at` advance. After the 13:45 check, the timestamp read 13:45:12. Our check for inactivity was itself activity.

We delayed individual reads until the last activity time plus the configured idle period and a safety margin. That let the blocked cleanup finish. I wouldn't assume every read on every Foundry deployment behaves this way. I'd test it before building an expiry monitor around it.

But even a perfectly accurate inventory would have left us with a harder question: **which of these containers belonged to the failed request?**

## Give the agent a destination you already know

Here's how we reordered the calls for one attempt.

```text
Before
App -> Foundry     Send data; use automatic allocation
App <- Foundry     Read container ID if available
App -> Cosmos DB   Record ID for cleanup

After
App -> Foundry     Create an empty conversation and container
App -> Cosmos DB   Check consent and record both IDs
App -> Foundry     Send data to that conversation, specifying that container
```

The part that made this practical was [Structured Inputs in Microsoft Foundry](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/structured-inputs), a preview feature when we tested it. We could bind a tool to a different container on each run without creating a new agent version for each applicant.

We declared `container_id` as a required string in the agent definition. The Code Interpreter tool referenced it like this:

```json
{"type": "code_interpreter", "container": "{{container_id}}"}
```

Then we supplied the value in the body of each `/responses` call. These are the two relevant fields, with illustrative IDs:

```json
{
  "conversation": "conv_example",
  "structured_inputs": {"container_id": "cntr_example"}
}
```

Before relying on this, we asked the agent to actually run code. On both calls, the `code_interpreter_call.container_id` in the output matched the ID we supplied. We repeated the test through Azure API Management with the same result. Omitting the required input returned HTTP 400. We wanted a visible failure if a caller forgot the ID, rather than a successful run in an environment we hadn't recorded.

## What if the database write fails?

The rule we enforced in the application was simple: **no confirmed record, no data transfer**.

We stored both IDs on the consent document in Azure Cosmos DB. We read the document, checked that consent was active, and used its ETag, a version identifier, to make the update conditional. If someone withdrew consent between the read and the write, the old version wouldn't match. We had to read the document again and recheck consent. If we couldn't confirm registration, we stopped before sending the case data and tried to remove the empty resources.

That conditional write protects one document. It doesn't make Cosmos DB and Foundry a single transaction. A withdrawal can still arrive after registration while a request is in flight. That's why we kept the attempt marker and tracked cleanup separately.

Here's the exercise I would take to a design review. Stop the worker at each boundary and give a replacement worker only the durable records.

| Where it stops | What the replacement worker can establish |
|---|---|
| After creation, before registration | An empty resource may be left behind, but this path hasn't sent the case data. |
| Registration failed or its acknowledgement was lost | The write may need checking. The application hasn't sent the data. |
| After sending data, before receiving a result | Both intended destinations are on record. Cleanup can proceed by ID once it's safe, without the missing response. |
| During deletion, before confirmation | The target is known. Leave it pending and retry verification rather than declaring success. |

We still checked responses for unexpected container IDs. And we didn't automatically clear old attempts that predated registration. The new ordering couldn't retroactively tell us where an earlier request had run.

## The cost of knowing in advance

We now create a container even when the agent never chooses Python. That adds a remote operation up front and a resource to clean up. For a tool that's rarely used, I'd weigh that overhead against the need to account for every possible destination.

In one post-deployment test, the application confirmed cleanup in 20 seconds. Our earlier recovery process had a configured 30-minute wait before investigating a failed attempt. Those aren't comparable latency measurements. And application-level confirmation says nothing about physical erasure across a provider's infrastructure or regulatory compliance. The deployments and live reconciliation that led to this design are recorded in the 2026-12-10\~11 consent-fence sections (PR #105\~#109) of the [operations log](runbook/deploy-history.md#2026-12-10-동의-펜스-대조pr-105-106), written in Korean.

What changed was the question we could answer without a successful model call. If the worker disappeared immediately after sending the request, another worker could still name the conversation and container to check.

I used to ask what we'd do if an agent call timed out. Now I ask a second question: **if the answer never comes back, what else did we expect to learn from it?**
