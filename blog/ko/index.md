---
layout: page
title: 한국어
lang: ko
permalink: /ko/
---
<p>백서: <a href="{{ "/ko/white-paper/" | relative_url }}">에이전트를 대출 결정 경로에 넣을 때</a></p>
{%- assign first_post = nil -%}
{%- assign last_post = nil -%}
{%- for ep in site.data.episodes -%}
  {%- for p in site.posts -%}
    {%- if p.ref == ep.ref and p.lang == "ko" -%}
      {%- unless first_post -%}{%- assign first_post = p -%}{%- endunless -%}
      {%- assign last_post = p -%}
      {%- break -%}
    {%- endif -%}
  {%- endfor -%}
{%- endfor -%}
{%- if first_post %}
<p><a href="{{ first_post.url | relative_url }}">1편부터 읽기</a> · <a href="{{ last_post.url | relative_url }}">최신 편</a></p>
{%- endif -%}
{%- assign listed = 0 -%}
{%- assign cur_part = 0 -%}
{%- for ep in site.data.episodes -%}
  {%- assign entry = nil -%}
  {%- for p in site.posts -%}
    {%- if p.ref == ep.ref and p.lang == "ko" -%}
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
<h2>제{{ pt.id }}부 · {{ pt.title_ko | escape }}</h2>
<p class="part-intro">{{ pt.intro_ko | escape }}</p>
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
<p>아직 글이 없습니다.</p>
{%- endif %}

<p><a href="{{ "/en/" | relative_url }}" lang="en">English list</a></p>
