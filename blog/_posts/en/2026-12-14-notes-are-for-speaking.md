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

The agent closed #118, and in #123 told Dependabot to ignore only `opentelemetry-instrumentation-*` at 0.67b0 and above. 0.66.x patches still come through, and once azure-monitor allows 0.67 the rule can go. With the rule in place, Dependabot opened #124 with just fastapi 0.166→0.168 and the httpx instrumentation 0.66b1→0.66b3. It passed and was merged.

## Bringing the deck up to the recordings

> Please update the deck based on the updates so far.

No new slides. #125 put the facts from the 14th's recordings into slides 17, 30, 31 and 32. The healthy loan finished its 26 weeks on its own. Another seller showed a hardship signal, stopped at week 13, and its notice went out after officer approval. The "7 contacts in 7 days" fair-contact limit actually triggered, so the case went to officer approval instead of an automatic notice. The development-process slide got the new Dependabot rule, and the 2-minute-51-second English 26-week demo video, with 21 subtitles, went into the repository.

## A note has to be something you say

The next request was long. I pasted slide 1's whole note and showed how much of it I wanted to keep. Shortened, it went like this:

> Please change the speaker notes so they fit the talk better. For example, slide 1 says 'Start of presentation. There are many small sellers who sell steadily on online marketplaces and get settled, but … designed so the officer makes the final decision. All figures are based on synthetic data and the evidence is marked with labels and run IDs. The baseline code is …' but it would be better to leave out what seems unnecessary or too detailed, as in … . Also, I speak a little fast, so please flesh out what the speaker notes say.

The agent rewrote the notes on all 40 slides of the Korean and English decks (#127). Stage directions like "Start of presentation." came out of the spoken text, along with commit hashes, run IDs, capture dates, file paths, and ADR and rubric codes. In their place, each slide got why it matters, how to read the screen, and how to lead into the next slide. The main slides grew by about 20%, with not a single new number.

The evidence that came out wasn't thrown away. It sits at the end of each note as one or two "Q&A reference:" lines. You don't read them during the talk, but they're right there when a question comes.

The time estimate got corrected too. The old header said 64 minutes 3 seconds, which didn't match the length of the notes. Recomputed at the same rate, the old notes were already 73 minutes 19 seconds, and the new ones are 80 minutes 37 seconds. I talk fast, so the real talk will be shorter.

The merge went through, but local main couldn't follow. `capstone.pptx` was open in PowerPoint, so the file was locked. On the afternoon of the 16th I said "please finish the change". The lock was gone by then, and local main caught up with the merged version.

## Takeaway

Speaker notes are not a list of evidence. They're sentences to say out loud. Commit hashes and run IDs are accurate, but read to an audience they carry nothing. Delete them, though, and the evidence for answering a question is gone. Give the spoken part and the look-it-up part separate places in the same note, and you keep both. Dependencies work the same way. If an update will keep failing for the same reason, don't close it every week. Write a rule that blocks just that version range, together with the condition for lifting it.
