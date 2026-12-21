---
layout: post
title: "When security blocks the demo, how much do I switch off?"
date: 2026-11-01 09:00:00 +0900
lang: en
ref: day-06
days: "2026-11-01"
permalink: /en/day-06/
summary: "The officer console's login was blocking my own demo, so I asked for it to be switched off. What helped was how narrowly the agent did it, and that it wrote down the way back."
---
[The last entry](../day-05/) ended with one request opening three folders in a single day, and with the main attempt taking one application on real Azure all the way to "approved." On this day three folders were moving again: the main attempt, Attempt 3, and Attempt 5, which started from scratch around noon. In the main attempt, the officer console's login was blocking the demo. What I wanted to show was what happened after sign-in, not how sign-in worked, so I had to sort out which control could be switched off, which access restrictions still mattered, and what had to be reversible afterward. Reading the records back, each folder made a different trade between security and getting something on screen.

## The console was live; what was left was clicking through it

In the main attempt, the morning's job was the officer console: the screen where a credit officer reviews an application and decides. On paper it was well guarded. Entra ID login with three app roles (CreditOfficer, CreditManager, Auditor), plus an IP allow list.

The login piece was Container Apps' built-in authentication, usually called "Easy Auth" ([Learn](https://learn.microsoft.com/azure/container-apps/authentication)). The platform enforces sign-in in front of the app and passes the signed-in user to it in request headers, so the app doesn't implement login itself. App roles are roles defined on the Entra app registration and assigned to users ([Learn](https://learn.microsoft.com/entra/identity-platform/howto-add-app-roles-in-apps)). Even the app registration and role assignment were in code, through the Bicep Graph extension ([`infra/modules/console-auth.bicep`](https://github.com/freeman9844/ms-ama-04/blob/main/infra/modules/console-auth.bicep)).

Before writing the plan, the agent probed and reported that one way of wiring login through a managed identity was still unofficial, and that a documented alternative used ID tokens only, with no client secret. From its approval prompt I picked a minimal scope and the ID-token login. By 10:38 a.m. the plan was committed: seven tasks, 517 passing tests, and eleven review points, among them CSRF, XSS and "IP fail-closed." I chose to run it inline in the same session, with a real deploy.

By 11:32 a.m. the console was live, and the smoke test had passed all 25 checks. One of them confirmed that an anonymous request gets sent to the Entra login screen. What was left was the part only I could do: open it in a browser, log in, submit an application, make a decision.

## A screenshot and a checklist

I didn't describe the problem in words. I pasted a screenshot and asked:

> "When I try to log in, this screen comes up. What should I do?"

The screen was an admin approval page. The agent granted the login permissions (openid, profile, email) directly to my own account. It noted that the grant covered one account: mine. Then it gave me a six-item checklist, which I answered through the approval form. Login: success. The page that shows my roles: `{"detail":"Not Found"}`. Submitting a new application: failed, with the browser saying I didn't have permission to view the page. The last three items: unchecked.

## A fixed login, stalled infrastructure, and a screen with no model

**The login was fixed, and the button still didn't work.** At 11:40 a.m. the agent explained the first wall. The tenant blocks users from consenting to apps on their own, and my account only had a read-only directory role, so I couldn't grant admin consent either. Whether users may consent to apps themselves is a tenant setting that administrators control ([Learn](https://learn.microsoft.com/entra/identity/enterprise-apps/configure-user-consent)), so this wasn't something the app could fix. Its workaround, a manual grant through the Graph API, was flagged plainly: not in Bicep yet, to be added before redeploying and recorded in its ledger. Login and the list page now worked. The role was confirmed too, because the new-application screen opened, and that screen needs CreditOfficer.

But submitting still returned 403. The POST never showed up in the app's logs, so something in front of the app blocked it. When the app itself returns 403, there's an error body; what I saw was the browser's bare default page. It was about to ask me for my browser's request headers to dig further.

I cancelled that prompt and typed this instead:

> "This is for a demo, so please remove Easy Auth for now and make it testable."

The records don't say why. I think I had decided that proving the login worked wasn't what this demo was for.

**Meanwhile, Attempt 3 kept every control and stayed offline.** That afternoon it had 16 of 21 tasks done, but the infrastructure step was on hold: model availability, access method and cost were all undecided. Through a series of approval prompts I chose to compare Global model deployments and to cost a new VM plus Bastion for private access. The agent was clear that Global deployment in Korea Central does not guarantee that inference stays in the country. The access pieces alone came to about $0.40 an hour. The known subtotal came to about $2.97 an hour, or $71.36 for a hypothetical 24 hours. It was explicitly *not* a full estimate. I said "Go."

At 6:26 p.m. the agent reported that the plan had put even *writing* the Bicep behind the paid-creation approval, so the work was stuck. It suggested splitting local implementation from cost approval, and I agreed. The implementing subagent then stopped with NEEDS_CONTEXT, because it needed an outbound-traffic decision first. I picked a NAT Gateway with its own public IP and deny-by-default NSGs. Two review-and-fix rounds later the infrastructure code was approved, and its status line read `local_complete=true; azure_verified=false`. The next task stopped again at 9:15 p.m.: the API gateway's public access can only be disabled once its private endpoint exists, so it needed a decision about a temporary public bootstrap. Nothing was created on Azure that day.

**And Attempt 5 skipped the real thing.** It started from scratch around noon. After a design session, I asked at 2:02 p.m.:

> "Build a mock demo from this. Implement the whole infrastructure architecture but use mock data, and write the web page first instead of collecting all the back data. It's for a demo, so I'd like it flashier, with lots of graphics. …"

The agent built a dark "Mission Control" dashboard on small fixed mock data. It was merged at 4:31 p.m. with 23 tests and 11 Chrome demo runs passing, and grew to eight sample companies by evening. In its design prompts, the agent had said the screen would separate "UI simulation" from "real Azure run." Still, at 7:02 p.m. I asked, "Has the LLM been applied?" The answer: "No. Right now it's a UI mock demo that doesn't call an LLM." I think the screen looked convincing enough that I wanted to hear it said directly.

## Not a deletion, but a named switch

Back in the main attempt, what the agent built was not "delete the login." It was a switch, and a narrow one:

- An azd environment variable, `CONSOLE_AUTH_ENABLED=false`, turns Easy Auth off.
- In that mode, every request is treated as one fixed demo officer (CreditOfficer), and a "demo mode" banner sits at the top of every page.
- With login gone, the operator IP allow list (`<my-ip>`) stays as the only gate.

The code was committed at 11:48 a.m. with 532 tests passing. Partway through the deploy, the agent told me a message I'd sent hadn't reached it and asked me to resend. I typed, "What's the status? Should I just wait for the background job?" At 12:03 p.m. it reported back: window open 4.0 minutes, console deploy 4.2, window close 4.3, smoke 25 checks in 2.4. It also sent a POST with a deliberately forged CSRF token. This time the request reached the app, and the app rejected it with 403, as it should. At 12:06 p.m. I wrote: "I tried a new application and approved it, and it looks like it's working properly."

Looking back, I think the most useful part came next. The agent handed the branch to a fresh reviewer, with a brief I never typed. The brief singled out demo mode. Does an unset switch still enforce Easy Auth everywhere? Can demo mode be entered by accident? Does switching back actually restore login? Is there any other way this could fail open? The reviewer found nothing Critical or Important. Demo mode starts only on the exact string `false`; `False` or `0` keep login on, and an unknown mode value stops the app from starting. One Minor finding was that the demo role setting never reached the container. The agent raised it to Important, because in an auditor demo it would expose real names, and fixed it test-first before the merge.

When I asked "What's the current state?" at 12:30 p.m., the answer included what I think is the most important line of the day. To go back to Entra login, set `azd env set CONSOLE_AUTH_ENABLED true`, then run `ops window open --acr` and `close`.

## Inside the switch

Reading that day's commits and the [deploy history](https://github.com/freeman9844/ms-ama-04/blob/main/docs/runbook/deploy-history.md) again, the switch turned out to be small. On the app side, the core was one function in [`src/console/adapters.py`](https://github.com/freeman9844/ms-ama-04/blob/main/src/console/adapters.py) (as of the 11:48 a.m. commit, trimmed; the error message translated):

```python
def demo_principal(env):
    mode = env.get("CONSOLE_AUTH_MODE", "easyauth")
    if mode == "easyauth":
        return None
    if mode != "demo":
        raise ValueError(f"CONSOLE_AUTH_MODE must be easyauth or demo: {mode}")
    role = env.get("CONSOLE_DEMO_ROLE", CREDIT_OFFICER)
    if role not in CONSOLE_ROLES:
        raise ValueError(...)
    return Principal(user_id="demo-operator", name="Demo user", roles=frozenset({role}))
```

The default is `easyauth`, so with nothing set you get login, and an unknown value stops the app from starting. That's what "fails closed" looked like in code. The Bicep adds `CONSOLE_AUTH_MODE=demo` to the container's environment only when `CONSOLE_AUTH_ENABLED` is false.

What caught my eye was that the Easy Auth configuration wasn't deleted. According to the deploy history, the `authConfigs` resource stayed and only `platform.enabled` flipped to `false`. An incremental deployment doesn't delete resources that disappear from the template, so dropping the setting from the template would have left login switched on in Azure. "Off" had to be written down explicitly to actually be off. In demo mode the app also stops trusting the user headers Easy Auth used to add.

The reviewer's Minor finding makes more sense in that light. The README said you could change the role with `CONSOLE_DEMO_ROLE`, but nothing passed that value to the container. A fix at 12:26 p.m. passed the value through, and it was merged two minutes later.

The remaining gate, the IP allow list, followed the same rule. Container Apps ingress IP restrictions let in only the listed addresses ([Learn](https://learn.microsoft.com/azure/container-apps/ip-restrictions)). The Bicep allows only `192.0.2.0/32`, an address reserved for documentation, when no operator IP is set. Forget the IP, and the result is "nobody gets in," not "everyone does." The smoke test's console check changed for demo mode too: 403 means the IP is blocked, any redirect means Easy Auth is still on, and only 200 passes.

Per the deploy history, switching to demo mode took 4.0, 4.2 and 4.3 minutes to open the window, deploy and close it.

Flipping one switch took more than eight minutes of opening and closing the deploy window alone. Switching back would cost the same, which is one more reason to have the way back written down in advance. The reasoning behind demo mode is in [ADR-007](https://github.com/freeman9844/ms-ama-04/blob/main/docs/adr/ADR-007-demo-auth-mode.md), and the day's tasks are in the [P4b plan](https://github.com/freeman9844/ms-ama-04/blob/main/docs/superpowers/plans/2026-11-01-p4b-officer-console.md).

## That evening, and three choices

Later that evening, during the consent phase's browser check, I pushed back on scope once more: "It looks normal, but the mid-way consent revocation scenario seems unnecessary." The agent moved straight on to its final review, and the day's records don't show what became of that remark.

So the three folders made three different choices. Attempt 3 kept every control and had nothing running on Azure by night. Attempt 5 had a flashy screen and no model behind it. The main attempt switched off exactly one control, kept the IP gate, had a reviewer check that the switch failed closed, and wrote down how to turn it back on. If you're about to try this, you will hit a moment where a security feature blocks your own demo. Turning it off can be fine. Just make the agent turn it off as a named, reversible switch, not as a deletion.

## Takeaway

Decide what the demo has to prove before you touch a control; switch off only what doesn't serve that, and make sure the way back is written down.
