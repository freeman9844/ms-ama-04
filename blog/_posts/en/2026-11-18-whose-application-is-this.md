---
layout: post
title: "Whose application is this?"
date: 2026-11-18 09:00:00 +0900
lang: en
ref: day-17
days: "2026-11-18"
permalink: /en/day-17/
summary: "I asked for a flashier site, but what really had to hold were two pieces of state: which business the application belonged to, and how far it had really progressed."
---
[The last entry](../day-16/) started this blog with a 16-episode outline and called that day the last one. The next day I was back on the customer side of the demo. A seller can select a business, apply for working capital and follow the application. Between those screens, one piece of information matters more than the logo: whose application am I looking at? Right after submitting, with no decision yet, the waiting screen and its menu still had to keep the business, so I reviewed the design against that transition. By the end of the day, the progress half needed the same scrutiny.

## What I meant by “flashier”

Just after midnight we had pinned the customer console to one business. A seller picked a business on its own screen first, and every menu, including the application form, then opened for that business. That change was deployed and checked live before I asked the next question.

I asked the agent if it could make the site flashier. Its first answer was an inventory, not a palette: one stylesheet with 24 base color tokens, no gradients, three shadows, and a content security policy (CSP) that ruled out external fonts. Then it asked why. Was this for a first impression, or should it look like a real service? I said the latter. That split the work. The customer console should read like a consumer finance app, with large numbers, cards, and visible progress. The officer console should feel like business software such as the Azure portal. We changed both on shared tokens.

Of three browser mockups (a reinforced portal look, a fintech-app style, and a dark glass style that made long assessments hard to read), I picked option B, the fintech app.

## Following one application

The review of the seller-first change had found two issues. One was the English catalog: the new screen was called “고객 선택”, a string the repayment-plan screens already translated as “Customer choice”. Renaming it “사업자 선택” (“Select business”) avoided the collision. The other was more interesting: the menu forgot the business right after submission.

On submission the console sent a start request to a queue, then returned an HTTP 303 redirect to the status page. A 303 tells the browser to fetch a different page; it says nothing about whether the background worker has finished. The first GET finding no application document was normal. The menu, however, took its business context only from that document. The missing name was a timing dependency, not a failed write.

We didn't make submission wait for the worker. We carried the selected business through the redirect and into the next refresh URL. The status route then had three cases:

| What the status route finds | Business shown in the menu | Reason |
|---|---|---|
| An application document exists | The business recorded in the document | A stale link must not override stored information. |
| No document yet, but the URL names a listed demo business | The business from the URL | The seller can wait without losing navigation context. |
| No document and no recognized business in the URL | No selection | An unknown value should not be presented as a fact about the applicant. |

The URL is a **navigation hint**, not proof of ownership. That distinction defines the regression test. Rendering a completed application never exercises the bug. The test requests the status page for an application with no document yet. With a listed business, the menu links and the refresh URL keep it. With an unknown value like `nope`, neither does.

## Why a stylesheet alone wasn't enough

The agent counted 30 templates and 56 test assertions that located screen structure by class name. Restyling the CSS alone kept those tests intact but couldn't add elements the HTML lacked, such as a card showing a large amount. A full redesign meant reworking the application-detail and loan screens, each around 28 KB of template. We took the middle option: shared styles, plus template edits only where the reading order had to change, such as the business picker and the application overview.

The overview gained a hero card with the amount, the term, and four stages: submission, data review, officer review, and outcome. Each stage kept its text, and the current one got `aria-current="step"`, so color didn't carry the meaning alone. Cards collapsed to one column at 720px and below. The CSP stayed as it was.

The final review caught something the mockups hid: the spec's brighter blue, `#3182f6`, dropped link and collapsible-heading text below WCAG AA contrast. We departed from the spec. Secondary text went from `#8b95a1` to `#626d7a`, buttons to `#1f6ee8`, and keyboard focus became clearly visible. All 5,446 tests passed.

## Three checks after deployment

Deploying the console image took about ten minutes. The first live request then timed out. Rebuilding would have shipped the same code again without testing whether a request could reach it. The Application Gateway was stopped, and starting it took roughly nine more minutes.

We then separated **reachability, version, and behavior**. With the deployment window closed, the customer and officer pages returned HTTP 200. The served stylesheet contained the new design. The picker showed business cards, and the selected business's overview showed the amount-and-progress card. A 200 from yesterday's console would also have been a 200. And a correct overview still didn't test the waiting-page timing. Each check answered a different question.

## The card that said too much

That evening I switched models and asked for a fresh review against what a real customer would expect. The verdict was “approve after fixes”, and the top finding was in the card I had just admired. The redesign mapped every ended application, including `failed`, to the outcome stage. If a consent request failed during intake, the card still marked data review and officer review as done. A customer would reasonably believe an officer had looked at their application. The amount had a similar problem. When an approval record lacked an amount, the card fell back to the requested amount under the label “Approved amount”.

The fix, merged the next morning, reads the application's own timeline. A stopped application marks its last confirmed stage as “Processing stopped” and nothing beyond it; with no timeline, it guesses nothing. The requested amount is labeled as requested, and a missing approved amount says so. The paired tests make the difference concrete: a `failed` application whose history holds only `received` shows zero completed stages, and one that reached `consent_granted` shows one. Before the fix, both showed three.

None of the deployment checks could have caught this. They proved the card rendered, not that it told the truth.

## Takeaway

When asking an agent to make a demo feel real, give it one journey to preserve, and include the path that fails. “Pick a business, apply, and come back to the same business” is a better acceptance check than “make it look finished”. A stopped application must tell that story honestly too.
