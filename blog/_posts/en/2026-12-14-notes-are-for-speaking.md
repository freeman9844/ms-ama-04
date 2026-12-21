---
layout: post
title: "Speaker notes are not for reading"
date: 2026-12-14 09:00:00 +0900
lang: en
ref: day-42
days: "2026-12-14 – 2026-12-16"
permalink: /en/day-42/
summary: "Dependabot proposed a telemetry update that had already been blocked once, so a rule now ignores only that version range. One segment of a demo video was re-shot and a 3D cut of the brand video was made. Then the deck picked up the new recordings, and the speaker notes on all 40 slides were rewritten as sentences to say out loud instead of commit hashes and run IDs."
---
[The last entry](../day-41/) ended with one loan run on the live deployment from application to repayment, and with English narration and subtitles added to the reviewer demo video. That video got another pass on the 14th. It shows a healthy loan, a camping-gear seller, running its 26 post-loan weeks on its own: it gets a Medium alert in week 6 and keeps going to the end. The part up to confirming the alert was good. What came after it wasn't.

> The recording is good up to the live Medium alert check, but from the 'Continuing autonomously at two-times speed' part I'd like it to focus on the Agent Watch journal. Can you change just that part?

The agent left everything before and after untouched and replaced only that 10.70-second segment with a live capture pinned to the Agent watch journal. The chart and journal climb from week 9 to week 26 at double speed, and you can see Medium step down to Watch in week 20. One narration line was rewritten to match the screen, and the 14 subtitles after it were shifted by 3.467 seconds. The video came to 2 minutes 50.9 seconds.

Late that night, in another workspace, I also had a 3D version made of "The Missing Beat", the 60-second English brand video.

> Can you make a version of The Missing Beat with some 3D effects? Please save the new video under a different name from the previous one.

It got solid neon objects with floor reflections, close-ups on the SALES and DEPOSIT shots, and lighting that moves on the beat. Narration and music are the original. The original stayed, and the 3D cut went into the same PR under a different name.

## When a blocked update comes back

On the morning of the 15th I asked for the pile of PRs to be cleared.

> Check the PRs and merge them if there are no conflicts.

The two video PRs, the English narration procedure and the brand video, merged without conflicts. The one that stuck was Dependabot's #118. It bumped the OpenTelemetry httpx instrumentation to 0.67b1 again, the same change that broke the evals image build in [the last entry](../day-41/). The newest `azure-monitor-opentelemetry`, 1.8.13, still required anything below 0.67b0. However many times it was reopened, this PR would fail for the same reason.

Dependabot is the GitHub feature that periodically scans a repository's dependency files and opens bump PRs when new versions come out. It's convenient, but it knows nothing about "this version can't go in yet." Close the PR and on the next cycle it opens the same version, or the next beta, again. Closing alone never ends it. The configuration file needs an ignore rule.

The agent closed #118, and in #123 told Dependabot to ignore only `opentelemetry-instrumentation-*` at 0.67b0 and above. Two entries joined the existing `ignore` list in [`.github/dependabot.yml`](https://github.com/freeman9844/ms-ama-04/blob/main/.github/dependabot.yml), next to the one that already held back azure-functions major bumps.

```yaml
# azure-monitor-opentelemetry 1.8.13 pins these to <0.67b0; lift once it allows 0.67.
- dependency-name: "opentelemetry-instrumentation-*"
  versions: [">=0.67b0"]
```

The wildcard covers the whole family of instrumentation packages, not just httpx. `azure-monitor-opentelemetry` pins them together, so letting one through would just move the same conflict to another image. The range is written as `>=0.67b0`, beta tag included. 0.66.x patches still come through, and once azure-monitor allows 0.67 the rule can go. The important part is that the lifting condition lives in the comment right next to the rule. The syntax is in GitHub's [Dependabot options reference](https://docs.github.com/en/code-security/dependabot/working-with-dependabot/dependabot-options-reference).

With the rule in place, Dependabot opened #124 with just fastapi 0.166→0.168 and the httpx instrumentation 0.66b1→0.66b3. It passed and was merged. That one PR touched four requirements files: API, console, evals and orchestrator. Several images share the same libraries, so bumps have to land together or the images drift apart.

## Bringing the deck up to the recordings

> Please update the deck based on the updates so far.

No new slides. #125 put the facts from the 14th's recordings into slides 17, 30, 31 and 32. The healthy loan finished its 26 weeks on its own. Another seller showed a hardship signal, stopped at week 13, and its notice went out after officer approval. The "7 contacts in 7 days" fair-contact limit actually triggered, so the case went to officer approval instead of an automatic notice. The development-process slide got the new Dependabot rule, and the 2-minute-51-second English 26-week demo video, with 21 subtitles, went into the repository.

The video isn't only for the deck. The [fallback document](https://github.com/freeman9844/ms-ama-04/blob/main/docs/demo/fallback.md), which says what to play if the live demo breaks on the day, gained a line too. If there's no first-choice recording made by the presenter, the post-loan scenes on slides 17 and 30 fall back to this repository video. How it was shot is in the [post-loan video spec](https://github.com/freeman9844/ms-ama-04/blob/main/docs/demo/postloan-video-spec.md). The double-speed segment fixed on the 14th is part of its section 8.5, the live 26-week re-recording procedure, as "Agent watch journal main focus". The same PR also settled the Korean translation of "hardship". The deck, the notes and the fallback document had a mix of words, and they now all use the console's term, "상환 곤란 신호" (repayment-difficulty signal). When the screen and the speaker use different words, an audience easily assumes they mean different things.

## A note has to be something you say

The next request was long. I pasted slide 1's whole note and showed how much of it I wanted to keep. Shortened, it went like this:

> Please change the speaker notes so they fit the talk better. For example, slide 1 says 'Start of presentation. There are many small sellers who sell steadily on online marketplaces and get settled, but … designed so the officer makes the final decision. All figures are based on synthetic data and the evidence is marked with labels and run IDs. The baseline code is …' but it would be better to leave out what seems unnecessary or too detailed, as in … . Also, I speak a little fast, so please flesh out what the speaker notes say.

The agent rewrote the notes on all 40 slides of the Korean and English decks (#127). Stage directions like "Start of presentation." came out of the spoken text, along with commit hashes, run IDs, capture dates, file paths, and ADR and rubric codes. In their place, each slide got why it matters, how to read the screen, and how to lead into the next slide. The main slides grew by about 20%, with not a single new number.

The evidence that came out wasn't thrown away. It sits at the end of each note as one or two "Q&A reference:" lines. You don't read them during the talk, but they're right there when a question comes.

The time estimate got corrected too. The old header said 64 minutes 3 seconds, which didn't match the length of the notes. Recomputed at the same rate, the old notes were already 73 minutes 19 seconds, and the new ones are 80 minutes 37 seconds. I talk fast, so the real talk will be shorter.

The merge went through, but local main couldn't follow. `capstone.pptx` was open in PowerPoint, so the file was locked. On the afternoon of the 16th I said "please finish the change". The lock was gone by then, and local main caught up with the merged version.

## Slide 1's note, before and after

The notes live inside the deck file, but they're also exported to a [speaker script](https://github.com/freeman9844/ms-ama-04/blob/main/docs/deck/capstone.script.md) so they're easy to read and edit. Each slide heading carries an estimated time and a character count (the Korean script counts Korean characters). Slide 1 alone shows the shape of the change.

| Item | Before | After |
|---|---|---|
| Slide 1 length | 1 min 20 s · 469 chars | 2 min 30 s · 831 chars |
| First sentence | "Start of presentation. There are many small sellers…" | "Hello. AMALend, which I'm introducing today, is…" |
| Synthetic-data disclaimer | near the end, in one sentence with run IDs | at the very start, right after the greeting |
| Evidence (baseline commit, load run, capture date) | read aloud in the body | split into one "Q&A reference:" line |
| Last sentence | ends on a list of evidence | "On the next slide…", leading into slide 2 |
| Script header | 40 slides · est. 64 min 03 s | 40 slides · est. 80 min 37 s |

Most of the 362 added characters describe the screen. The new note walks through the four cards at the bottom of slide 1 from left to right: the four kinds of data used in underwriting, the nine agents, the processing time measured on 48 synthetic applications, and the Bicep files that rebuild the environment. The old note never mentioned the cards at all. The audience was looking at the screen while the speaker read run IDs that weren't on it.

Slide 2 changed the same way. It used to start with a memo-style label, "One-line key message:", and now opens with "Now let me summarize today's talk on one slide." The "On the next slide…" at the end of slide 1 runs straight into slide 2's first sentence, so the talk doesn't stall when the slide changes. With one bridge sentence like that on every slide, the speaker spends less time pausing to remember what comes next.

## Takeaway

Speaker notes are not a list of evidence. They're sentences to say out loud. Commit hashes and run IDs are accurate, but read to an audience they carry nothing. Delete them, though, and the evidence for answering a question is gone. Give the spoken part and the look-it-up part separate places in the same note, and you keep both. The spoken part needs sentences that point at what's on screen and a sentence that crosses to the next slide. Dependencies work the same way. If an update will keep failing for the same reason, don't close it every week. Write a rule that blocks just that version range, together with the condition for lifting it.
