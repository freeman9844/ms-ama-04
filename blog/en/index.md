---
layout: page
title: English
lang: en
permalink: /en/
---
<p>White paper: <a href="{{ "/en/white-paper/" | relative_url }}">Putting Agents on the Lending Decision Path</a></p>
{%- assign first_post = nil -%}
{%- assign last_post = nil -%}
{%- for ep in site.data.episodes -%}
  {%- for p in site.posts -%}
    {%- if p.ref == ep.ref and p.lang == "en" -%}
      {%- unless first_post -%}{%- assign first_post = p -%}{%- endunless -%}
      {%- assign last_post = p -%}
      {%- break -%}
    {%- endif -%}
  {%- endfor -%}
{%- endfor -%}
{%- if first_post %}
<p><a href="{{ first_post.url | relative_url }}">Start from episode 1</a> · <a href="{{ last_post.url | relative_url }}">Latest episode</a></p>
{%- endif -%}
{%- assign listed = 0 -%}
{%- assign cur_part = 0 -%}
{%- for ep in site.data.episodes -%}
  {%- assign entry = nil -%}
  {%- for p in site.posts -%}
    {%- if p.ref == ep.ref and p.lang == "en" -%}
      {%- assign entry = p -%}
      {%- break -%}
    {%- endif -%}
  {%- endfor -%}
  {%- if entry -%}
    {%- if ep.part != cur_part -%}
      {%- if listed > 0 -%}
</ul>
      {%- endif -%}
      {%- for pt in site.data.parts -%}
        {%- if pt.id == ep.part -%}
<h2>Part {{ pt.id }} · {{ pt.title_en | escape }}</h2>
<p class="part-intro">{{ pt.intro_en | escape }}</p>
          {%- break -%}
        {%- endif -%}
      {%- endfor -%}
<ul class="post-list">
      {%- assign cur_part = ep.part -%}
    {%- endif -%}
    {%- assign listed = listed | plus: 1 -%}
<li><span class="post-meta">{{ ep.days | escape }}</span><h3><a class="post-link" href="{{ entry.url | relative_url }}">{{ entry.title | escape }}</a></h3><p>{{ entry.summary | escape }}</p></li>
  {%- endif -%}
{%- endfor -%}
{%- if listed > 0 %}
</ul>
{%- else %}
<p>No entries yet.</p>
{%- endif %}

<p><a href="{{ "/ko/" | relative_url }}" lang="ko">한국어 목록</a></p>
