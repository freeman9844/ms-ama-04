---
layout: post
title: "A fence, a removal, then three loans"
date: 2026-12-19 09:00:00 +0900
lang: en
ref: day-45
days: "2026-12-19"
permalink: /en/day-45/
summary: "A review just before the merge found a gap in pause: a withdrawal or timer could slip in between the final check and the namespace delete. A fence closed it. After 31 minutes of running the fence live, Durable Functions and its leftover resources were deleted, and the record says plainly that there is no way back. To finish, three representative sellers went through the real path again: application, approval or decline, and a 26-week replay."
---
[The last entry](../day-44/) ended with autoscaling finding the gateway limit first and a cap going on the analysis worker. The rest of that day, from afternoon into night, went to wrapping up the branch.

## The last review before the merge

Before merging, I had the whole branch reviewed once more, and the review found a gap in pause. Pause does a final check that the queues and the outbox are empty, then deletes the namespace. But the one-minute job keeps running the whole time. If, in the few minutes between the check and the delete, the job sends a withdrawal command or a deadline timer to the bus, that message disappears with the namespace. A consent withdrawal quietly vanishing is the one thing this project most needs to avoid.

So a fence went in. Pause now has two stages.

1. DRAINING: Turn off producers such as console writes and the workers, and drain the queues and the outbox.
2. FENCED: Stop the one-minute job from sending to the bus and wait for runs that started before the fence to finish. Check again, then delete.

Messages created after the fence stay in the Cosmos outbox and are sent after resume. If the dead-letter queue holds even one message, pause refuses, because an officer's decision could be sitting there.

A dead-letter queue (DLQ) is where messages go after failing delivery a set number of times ([Service Bus DLQ](https://learn.microsoft.com/en-us/azure/service-bus-messaging/service-bus-dead-letter-queues)); here, after 10 failures. Deleting the namespace deletes the DLQ with it, so pause only proceeds past one with `--discard-dlq`, when a person has confirmed it can be thrown away. The fence runs on two environment flags. `SERVICEBUS_DRAINING=true` turns off the producers, and once the queues are empty `SERVICEBUS_FENCED=true` takes the bus connection away from the one-minute job. A failure, a timeout or Ctrl+C before the delete sets both back to `false`, so nothing is left half closed.

The same commit made the outbox check stricter. Pause runs the one-minute job once as `outbox-pending` to count what's left in the outbox, and it used to treat Succeeded as zero. An image that prints nothing and exits Succeeded would give a false "zero". Now [`src/ops/lifecycle.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/ops/lifecycle.py) requires the `OUTBOX_PENDING n` line in the logs and checks that status and number agree.

```python
left, dead = _scan(az, group, namespace)   # active/scheduled left, DLQ
if dead and not discard_dlq:
    raise OpsError(f"pause refused: dead-lettered messages {', '.join(dead)}. ...")

pending = int(result_line(..., OUTBOX_PENDING, ...))  # OpsError if the line is missing
if (status == "Succeeded") != (pending == 0) or pending < 0:
    raise OpsError(f"outbox check job {execution} is {status} but {OUTBOX_PENDING} {pending}.")
```

Because messages are written to the Cosmos outbox first and sent later, the [transactional outbox pattern](https://learn.microsoft.com/en-us/azure/architecture/databases/guide/transactional-outbox-cosmos), a withdrawal created after the fence waits instead of vanishing.

The PR's CI caught two things. `azure-servicebus` was missing from the dev dependencies, and the base image showed 9 HIGH CVEs even though it was already the latest tag. Adding `tdnf upgrade` to 6 Dockerfiles fixed that. The PR merged at 19:38: 163 files, +32,596/−904 lines.

## Running the fence for real

After asking for the status, I said:

> Go ahead with the next steps.

From the agent's options, I picked the deploy, a pause rehearsal, cleaning up the test applications, and removing Functions (T17). The deploy started at 19:51 and passed smoke. The three test applications left over from the load run were closed too: one ended with no decision via its deadline timer, one was withdrawn, and one was declined.

At 20:24, the pause with the fence ran live for the first time.

| Stage | Time | Duration / note |
|---|---|---|
| DRAINING provision | 20:25–20:31 | 5 min 39 s |
| Drain | \~20:37 | outbox 0 (20:34:18) |
| FENCED provision | 20:37–20:44 | 6 min 51 s |
| Final provision | 20:49–20:55 | 5 min 38 s |
| Namespace deleted | 20:55 | dead letters 0 |

It took 1,856 seconds in all, about 31 minutes. The one-minute job used the bus through its 20:42 run and ran without it from 20:43. No run failed.

Whether the fence really held was checked against the one-minute job's execution history. A Container Apps Job keeps the template, environment variables included, for each execution. Runs from 20:36 to 20:42 had `SERVICEBUS_ENABLED=true` and a Service Bus address, and the last run before the fence ended at 20:42:21. Runs from 20:43 had `SERVICEBUS_ENABLED=false` and an empty address. Pause waited for that last run to finish before checking the queues again and deleting. It took about twice the morning's 907 seconds because of the extra provision. The fence isn't free, but it's time spent once on an evening with no demo, and that's affordable. Resume (20:57:47) took 444 seconds and passed smoke at 21:05.

## Deleting the way back

Now it was time to delete Functions. As the design said, nothing was deleted before the load run passed, and it was written down that rollback was only possible until the delete. The T17 PR is 95 files, +602/−3,949 lines. It deleted `function_app.py` and the orchestration, the Functions Bicep, the cutover commands, the Private Endpoints for queues and tables, the Cosmos leases container, and the Private DNS definitions.

Here too a code review caught something. The console's system status screen and one alert were still watching the deleted Functions app. Left alone, the status badge would have stayed gray forever. Both now watch the workers and the one-minute job, and the PR merged at 22:03.

The deploy finished and passed smoke at 22:14, but a Bicep incremental deploy doesn't delete resources that drop out of the template. From 22:19 to 22:29 I deleted them by hand.

- The Function app, its Private Endpoint and its plan
- 14 storage queues, 3 task hub tables and 4 containers
- 6 role assignments, the Cosmos leases container, and 3 Private DNS zones
- One old alert

For the alert, `scheduled-query delete --yes` failed with an EOFError, so it went with `az resource delete`. Smoke passed after cleanup too, at 22:30.

Bicep's default [deployment mode](https://learn.microsoft.com/en-us/azure/azure-resource-manager/templates/deployment-modes) is incremental, so resources missing from the template are left alone. Complete mode, which deletes everything not in the template, was too risky, so the list of things to delete went into the [deploy runbook](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy.md) in order, and they were deleted by hand.

The list is long because Durable Functions keeps its state in Azure Storage. Under a [task hub](https://learn.microsoft.com/en-us/azure/azure-functions/durable/durable-functions-task-hubs) it creates four control queues (`lending-control-00`\~`03`), one work-item queue (`lending-workitems`), three history, instance and partition tables, and a lease container. Add 9 old queues, the containers that held the Functions deployment package and secrets, and the Private DNS zones for queues, tables and Functions. Some things stayed: the blob Private Endpoint, which still has users, a new alert on runtime exceptions, and the Functions subnet, which is due to go in the next Bicep change.

There's no rollback to Durable anymore. Going back would mean redeploying from the commit before the merge, and that path wasn't rehearsed. The operations docs say so as it is.

## Three representative sellers, end to end

Smoke had passed, but the path a user actually takes hadn't been checked yet.

> Test with the representative cases and check that application, decline, the post-loan 26-week replay and so on work properly.

The agent answered in English, so I sent one more line.

> Please always answer in Korean.

From 22:58 to 23:10, through the App Gateway and the console demo login, three sellers went down the same path [one loan had been followed through end to end six days earlier](../day-41/).

| Seller | Intake → officer queue | Policy codes | Decision | 26-week replay |
|---|---|---|---|---|
| Snack box seller (opportunity) | 165 s | R103, R107, R108, S003 | Approved | 206 s, 26/26 weeks, 1 alert around week 7, no stop or missed payment |
| Vitamin seller (hidden risk) | 72 s | R107, R108, R112 | Declined with a reason | — |
| Bakery seller (ordinary eligible) | 154 s | R107, R108 | Approved | 92 s, 26/26 weeks, no alerts or misses |

The snack box seller's approval and the vitamin seller's decline showed on screen within 5 seconds of the decision. There were no errors and no steps fixed by hand. The three cases were left in the console lists.

The times in the table come from polling status every 10 seconds and decisions every 5, so they're approximate to that grain. The policy codes split by seller too. All three got the same two common codes; the opportunity seller also got R103 and S003, and the hidden-risk seller got R112. Even with the whole runtime swapped out, each of the three paths reached the conclusion it was meant to. The record is in the [deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md).

Last thing that day, I asked for the README to be updated to the new structure, and it merged at 23:50.

## Takeaway

Deletion can't be undone, so order is everything. Nothing was deleted before the load run passed, and after the delete, the fact that there's no way back was written down, not hidden. A fence is a way of asking what can slip into the few minutes between the last check and the delete. The review asked that question, and 31 minutes live answered it. And after swapping the whole structure, the surest check wasn't 34 smoke tests. It was three real loans going from start to finish down the path users take.
