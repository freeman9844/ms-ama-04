# AMALend — Agentic underwriting that opens lending to marketplace sellers — Presenter script

68 slides (main 46 · appendix 22) · main est. 58:06 (speech 50:01 + video 8:05) · target 60 min

| Act | Slides | Est. |
|---|---|---|
| Act 1 | cover·summary·video-intro·thesis·market-gap·why-hard·why-now | 8:01 |
| Act 2 | solution·principles·journey·agents | 4:51 |
| Act 3 | video-snackbox·video-toyland·demo·console-cashflow·console-marketplace·console-policy·console-opinion·console-evidence-decision·video-postloan·postloan-healthy·post-loan-watch·before-after | 16:34 |
| Act 4 | architecture·arch-zoom-edge·arch-zoom-core·arch-advantages·network-security·orchestration-flow·policy-engine·grounded-opinion·model-choice·post-loan-monitoring·responsible-ai·threat-regulation·ops·sre-agent·scale-failure·tech-diff·tech-choices·ms-tech-summary | 22:33 |
| Act 5 | lender-value·poc·three-parties·adoption·closing | 6:07 |

## 1. AMALend

_0:42 · 106 words_

Hello, I'm here to introduce AMALend. There are sellers on online marketplaces who sell every day and get settled every week. Most have no financial statements and thin bank histories, so they struggle to get a loan. AMALend is an agentic underwriting platform that helps lenders lend to exactly these sellers with confidence. It installs inside the lender's Azure subscription, so data storage and decisions stay inside the institution. Today's numbers come from synthetic seller scenarios in our validation environment. I'll walk through the problem and the solution, the screens that actually run, and then the technical and business value. I'll take questions at the end.

## 2. Marketplace data opens seller lending, and the decision stays with the lender

_1:10 · 175 words_

Here's today's talk on one slide. The top three boxes are the thesis. Bank and tax records alone can't tell whether a marketplace seller is really selling well, and careful manual review of small loans fails on cost and time. So within the seller's consent scope, we combine four sources, including marketplace and PG data. Agents handle classification and opinions, code decides, and the officer makes the decision. Today's ask: join a shadow-mode pilot as a partner financial institution.

The middle table is today's running order: five acts, with the right column showing which judging criteria each act answers. Detailed evidence is in the appendix.

The bottom four numbers match the cover. Four consented data sources, about 2.7 minutes from intake to the officer queue, nine Foundry agents with separate roles, and thirty-eight Bicep files installing as-is in the lender's subscription. These sources opened the door for four sellers blocked by bank records alone and caught early risk in three who looked fine on the surface. First, let's watch a short video about one seller.

## 3. Video · A seller stopped at the lender's door

_1:13 · 33 words_

Let's start with a one-minute video of a seller who sells well but still gets stopped at the lender's door. When it ends, I'll begin with why this seller got stopped. Video 1:00

## 4. Bank and card data aren't enough, so we underwrite with marketplace seller data

_1:12 · 180 words_

Why was the seller in the video stopped? The lender only looks at bank and card records. Our thesis is one sentence. Bank and card data aren't enough, so let's underwrite with marketplace seller data. That existing approach alone can't properly see revenue quality or hidden risk.

So we target marketplace sellers. In the table, bank and card data show cash flow. The settlement ledger, reconciled against account deposits, finds suspected advance settlements and settlement delays. And sales performance shows business quality and durability directly. As the right box says, a marketplace seller's revenue, settlements and reputation are recorded on the marketplace, and the data provider is clear, so we can design the consent scope and purpose.

Below is the collaboration model. When the seller consents, the marketplace provides the data, deterministic code computes the metrics, the YAML policy ruleset decides, and the officer makes the decision. The marketplace partnership itself is a business model assumption, and in the demo we simulated that contract with a Mock API. Now let's see what kind of market these sellers are for lenders.

## 5. For marketplace sellers without financial statements, transaction and settlement records are their credit

_1:20 · 200 words_

These sellers are exactly today's customers. One message here: for marketplace sellers without financial statements, transaction and settlement records are their credit.

Top left is what lenders look at today. Bank transactions and tax filings don't show revenue quality, returns, settlement lag or advance-settlement assignments, so sellers with short histories drop out unassessed. Below are the records already on the marketplace. The settlement ledger and sales performance show directly whether the business is actually running. The consent scope covers four sources, bank, tax, PG and marketplace, and there are seven marketplace sales performance metrics. A customer segment the lender had kept closed becomes a new market.

The right table shows what this market needs to work. Put a $3,500 manual review on a $6,000 loan and you lose money on handling alone. That figure is a literature assumption: the midpoint of the 3,000 to 4,000 dollar cost to process one small business loan, from Mills and McCarthy's 2014 Harvard Business School report, The State of Small Business Lending, cited below. Detailed underwriting only works if we bring the tech cost down to about $1.70 per loan. So why hasn't anyone opened this market until now? Let's look at four reasons.

## 6. The current approach blocks data, control, speed and cost all at once

_1:11 · 177 words_

The current approach is blocked for four reasons, which became AMALend's requirements.

First and most important is assessment data. Sellers without paperwork can't be assessed on bank records and financial statements. We use marketplace records as evidence within the consent scope. Second, control and consent. Once you use AI, people ask about explanation, grievances and decision rights, so code applies the rules, people decide, and we keep the evidence. Third and fourth stem from small loans. While sellers wait two weeks, they leave, and at manual cost you lose money. Each box's Need line is AMALend's answer, and control was built in from the start, not bolted on. All four are blocked together, so solving just one doesn't open the market.

The table below shows who asks about each and which slide answers it. Growth asks whether the market opens, credit risk whether control holds, the officer whether the evidence is trustworthy, and audit whether records are kept. Cost reduction isn't the goal but the condition for sustaining seller lending. So why can we solve this now?

## 7. Data, AI and cloud controls are all in place at the same time

_1:13 · 182 words_

The key is that three conditions arrived at once. Look at the top three boxes. Marketplaces and PGs already record settlements, ratings and returns digitally, and agentic AI classifies unstructured memos and writes evidence-backed opinions in minutes. With a policy engine, a private network, managed identity and IaC, we can have financial-grade controls from day one. A few years ago, one was always missing.

The middle row is the cost of waiting. Good sellers leave, hidden risk surfaces only after delinquency, and small loans lose money. The case's asset growth target is 300 to 500 million dollars, a business plan figure the demo didn't verify. Cut the credit cost on those assets by just one percentage point and that's 3 to 5 million dollars a year.

One alone wouldn't have solved it. Now all three are here, so it's time to open this market. AMALend tied all three into one platform from the start. Data goes into the consent ledger, AI into role-specific agents, and controls into the policy engine and IaC. So let's see how AMALend bundled this into one solution.

## 8. How underwriting changes — agents and code do the repetition, people decide

_1:11 · 178 words_

First, how underwriting changes with AMALend. In one sentence, agents and code take the repetitive work, and people keep the decisions and exception checks.

Down the table: today the seller submits documents and the officer gathers the data, but in AMALend code collects the four consented scopes. Reconciling the settlement ledger with account deposits and classifying transaction memos are automatic too, so people only review flagged mismatches and unclassified transactions. The policy ruleset the lender versions makes the policy decision, the analyst agent writes a credit memo with evidence IDs, and an independent reviewer verifies it. The officer reviews three or fewer check items and approves or declines. There's no auto-approval. After disbursement, the system sends alerts and notices, and people approve collections and repayment changes outside a preset scope.

So even as underwriting that took about two weeks drops to about 2.7 minutes at p95 in the automated stretch, decision authority and accountability stay with the lender. And sellers get underwritten with consent instead of paperwork. Now let's see the principles we used to hard-code this boundary.

## 9. Design principles: code boundaries for recommendation, policy decision, decision and verification

_1:05 · 162 words_

So what holds this boundary? Four principles, not slogans but boundaries enforced by code.

First, AI only recommends. Agents output a fixed contract object and have just two write tools, alerts and proposals, so they can't touch approval, limits or rates. Second, code decides on the rules. A pure function runs a versioned YAML ruleset, and amounts are computed in integer cents. Third, people make the decision. The flow always ends awaiting the officer; even if the policy engine stops, nothing leaks into auto-approval. Fourth, evidence verifies. Opinion numbers are checked against the source within 2%, with up to three rounds of independent review.

The table below shows the paths we deliberately didn't take. Hand the whole process to an agent and you lose control and reproducibility. Rules alone leave no flexibility for memo classification or post-loan signals. Let the LLM set the limit directly and explanation and fairness checks become impossible. Now let's see how one application flows on these principles.

## 10. From application to post-loan monitoring, a journey with fixed points where people step in

_1:09 · 172 words_

Let's follow one application end to end. Where people step in is fixed in advance.

Mint is AI agents, dark teal is code, and cream is human decisions. Once the seller consents to the four scopes, code collects the data without an LLM, and transaction classification runs rules first and sends only leftover memos to Decision-1.1. The YAML ruleset makes the policy decision, the analyst agent writes the opinion, an independent reviewer verifies the evidence, and the officer makes the decision. After disbursement, early warning and collections proposals follow, and collections also need officer approval. Sellers track their application's step in the customer console.

The last column is what lenders will find most reassuring. Even if the policy engine stops, there's no auto-approval. It goes to the officer queue. If required data is missing, it stops as incomplete data, and if the classification model fails, it continues with rule classification. Either way, it converges on handing over to a person. Now let's look at AI's part of this journey, agent by agent.

## 11. Each of the 9 agents has its own permissions, model and failure behavior

_1:26 · 215 words_

Here are the journey's AI steps, by agent. Each agent has its own permissions, model and failure behavior. Transaction classification uses Decision-1.1, the credit analyst uses gpt-5.6-sol, and the reviewer and post-loan agents use luna. The only write permissions are alerts, collection proposals and a gated send, and no agent judges approval, limits or rates. If the reviewer doesn't pass the evidence, the case goes to the officer with no opinion.

Bottom left: why is data collection code? Consent scope, retry counts and missing sources are all decisions rules can make. Early on we used an LLM collection agent, and it reported completion on only 17 of 161 traced runs; a deterministic safety net filled the skipped sources every time. So we use models only where judgment is needed. We define an agent by its job and autonomy, not by whether it calls a model.

In the middle, we revisited the autonomy levels, and they now match the brief's five levels exactly. Transaction classification is the judgment part of collection, so it moved up to L3: it applies within a conservative range without a human recommendation. Collections auto-sends only for a first, low-risk delinquency with pre-approved text; everything else needs officer approval. Now let's watch on video how these agents move on a real application.

## 12. Video · A seller that stalled on bank records alone reaches approval

_2:06 · 39 words_

First, the opportunity case. On bank records alone, Mapo Snack Box would stall at the officer check. Add settlement data, and it goes all the way to approval. This video follows it from application to the end. Video 1:50

## 13. Video · Catching the risk in a seller that looks fine on the surface

_2:36 · 31 words_

Now the opposite direction. On bank records, Bucheon Toy Land looked approvable. But its marketplace cancel rate caught the risk first, and the case was handed to an officer. Video 2:24

## 14. Officers check the evidence and decide on one screen

_0:52 · 131 words_

The two videos showed one opportunity and one risk flow end to end. Now let's open the officer's console behind them. The point: the officer checks evidence and decides on one screen.

The timeline at the top shows seven steps from intake to approval, and intake to agent assessment took 1 minute 20 seconds. Below it, eight tabs hold the officer's evidence, and a decision is recorded only when the officer clicks the button. The console only reads data. The button sends a command to Service Bus, and a worker validates it again. Awaiting officer to approval took 4 minutes 19 seconds. The tabs run from summary to decision, so reading left to right completes the judgment. Now let's open them one by one with a borderline seller, Boseong Tea House.

## 15. One tab compares 12 months of cash flow with repayment capacity

_0:50 · 126 words_

The first tab is cash flow. Boseong Tea House applied for 3,000 dollars over 6 months. On the monthly chart at right, the four red-dot months had negative net cash flow. The repayment capacity chart on the left shows that even with this loan's 512 dollar monthly payment, only one month in twelve falls short. Monthly spending is 232 dollars above revenue, and 3,268 dollars of that is owner draw. Of twelve metrics, only the tax-to-bank match rate warns, and as a reference metric it can't cause a decline alone. Repayment capacity is operating headroom minus existing and new repayments. Chart, metrics, and thresholds all come from one transaction ledger, in one tab. So why is that match rate low? Let's look at the marketplace tab.

## 16. Marketplace results and settlement reconciliation reveal sales outside tax filings

_0:54 · 135 words_

Tax-filed sales came in below bank deposits because of the marketplace channels. On the settlement reconciliation screen on the right, 369 settlements matched same-amount deposits within 3 business days of payout, and the deposit rate was 100%. That covers six months of settlements, and turning a sale into cash took 17.0 days on average. At top left, 90-day results across three channels total 36,219 dollars. The largest channel share is 45%, so concentration is low. If sales pile up on one platform, one policy change can shake the business, so we check that too. Ratings were 4.6 to 4.8, with no penalties. The 6,288 dollars in pending settlements isn't deposited yet, so we don't count it as cash. What the platform said was sold actually landed in the account. Bank records alone can't show that.

## 17. Marketplace data turns a decline into a review, under conditions fixed in code

_0:52 · 129 words_

This is the heart of the case. On bank and tax records alone, it's Ineligible, zero dollars, under rule R004, which declines when tax-filed sales are under half of bank revenue. But a 100% settlement deposit rate and 32 months on the marketplace clear the S005 override, making it officer review with a 3,000 dollar limit. The override caps the limit at 5,000 dollars, with no auto-approval. On bank records alone, this seller would've been turned away. This result isn't from an LLM. It's a versioned ruleset run as a pure function, so the same input always gives the same answer, and every decision records the ruleset version. Marketplace data opens the door, but the conditions live in the institution's code. So how did the agent read this decision?

## 18. The agent opinion shows score, evidence, and review history together

_0:45 · 112 words_

The agent opinion tab shows the process, not just the conclusion. On the card at right, the recommendation is Defer judgment, score 62, in the 40 to 69 hold band, and marked as agreeing with the policy decision. Seven of seven claims have verified evidence. In the reflection loop table on the left, the analyst writes and the reviewer checks. Issues went 2, 2, then 0, passing in round three. The analyst is gpt-5.6-sol; the lighter luna reviews. The opinion carries 63 evidence items mixing metric, monthly, policy, and transaction evidence. The officer doesn't just trust one score. They see what evidence it used and how often it was corrected, then decide.

## 19. The officer makes the final call after checking evidence transactions and consent

_1:16 · 191 words_

Finally, evidence, consent, and decision. An evidence link in the opinion jumps straight to the ledger transaction, top left. Below, all four consent scopes show Active. In the decision tab on the right, the officer enters approve or decline, an amount, and a reason. A worker rechecks the policy limit, then records the decision.

Beside the decision input is the Underwriting assistant, a chat that pulls the earlier tabs into one answer, so officers don't flip tabs matching numbers. Ask what happens without marketplace and settlement data, and it answers: on bank and tax alone, zero dollars, ineligible, because of rule R004. The model is gpt-6-luna, and it gets only a pseudonymized screen summary and the last six turns. The server, not the model, fills in its evidence links with real paths. For regulation questions, it attaches three relevant clauses from AI Search. The chat lives only in the browser, isn't stored on the server, and isn't connected to the decision button. The assistant helps the officer check. The officer still decides.

Decision, evidence, and consent share one application, so audits get easier. Now, what happens after the loan goes out?

## 20. Video · Two paths after the loan — autonomous completion and human approval

_3:05 · 36 words_

Here's what happens after approval. Let's watch two cases back to back: a healthy loan that completes 26 weeks on its own, and a loan showing hardship signals, where the officer approves the outreach. Video 2:51

## 21. A healthy loan finishes 26 weeks on its own, leaving the seller undisturbed even after an alert

_1:20 · 199 words_

Let's revisit the video's first case, the healthy loan, on screen. This is Gapyeong Camp Gear, a camping gear seller in Gapyeong. The point: even when an alert fires, a healthy seller isn't disturbed.

The card at top right shows a 5,000 dollar loan, 26 of 26 weeks replayed, 6 of 6 repayments made, and one Medium alert. The band atop the graph on the left is the weekly stage. It rose to Medium at week 6, because the blue line, bank revenue, fell below the detection threshold in the winter off-season. But camping gear peaks in fall, sales return in spring with the seasons, and the stage drops to Watch at week 20. The purple line is the 28-day balance forecast, not the actual balance, and the screen says so.

What matters is what the agent didn't do. The Medium alert stayed only as a record for officer review. No seller contact, no repayment pause. All six payments of 833 dollars went through automatically, and at completion the 4-week balance forecast bottomed at 7,018 dollars, so no shortfall. The customer doesn't pay for a false alarm. So how was the second case different, where hardship signals piled up?

## 22. After the loan, staged alerts spot risk first, and automatic actions have a fixed scope

_0:41 · 102 words_

The second case is Seongsu Daily Look, where hardship signals piled up. The point: alerts fire early, but only a preset scope of actions reaches the customer without human approval. Top cards show a 5,000 dollar loan, replayed through week 14 of 26, with one High and one Medium alert. Collections are automatic only for a low-risk first delinquency. Notices escalate from a balance warning to moving the due date or splitting the payment; the schedule changes automatically only for pre-consented loans, with no recall or limit action. That was the real screen. Now let's set it beside today's underwriting in numbers.

## 23. The same application goes from 2 weeks of manual work to minutes of underwriting and earlier alerts

_1:16 · 191 words_

Here's how the same application changes compared to today. The third column is what changes, the fourth what we don't know yet. Honesty means telling you both.

Start with the evaluation basis. Bank-only underwriting widens to four data sources, and we reproduced eight cases that changed or held the decision. But that's a policy response, not an approval track record. Processing time drops from about 2 weeks to about 2.7 minutes for the automated stage, and half finished within 1.2 minutes. Technology cost is about 1.70 dollars per case. Early warning fired on average 67.9 days before the first missed payment. Over two months ahead, the institution has time to adjust repayment with the seller before delinquency. In the fourth column, we haven't measured officer labor cost yet, and opinion quality comes from a single run, so we need more human review samples. That's homework we'll measure together in the pilot.

The four boxes below are what each stakeholder gains. More sellers can be evaluated, underwriting gets faster, and risk shows up earlier, all without touching the officer's decision authority. So what's running behind these screens? Let's look at the architecture.

## 24. Inside the institution's subscription: one entry, one flow, one model path

_1:12 · 181 words_

This is the structure behind the console screens. The point is that customer data, officer decisions, and the loan book all run inside the lender's Azure subscription, and entry, flow, and the model path each come together in one place.

Starting top left, customers and officers come in only through one Application Gateway WAF. Below it, the officer console and the Policy Engine are Container Apps inside the VNet, so they're never directly exposed to the internet, and Cosmos DB, Storage, and Key Vault, the band along the bottom, are reachable only through Private Endpoints. In the middle, the Service Bus workers drive the flow of each application, and on the right, the nine agents in Microsoft Foundry always pass through the API Management AI gateway when they call a model. That's where Prompt Shields input defense and per-agent limits apply. Services authenticate to each other only with managed identities, with no credentials.

The picture is dense, so over the next two slides I'll zoom in on the entry and flow side first, and then on the agents and models side.

## 25. External requests, business flow, and model calls each pass through one path

_1:11 · 177 words_

First, the left side of the picture: entry and flow. The point is that external requests, business flow, and model calls each pass through exactly one path.

In number order. One, the only way in from the internet is a single Application Gateway WAF. It runs in prevention mode with OWASP rules, bot management, and HTTP DDoS rules, so security reviews just this one door. Two, behind it, the console, the Policy Engine, and the mock data API are Container Apps on the internal VNet, invisible to the internet, and they call each other only with managed identities. Three, five Service Bus workers drive each application's flow. With no messages they scale to zero, and they scale out as messages pile up, so idle cost is almost nothing. The flow is a code-owned state graph, so the same input always takes the same steps. Four, when a worker calls a model, it goes through the APIM AI gateway, where Prompt Shields input defense and per-agent limits apply.

Now the right side of the picture, agents and models.

## 26. Nine agents use role-specific models and regulation search

_1:17 · 192 words_

Next, the right side: the Microsoft Foundry Agent Service area. A is application review, B is after the loan, and C is console assist. Data collection runs as code with no LLM, and L1 through L4 on the cards are autonomy levels. Even at L4, an agent only moves within the range the rules allow.

The four boxes below are the technology choices. Foundry Agent Service binds output to strict schemas, with evaluation and tracing built in. Model deployments are split by role: sol for analysis, luna for review and alerts, gpt-6-luna for the console. AI Search finds regulation commentary so the assistant can cite the source clause.

The third box is why classification uses Decision-1.1. It writes no prose; it returns only a fixed choice and a confidence, and abstains when unsure. Only abstentions or confidence under 0.7 go to luna, so there's little room to invent a label. On hard bank memos, rules alone got 22.2% right; this lifted it to 84.7%, for about $0.00024 per application. It also saves general model TPM quota for underwriting and explanations. Now let me sum up this structure's technical advantages in five points.

## 27. Five design choices deliver security, reproducibility, and cost control together

_1:10 · 176 words_

I've grouped the last two slides into five design choices. Each carries security, reproducibility, or cost control, and setup and limits are in the appendix.

One, a single public entry point, the WAF, and storage reachable only through Private Endpoints. Two, the flow is owned by a state graph the Service Bus workers run. We'll see both in detail on the next two slides. Three, every model call goes through one path, the APIM AI gateway, so per-agent limits, input defense, and token cost are measured and blocked in one place. Four, the workers scale with KEDA from zero to as many as needed and back, so cost per application falls as volume grows; at a thousand applications a month it's about $1.70 each. Five, every resource is defined in Bicep, so a few azd commands reproduce it in another subscription, and the apps hold no credentials.

For the institution, security review, flow reproduction, and model cost control each happen in one place. Let's go deeper into choices one and two, the network and the flow.

## 28. One public entry via WAF, data on a private network, no credentials in apps

_1:11 · 177 words_

Deeper into the first choice. The only way in from the internet is the App Gateway WAF, and the console, the policy engine, and the AI gateway sit inside the VNet with no public IP. Storage has public access and key authentication off, so it's reachable only through Private Endpoints. We open it briefly to the operator IP during deployment, then close it. We watch the way out too. Internet egress from the subnets where agents and workers run goes through an Azure Firewall allow list of eight rules. In the demo it stays in Audit mode, so calls outside the list aren't blocked, only logged and alerted on; Enforced mode, which actually blocks them, is switched on separately before production.

On the right are permissions. The apps hold no credential strings; there's one managed identity per role, fifteen in total. Workers handle only their own queues, and the policy engine can't read secrets. The scaler and smoke-test identities have broad scope, so we state plainly this isn't strict least privilege. Now the second choice, the flow.

## 29. The state graph owns the flow, and hands off to a person when stuck

_1:06 · 165 words_

The second choice: the flow. Each application is one Cosmos document, and the cards show one real application's status history. The band on top is the worker that moved it, and the bars inside are the document's timeline array. Gray rows were already there; the colored row is the one this transition added, in the same color as the band, so you can see who wrote it. At the opinion step, assessed and awaiting_officer land together. Only data assembly and the opinion have dedicated workers; the journey worker does the rest.

The middle row is the five actions on every arrow. The worker reads the document, computes the next state, saves only if the ETag is unchanged, and sends the outbox. If two edits collide, only one is saved; if sending fails, it retries after one minute. Missing data or a down policy engine sends the case to the officer; if no opinion is produced, it closes as failed. Now, who makes the credit decision?

## 30. Credit decisions come from rules the institution versions, not from an LLM

_1:44 · 259 words_

I said decisions happen in one place, the Policy Engine. The point is that credit decisions come not from an LLM, but from rules the lender keeps under version control.

The first row is decline rules, for too-short history or thin repayment capacity. The second row sends a case to a person instead of auto-approval when signals like sales volatility, channel concentration, or settlement reconciliation fire, but not if the metric is missing. The third row is distinctly AMALend. With enough marketplace and settlement history, some declines become an officer check, with the limit capped at $5,000. The console case where S005 substituted R004 is exactly this. The last row is rate bands and product range, all demo values the institution swaps for its own.

Bottom left: rule storage. Published rulesets sit in WORM Blob storage, write once and read many, so for five years overwrites and deletes are denied, and a hash checks the original. Today the policy is unlocked, so an admin with enough rights could remove it; locking can't be undone, so we lock it once at production cutover, and after that even admins can't delete. An App Configuration pointer picks the version, so switching needs no redeploy, and if rules can't be read, the case goes to the officer.

Same input and same version always give the same decision, and every decision records its version, so audit or regulatory questions get answered with the rules in force at the time. Agents only cite the result; they never recalculate it. So what does the LLM do?

## 31. AI opinions appear only after number checks and independent review

_1:16 · 190 words_

If rules decide, what does the AI do? It writes the credit opinion the officer reads. The point is that code checks its numbers first, and only opinions that pass independent review reach the officer.

At the top, the analyst agent drafts citing evidence, and code checks its numbers against the source data, within a 2% tolerance, with matching units and signs. Then a separate reviewer agent reads it, and if it fails, the analyst rewrites, up to three rounds. Only passing opinions reach the opinion tab we saw earlier.

The table compares two analyst models on the same evaluation. Final evidence pass is 100% for both, but round one is 100% for sol and 88.2% for luna, and review pass is 94.1% versus 82.3%. Luna, though, costs about a tenth per application, with under half the p95 latency. So sol is used only for the analyst. The failures were four review fails and one counterfactual mismatch, going to no opinion and human review. The sample is small, so these are metrics to recheck in the pilot. So which models do the other agents use, and why not newer ones?

## 32. Each role compares models on the same evaluation and uses the cheapest that clears the bar

_1:34 · 236 words_

The last slide compared two analyst models. This extends that to every role. The point is that for each role we compare on the same evaluation and use the cheapest model that clears the quality bar.

The analyst writing the credit opinion needs accuracy most, so it's gpt-5.6-sol. Its review pass was 94.1%, above luna's 82.3%. For the reviewer and post-loan monitoring, luna was enough. Across ten early warning scenarios both hit a 100% stage match, but luna cost about a tenth of sol. For transaction classification, rules filter first, and only the hard leftover descriptions go to Decision-1.1 and luna, raising accuracy from 98.85% to 99.77% at a little over two hundredths of a cent per application. The underwriting assistant and translation run on a dedicated gpt-6-luna deployment, so even when chat spikes, they don't take capacity from the alert model.

Bottom left is the record of testing newer models. gpt-6.1-sol rejected requests combining tools and reasoning on the gateway path, and meanwhile two applications went through without an evaluation. Since then, we don't drop new models straight in; we first compare them on the same seventeen cases. gpt-6.2-sol had a review pass rate under half and went over the cost cap, and gpt-6-luna fell short of the quality bar, so we kept the analyst as is. Measurement, not gut feel, decides a switch. Next is what the AI does after the loan goes out.

## 33. Post-loan monitoring reacts first, but model discretion is only ±1 level

_1:12 · 179 words_

The AI's job doesn't end at disbursement. The point is that it reacts early, but the model can move things by only one level.

Each week we collect account, settlement, and marketplace metrics, and rules set the base level: watch, medium, or high. The LLM can move it only one level up or down, and failing validation falls back to the rule value. Alerts fire only when the level rises, and notices escalate from a balance warning to a proposal to shift the due date or split payments. Collection is automatic only for a low-risk first delinquency; the rest waits for the officer.

In validation, all 258 first missed payments had a prior alert, 67.9 days earlier on average, and 14 to 89 days by scenario. High alerts alone led by 30 days on average with precision 0.891, and no language ever advised recall or a limit cut.

Still, watch-level precision is around 0.35, so false alerts exist. So automatic actions stop at notices and pre-consented schedule changes, and real precision is a metric to confirm in the pilot.

## 34. Responsible AI applies controls at every layer, from input to human decision

_1:06 · 165 words_

We've seen decisions, opinions, and post-loan monitoring one by one. This slide gathers those controls into layers. The point is that Responsible AI isn't one feature; it applies at every layer from input to human decision.

At input, we pseudonymize personal data before the model, allow only approved tools, and block injection with Prompt Shields at the gateway. The decision and output layers are the policy engine and evidence check from earlier, and the human layer sends high-risk cases and engine failures to the officer. Fairness checks approval-rate gaps by industry, region, and business age, and the data layer keeps consent scope and deletion proof.

In validation, re-run after an invalid first try, all six hidden injections reached the model and none were followed, with no personal data exposure in 463 model calls. Counterfactual pairs matched in five of six, and mismatches go to human review. The industry-gap alert run isn't hidden; it's listed as open. Now these controls from the threat and legal side.

## 35. 39 threats and legal provisions mapped to controls, with status stated as is

_1:27 · 218 words_

Now the same controls through two questions: what can go wrong, and which laws must we follow?

The top table answers the first. We listed 27 general security threats using the STRIDE framework, and 12 risks unique to AI. For each, we wrote honestly whether we verified it's blocked, only built it, or accepted it for now as a demo. For example, the model followed none of six instructions hidden in applications, and personal data never leaked across 463 model calls.

The bottom table answers the second. The Credit Information Act requires consent and deletion, the Personal Information Protection Act pseudonymization and human decisions, and the AI Basic Act human oversight and documentation. Most are only partly covered, and the Financial Consumer Protection Act's product disclosure and cooling-off withdrawal aren't there yet. The biggest gap: we can't guarantee model computation stays inside Korea.

Hence the five gates at the bottom. While any of the location, consent, authentication, or residual-data gates is open, we run on synthetic data only, with no real customer data. Once those four close and only the AI notice remains, we go as far as shadow mode, comparing results on the side without using them for real decisions. This table is a design index, not a legal review. Now, how these controls look in operations.

## 36. Operators see failure rates and alerts on one console screen

_1:04 · 159 words_

How do we know the controls are running well? The operator screen. If a lender runs this system, the first question is whether it's healthy right now.

On the right, the console's System health screen. Every arrow carries its recent call count and failure rate. Above 1% is a caution, and an arrow above 5% turns into a warning. Where the sample is under twenty calls, or the query failed, we leave it gray, not green. Nothing we don't know should look normal.

Bottom left: alerts and permissions. Alert definitions live in one file, so DLQ drops, open circuits, and runtime exceptions all fire on the same rules. The console connects with a read-only identity, so nothing can be changed from this screen. At capture the gateway's 429 rate was 1.5%, so it showed a caution. Surfacing problems, not hiding them, is the design intent. Next, the SRE Agent, which investigates before a person does when an alert fires.

## 37. When an alert fires, SRE Agent finds the cause first; people approve the fix

_1:28 · 221 words_

When an alert fires in the night, who looks first? The SRE Agent takes the first investigation, and a person makes any decision that changes something. When an alert fires, it queries logs, metrics, and traces, lays out root-cause candidates with evidence, and stops at proposing a fix.

The numbers in the middle are real results. On December 28 it got the cause right for three of four real alerts, and the daily check at the same time found the fourth. For the step-failure alert it started within a minute and reported with evidence in about eight minutes, and over 103 read-only queries it changed no resources.

So when the operator wakes up, cause candidates are already laid out, and unknowns stay marked unconfirmed, with no guessing. Every morning at nine it also checks alert status, and you can ask in chat and get answers with query evidence. That said, the other three alerts were investigated only after the agent paused on its usage cap and came back, so in production the cap must match the volume. Access is read-only, in Review mode, which needs approval before any action. It costs about $292 a month while on, so it lives in a separate resource group, and one command creates or deletes it. What happens when volume grows or a component stops?

## 38. We defined what scales, and where things go when something stops

_0:44 · 110 words_

Left is the scale path: KEDA scales each stage's workers from zero to a cap, and the gateway splits model capacity by agent. As a demo, we used one region, a serverless database, and a no-SLA gateway; the next column shows production changes.

On the right, failure domains. If the model stops, we retry after a wait, then close the case rather than pass it unassessed. A stopped policy engine or source sends the case to an officer. At the gateway limit, rules and templates take over. When we deliberately broke the policy engine, all three cases went to the officer queue. Next, how this differs from typical AI underwriting.

## 39. Unlike typical AI underwriting: judgment in code · verification in evidence · installed in-house

_1:13 · 182 words_

Let's put what we've seen next to typical AI underwriting. The point is judgment in code, verification in evidence, and installation inside the institution.

First row: typically an LLM decides; in AMALend, versioned policy code decides. Second, only opinions that pass numeric checks and an independent review reach the officer. Third, in post-loan monitoring the model can move an alert by only one level. Fourth, no data goes to an outside SaaS; we install with Bicep inside the institution's subscription. Fifth, on failure, per-path failure rates show on screen.

The numbers show it too. A rules-only scorecard classified hard transaction descriptions correctly 22.2% of the time; AMALend reached 84.7%. Manual underwriting, by literature assumption, costs about $3,500 per case and takes 2 weeks. An outside fintech partnership moves customers, data, and credit judgment out of the institution. So our recommendation is to run in shadow mode with the rules scorecard as the control group. How much more risk we catch and how much officer time we save, we'll measure in that pilot. Next, what we gave up with each of these choices.

## 40. For every technology we chose, ADRs record the rejected alternatives and the price paid

_0:59 · 148 words_

The last slide was about what's different. This one is about what we gave up to get there. We recorded sixteen decisions as ADRs, and here are five representative ones.

Decisions come from YAML policy, not an LLM. The price is that when the policy engine stops, manual officer review goes up. Moving the flow to Service Bus workers meant building timers and idempotency ourselves, and we dropped the Standard tier because it has no Private Endpoint. The model choice is conditional. As an MVP, for cost and quota, we chose pay-as-you-go Global Standard; it doesn't guarantee processing location, so that stays a pilot gate. In real production we'd move to PTU for predictable throughput and latency. The gateway and ingress choices also traded cost against SLA, and each ADR records the conditions for revisiting it. Next, a summary of which Azure services we built all this on.

## 41. 12 managed Azure services, each owning one risk

_1:39 · 247 words_

This is the last slide of Act 4. It gathers in one view the Azure services that the controls we've seen stand on. The point is that twelve managed services each own one risk.

The top row is execution and security. Container Apps adds workers only when applications come in, and scales down to zero when none do. The only way in from outside is App Gateway WAF, and storage opens only through Private Endpoint, so it's invisible from the public internet. Services authenticate to each other with Managed Identity, so there are no keys in code, and only the secrets we truly need sit in Key Vault. Service Bus makes sure no message between stages gets lost.

The bottom row is data and AI. Cosmos DB is the single source of application state. Underwriting rules sit in Blob Storage where they can't be overwritten, and we switch them with an App Configuration pointer. AI Search lets the underwriting assistant cite policy clauses. Foundry handles the per-role agents and models, and API Management handles token limits and Prompt Shields.

The principles at bottom left came from the points where real deployment broke. After an application without an assessment slipped through, we made it close when there's no assessment. After a deployment went out with empty routing, we now verify routing as deployed. And this environment installs as-is into a lender's subscription with the same Bicep and azd. Now the final story: what value this brings to lenders.

## 42. Lend more, see risk sooner, cheaper and faster

_1:41 · 253 words_

Here's what lenders gain. I most want to stress the two boxes on the left: more approvals and hidden risk caught. Cost and speed are the conditions that make them possible.

First, more approvals. We reproduced four scenarios where a seller reviewed or declined on bank records alone moved up to eligible or review, or got a higher limit, because settlement reconciliation and sales history showed a real, running business. So we can now win good sellers we missed for thin paperwork. Per-scenario decision changes are in Appendix A10.

Second, hidden risk caught. Some sellers have clean bank records but have already assigned settlement proceeds to an advance settlement provider, or their cancellation rate has suddenly jumped. In three scenarios these sellers went to officer review instead of auto-pass. With bank data alone, they'd have gone straight through. Lending more while getting safer: that's the message here.

On the right, cost and speed are conditions. Manual underwriting, by literature assumption, costs about $3,500 per case. AMALend's technology cost is about $1.70 per case at 1,000 applications a month, excluding officer labor. Speed was a p95 of about 2.7 minutes to the officer queue. It has to be this cheap and fast for a $6,000 small loan to pay, and for approvals and caught risk to become results. As a business-plan scenario value, $300M to $500M in assets is at stake. At 1%, that's $3M to $5M a year in credit cost, a value to verify in the pilot. Let me show it works.

## 43. Marketplace data changes decisions, and keeps the ones that should hold

_1:09 · 173 words_

We've talked value; now proof. Real seller data needs consent and a contract, so synthetic seller scenarios reproduce scenes where marketplace data changes or holds a decision.

We decide one application on bank and tax data alone, then with marketplace data, and compare side by side in the console. First row, the opportunity scene: a seller flagged for review or declined moves up to eligible or review, or gets a higher limit, via settlement reconciliation and sales history. Second row, the risk scene, is the reverse: an eligible seller is referred to an officer for a cancellation spike or signs of advance settlement assignment. Third row matters: a seller without enough repayment capacity stays declined, even with a good marketplace reputation.

Marketplace data isn't a key that unlocks everything. It opens opportunity, surfaces risk, and keeps the rules that must hold. New data doesn't loosen the standard, institutions' biggest fear. This is a proof of concept: real approval and loss rates are for the pilot, and all eight scenes are in the appendix.

## 44. A structure where sellers, marketplaces, and lenders all win

_1:15 · 188 words_

This value isn't for lenders alone. Follow the flow at the top. When a seller sells and gets settled, records build up at the marketplace. When the seller consents, that data goes to AMALend inside the lender's subscription. AMALend produces an opinion with evidence, an officer decides, and a small loan goes to the seller. The seller invests that money in inventory and ads, sells more, and the next review has more records. The cycle starts from existing records, not paperwork.

The middle boxes show what each party gains. Sellers are assessed on transaction records instead of paperwork, and get funds fast. For marketplaces, seller growth is transaction growth, a clear reason to share data without taking on credit judgment. Lenders open the seller market they used to miss, while keeping decisions and data in-house. This cycle rests on four consent scopes, seven marketplace metrics, and nine agent types, and the final decision is always the officer's. AMALend's place is clear too: we don't lend; we supply the platform into the institution's subscription, and revenue share and marketplace terms are agreed with partners. How do we start safely?

## 45. Start in shadow mode, expand on agreed metrics

_1:12 · 179 words_

These four steps are our proposed pilot. We install in the lender's Azure subscription with Bicep and azd, and run in shadow mode beside existing underwriting. AMALend's results are only recorded, never used for decisions. We agree pass metrics together, compare against your current scorecard as the control group, and widen the seller, marketplace, and automation scope only when the bar is met. Decisions stay unchanged, so if we miss the bar, we stop.

The table lists metrics to confirm. Early warning led by 67.9 days on average in validation, but must be re-measured against real delinquency records. Fairness raised an industry gap alert, but mediation analysis found no evidence of an industry-specific effect, and the sample is small. Processing time needs the automated p95 of about 2.7 minutes plus officer review; cost needs the technology cost of about $1.70 plus labor.

Before the pilot we must resolve console identity integration, a public certificate, and marketplace API contracts. Whether to continue or stop is always the institution's call, on pre-set criteria and measured values. Finally, let me sum up.

## 46. Let's open marketplace seller lending with lenders

_0:50 · 125 words_

Let me sum up. The four numbers on top are the proof. On hard memos where rules alone got 22.2%, we reached 84.7%, and in the validation scenario all 258 first missed payments were flagged, 67.9 days early on average. Intake to a grounded opinion takes about 2.7 minutes at p95, and tech cost is about $1.70 per application.

So a lender opens the seller market it used to miss, sees risk first, and keeps decisions and data inside. Start small in shadow mode, and widen only past agreed metrics. Evidence for each judging criterion is collected in Appendix A21. So my final ask: join a shadow-mode pilot as a partner financial institution, and set the pass metrics with us. Thank you. Questions are welcome.

## 47. Appendix (appendix)

_0:18 · 45 words_

This is where the appendix starts. I'll skip it during the talk, and in Q&A I'll jump straight to the slide that fits your question and show you the detailed evidence. The rubric map on the last appendix slide tells you which slide to open.

## 48. Network: closed by default, opened briefly only in deploy windows (appendix)

_0:59 · 148 words_

For Q&A, here's the short version. The VNet is 192.168.0.0/16, with 7 subnets (2 for the egress firewall), 5 NSGs, and 12 Private DNS zones, and PaaS services are reachable only through Private Endpoints. There are 11 of them, including the rules store. We removed the old Functions integration subnet and its NSG on 2026-12-20. Internet ingress is a single WAF, and deploy windows open to the operator IP only while the work runs. ACR is the exception: we can't know the build agent's IP, so it's fully public only during builds. The certificate is self-signed, and at production cutover we'll switch to a public CA and a single Entra entry point, per ADR-011. Egress from the agent and app subnets goes through an Azure Firewall Basic allow list; the demo keeps it in Audit, logging only, and Enforced blocking is switched on separately before production, per ADR-016.

## 49. Keyless auth: 15 managed identities, scoped per role (appendix)

_0:36 · 89 words_

For Q&A, here's the short version. We keep no credential strings in the apps, and we split permissions across 15 user-assigned managed identities, one per role. The credit rules store has separate read and write identities. Each worker sends and receives only on its own queues and topics. The KEDA scaler's Data Owner role and id-smoke's check scope are the broadest, so we wrote in the threat model that this isn't strict least privilege. And the azd environment file holding secrets in plain text is on the limitations slide.

## 50. Components and stores: one write path (appendix)

_0:28 · 71 words_

For Q&A, here's the short version. The console only reads Cosmos. Decisions go out through Service Bus, and the workers validate them again. Between components, only versioned Pydantic contracts that are frozen with extra=forbid pass back and forth, and agents never call each other directly. One thing we documented: if we pause Service Bus day to day, application processing stops too, and only consent revocation and expiry keep going through job-wake.

## 51. Orchestration: the state graph owns the flow (appendix)

_0:34 · 86 words_

For Q&A, here's the short version. Each application is driven by Service Bus workers through a deterministic state graph stored in a Cosmos document, and it stops at the officer wait. We switched from Durable Functions to this design on 2026-12-19, as recorded in ADR-014. Incomplete data and policy failures also go to the officer, and there's no auto-approval anywhere. One limitation is on the limitations slide: the policy circuit breaker works per worker replica, so when we scale out, a global open state isn't guaranteed.

## 52. Only versioned contracts pass between steps (appendix)

_0:19 · 47 words_

For Q&A, here's the short version. Only these versioned contracts pass between steps, and every one of them is frozen with extra=forbid. When something fails, the system converges on handing the case to a person, never on auto-approval, and the contracts are what make every run reproducible.

## 53. Read within consent, delete when done, keep the evidence (appendix)

_0:27 · 68 words_

For Q&A, here's the short version. Consent is a 365-day HMAC-signed token. For each consent, a lifecycle state machine stored in Cosmos waits for expiry or revocation, then deletes the source data and leaves a deletion proof. Thanks to the fence, the smoke test's deletion proof finished in 20 seconds instead of waiting out a 30-minute grace period. This is implementation evidence; we don't claim actual regulatory compliance.

## 54. Microsoft tech ① Compute · network · security (appendix)

_0:46 · 114 words_

For Q&A, here's the short version. We first built the flow on Durable Functions. But because of the always-ready fixed cost and the lack of visibility into flow state, we switched to Service Bus and Container Apps workers on 2026-12-19, as recorded in ADR-014. The services live in the same internal Container Apps environment. The early design estimated App Gateway at 370 dollars a month, but that didn't match the actual bill, so we don't use that number. The big bill items are on the cost slide. The alternatives we dropped were keeping Durable, a hybrid setup, Front Door Premium, and an always-public network with Bastion, and each ADR records why we rejected them.

## 55. Microsoft tech ② Data · observability · IaC (appendix)

_0:38 · 95 words_

For Q&A, here's the short version. The configuration counts are based on the repository structure. There are four alert rules: agent step failure, policy circuit open, gateway 429, and runtime exceptions. On top of those, there's a separate Log Analytics daily cap alert and a Service Bus dead-letter alert. The limitation that deployment tests and PSRule run outside CI is on the limitations slide. We dropped Service Bus Standard because it has no Private Endpoint. And we dropped Foundry Workflows and Agent Framework because they're weak on long waits and on integrating with deterministic policy.

## 56. Microsoft tech ③ Foundry · AI · gateway (appendix)

_0:43 · 108 words_

For Q&A, here's the short version. Models are swappable parts, while the channel, the limits, and the input defenses stay fixed. We evaluated Decision-1.1 classification on the same 9,737 transactions against a rules-only setup, and the cost was 0.0024 dollars for 10 applications. New deployments have to be created at final capacity from the start, because when we raised a deployment created at 1 up to 50, the call limit stayed at 1 per minute. Data Zone Standard still isn't in-country processing, and PTU is too expensive at demo scale, so we left those as production cutover tasks. We'll adopt APIM Standard v2 or higher at production cutover.

## 57. 8 scenes where marketplace data changed or held the decision (appendix)

_0:34 · 84 words_

For Q&A, here's the short version. These are the 8 usd-v2 demo scenes from the synthetic seller scenarios. We decided the same application twice, once with cash_only and once with the full data, and the console shows the two side by side, pinned by test_usd_scenes.py. In the KRW v4 counterfactual A/B, 5 decisions and 4 limits also changed across 21 sellers, but those are historical values we haven't re-measured in USD. All of these are policy reactions, not actual approval results or loss reduction.

## 58. Decisions live in ADRs, changes in tests (appendix)

_0:27 · 68 words_

Here's the short version for Q&A. We recorded our design decisions in 16 ADRs. ADR 006 was superseded by 011. And 001, which chose Durable Functions, was superseded by 014, which moved us to Service Bus workers. In CI, we run offline pytest, Bicep compilation, image builds with Trivy scanning, and weekly Dependabot. IaC linting, Bicep deployment tests, and reproduction in a fresh subscription are still outside CI.

## 59. Quality evidence ① Load · classification · early warning (appendix)

_1:12 · 179 words_

Here's the short version for Q&A. The SLOs we set in the design are a p95 of 10 minutes or less from intake to the officer queue, and an agent step success rate of at least 99%. The latest measurements are 2.7 minutes and 100%, so both are met. In our first load run on November 28, with 44 applications, 429s held step success to 83.2%. So we raised TPM, and in the balanced run of 48, all 144 steps succeeded. After we switched to Service Bus workers, the first run came in at a p95 of 6.2 minutes and 95.0%, short of the SLO. We diagnosed the analyst's 429s and added a cap, and the re-measurement was a p95 of 2.7 minutes and 100%. But we never actually hit the cap, so its effect isn't verified yet. For observability, workers carry the message's traceparent, so one trace spans several roles, and a whole application is tied together by application_id. The classification evaluation cost $0.0024 for all 10 applications, about $0.00024 per application, and the early-warning evaluation cost $0.71.

## 60. Quality evidence ② Grounding · fairness · injection (appendix)

_0:23 · 57 words_

Here's the short version for Q&A. The final grounding pass was 100% for both models, and the review pass was 94.1% for sol and 82.3% for luna. On fairness, industry alerts fired every run, but mediation analysis found no statistical evidence of an industry-specific effect. All the samples are small, so we read these as trends only.

## 61. Cost: measured, calculated and estimated, labeled separately (appendix)

_0:37 · 93 words_

Here's the short version for Q&A. Most of the AI cost per application comes from the analyst, sol. Content Safety and Defender for AI tokens scale with model calls, so from December 20 we moved them out of fixed cost and into per-application overhead. The fixed cost comes from the first full 7-day window after the cutover, excluding Application Gateway; keeping the console entry point on all month makes it $1,138.94. In early warning, sol gives the same results as luna at about 10.6 times the cost, so luna is our operating model.

## 62. A few commands reproduce it in another subscription (appendix)

_0:22 · 55 words_

Here's the short version for Q&A. Because the network is private, the operator IP has to be opened briefly. That's the decision in ADR-004. When you rebuild after a teardown, run azd provision first. Recently, opening or closing the deploy window got down to about 30 seconds, and an image swap to about 83 seconds.

## 63. Known limits to resolve before the pilot (appendix)

_0:29 · 73 words_

Here's the short version for Q&A. These are the limits we have to resolve before the pilot, the ones I mentioned on the adoption approach slide in the main deck. On November 27, a tenant governance actor stopped the App Gateway and we had to recover it. Now we stop it deliberately between demos to save cost. The repository doesn't build inbound blocking for the USD cutover, so that needs a separate control.

## 64. Section D: 7 principles reshaped by real deployment and failures (appendix)

_0:22 · 55 words_

Here's the short version for Q&A. The Section D deliverables are the architecture white paper, docs/thought-leadership.md, and our English and Korean dev blog at freeman9844.github.io/ms-ama-04. This table is a record of where our initial design assumptions broke in real deployment, load testing and rehearsals, and how we fixed each one in code and in runbooks.

## 65. 39 threat items and legal provisions mapped to controls and status (appendix)

_0:54 · 136 words_

Here's the short version for Q&A. The threat model has 27 STRIDE items and 12 AI risk items, each with its control, evidence and status. Verified means test or measured evidence. Demo-mitigated means a control accepted only for the demo. We also mapped provisions of the Credit Information Act, the Personal Information Protection Act, the Financial Consumer Protection Act, the Electronic Financial Supervisory Regulation, and the AI Basic Act to our controls. The biggest gap is cross-border processing from Global Standard inference, and pilot gate G1 closes it with an in-country deployment or a legal review. While any of G1, G2, G4, or G5 is open we run on synthetic data only; with only G3 left, we run in shadow mode, which isn't used for decisions. This mapping is a design index, not a legal review.

## 66. Scaling path and failure domains: what grows, and where it goes when it stops (appendix)

_0:44 · 109 words_

Here's the short version for Q&A. For scaling, KEDA watches the Service Bus queue length and scales workers from zero up to each stage's cap. On the model side, APIM splits capacity by per-agent TPM. The open items for production are that the circuit breaker works per worker replica, that we run in a single region, and that APIM Developer has no SLA. For each failure domain, we defined the impact and how it's isolated. We confirmed policy failures and partial source failures with fault injection, and model 429s with load measurements. The principle is fail-closed. We never create a path where an application gets approved without an assessment.

## 67. Officer chat finds and cites only the manual for the rules that fired (appendix)

_0:50 · 124 words_

Here's the short version for Q&A. When an officer asks a question in chat, we pseudonymize it first. Then we narrow by this decision's rule version and the codes that fired, find the manual passages in Azure AI Search, and add them as evidence. The model uses those passages only to explain a rule's intent and how to check it, and it cites them by manual path. The source is an English manual reviewed in the repository, and the publish Job indexes the revision published to WORM. If search fails, the chat still answers, just without the manual. We deployed it live on 2026-12-23, and on an R108 question we confirmed the manual.R108.verify citation and no drift. We haven't measured hybrid search quality yet.

## 68. Evaluation criteria ↔ slide map (appendix)

_0:14 · 35 words_

Here's the short version for Q&A. This table maps each evaluation criterion to the slides in the main deck and the appendix that cover it. Name a criterion, and I'll jump straight to that slide.
