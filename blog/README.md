# Blog source

Jekyll site (minima theme) published to GitHub Pages at
https://freeman9844.github.io/ms-ama-04/ by the workflow `.github/workflows/blog-pages.yml`
(at the repository root, not inside `blog/`).
Every entry exists in English and Korean. Keep it anonymous: no real names, employers,
customers, internal IDs, hosts or local paths.

## Checks

Run from the repository root (needs Python 3.12, `pyyaml`, `tzdata`):

```
python -m blog.tools.scan_sensitive --denylist <private-denylist> blog   # sensitive-data scan, exit 0 = clean
python -m blog.tools.check_site blog                                     # structure check, exit 0 = clean
python -m pytest -q -p no:cacheprovider blog/tools/tests                 # tool tests
```

`check_site` also checks the series structure: every episode has a known `part`, every part
in `parts.yml` has a positive `id` (listed in ascending order) and both titles and intros,
episodes keep their parts contiguous and in ascending order, and every body link to an episode
uses the form `../day-NN/` and points to a known `ref`. A link counts as an episode link when
its last path segment is `day-NN` (inline, titled or reference-style); asset paths such as
`assets/day-12/flow.png` are not.

`scan_sensitive` also reads an optional private denylist (`--denylist <file>` or the
`BLOG_DENYLIST` environment variable). Keep that file outside the repository and never commit it.

`scan_sensitive` reads every UTF-8 text file under `blog/` except `tools/` (not published).
Files that are not UTF-8 text, such as images and other binaries, are skipped, so check them
by hand before committing (EXIF/GPS metadata, visible names, IDs, hosts or paths in screenshots).

The workflow runs both checks (without the private denylist) before the Jekyll build;
either failing stops the deploy.

## White paper pages

The white paper lives only in `docs/thought-leadership.md` (Korean original) and
`docs/thought-leadership.en.md`. The workflow runs
`python -m blog.tools.stage_whitepaper docs blog` before the checks; it writes
`blog/<lang>/white-paper.md` (git-ignored, permalink `/<lang>/white-paper/`), points repository
links to GitHub and wraps the body in `{% raw %}`. Edit the `docs/` files, never the staged copies.
The white paper is the one signed page: it keeps the author's name, so a private denylist that
contains that name will flag the staged copies. Everything else stays anonymous.

## Update workflow

1. Build the private digest bundle for the new days (outside the repository; never commit it).
2. Write the posts from the digests: the English post first, then the Korean one, and add the
   `ref` with its `part` to `_data/episodes.yml`. A new part also needs an entry in
   `_data/parts.yml`.
3. Keep the series readable from episode 1 to the end:
   - The first paragraph continues from the previous episode, using only facts in that episode.
   - Link a thread that continues an earlier episode with a same-language relative link,
     `[..](../day-NN/)`.
   - Korean opens with "안녕하세요." and stays in a conversational blog voice. English opens
     without a greeting, by connecting to the previous episode or with a scene, in a
     conversational first person.
   - The `summary` stands on its own, because it appears in the next episode's
     "Previously" box. Name earlier episodes by their topic, never "this post" or "the last
     post", which would point at the wrong episode inside that box.
   - The newest episode shows "Next episode in progress". Adding the next entry to
     `episodes.yml` turns it into a link automatically; no edit to the earlier post is needed.
4. Run the checks above: `scan_sensitive` with `--denylist`, `check_site`, then `pytest`.
5. Push to `main`. Any change under `blog/` (or to the workflow file) triggers
   `.github/workflows/blog-pages.yml`, which checks, builds and deploys the site to
   https://freeman9844.github.io/ms-ama-04/. A pull request runs the same checks and build
   without deploying.

## Layout

```
blog/
  _config.yml            site settings (baseurl /ms-ama-04)
  _data/episodes.yml     episode order: {ref, days, title_en, title_ko, part}
  _data/parts.yml        parts: {id, title_en, title_ko, intro_en, intro_ko}
  _layouts/post.html     post layout (language switch, series navigation, covered days)
  _includes/lang-switch.html
  _includes/series-nav.html  part line, "Previously" box, previous/next links
  _posts/en/             English posts
  _posts/ko/             Korean posts
  en/index.md, ko/index.md   per-language lists, oldest first, grouped by part
  en/white-paper.md, ko/white-paper.md   generated in CI from docs/ (git-ignored)
  index.md               landing page
  assets/main.scss
  tools/                 Python checks and the white paper stager (excluded from the site)
```

## Post front matter

```yaml
---
layout: post
title: "Picking Up Where a Login Error Left Off"
date: 2026-10-26 09:00:00 +0900   # first day of the range, 09:00 KST
lang: en              # en | ko
ref: day-01           # day-NN, shared by the en/ko pair
days: "2026-10-26"    # verbatim from _data/episodes.yml
permalink: /en/day-01/   # always /<lang>/<ref>/
summary: "Shown in the list and in the next episode's Previously box."
---
```

- File name: `_posts/<lang>/YYYY-MM-DD-<slug>.md`; the en and ko files of one `ref`
  use the same date and slug.
- Every `ref` must be listed in `_data/episodes.yml`, and every listed `ref` needs both posts.
- Every `episodes.yml` entry needs a `part` listed in `_data/parts.yml`, and each part's
  episodes must be contiguous and in ascending part order.
- Exactly one takeaway heading: `## Takeaway` (en) or `## 오늘의 교훈` (ko).
- Wrap any literal `{{` or `{%` in a post with `{% raw %}` … `{% endraw %}`.
