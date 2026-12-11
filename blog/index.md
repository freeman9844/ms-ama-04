---
layout: default
lang: en
---
<p class="eyebrow">Azure / Engineering log</p>
<h1>Agent Dev Diary</h1>
<p>Building a cash-flow lending demo with GitHub Copilot CLI. Each entry follows one engineering decision from the question we asked to the evidence we could actually verify.</p>

<p lang="ko">에이전트와 함께 Azure 현금흐름 대출 데모를 만들며 남긴 개발 일지입니다. 무엇을 바꿨는지보다 왜 바꿨고 어디까지 확인했는지를 기록합니다.</p>

{%- assign first_en = nil -%}
{%- assign last_en = nil -%}
{%- assign first_ko = nil -%}
{%- assign last_ko = nil -%}
{%- for ep in site.data.episodes -%}
  {%- for p in site.posts -%}
    {%- if p.ref == ep.ref and p.lang == "en" -%}
      {%- unless first_en -%}{%- assign first_en = p -%}{%- endunless -%}
      {%- assign last_en = p -%}
    {%- elsif p.ref == ep.ref and p.lang == "ko" -%}
      {%- unless first_ko -%}{%- assign first_ko = p -%}{%- endunless -%}
      {%- assign last_ko = p -%}
    {%- endif -%}
  {%- endfor -%}
{%- endfor -%}
{%- if first_en %}
<p><a href="{{ first_en.url | relative_url }}">Start from episode 1</a> · <a href="{{ last_en.url | relative_url }}">Latest episode</a></p>
{%- endif -%}
{%- if first_ko %}
<p lang="ko"><a href="{{ first_ko.url | relative_url }}">1편부터 읽기</a> · <a href="{{ last_ko.url | relative_url }}">최신 편</a></p>
{%- endif %}

<ul>
  <li><a href="{{ "/en/" | relative_url }}">Read in English</a></li>
  <li><a href="{{ "/ko/" | relative_url }}" lang="ko">한국어로 읽기</a></li>
</ul>

<h2>White paper / 백서</h2>
<ul>
  <li><a href="{{ "/en/white-paper/" | relative_url }}">Putting Agents on the Lending Decision Path</a> — seven design principles from building a cash-flow lending agent on Azure</li>
  <li><a href="{{ "/ko/white-paper/" | relative_url }}" lang="ko">에이전트를 대출 결정 경로에 넣을 때</a> — Azure에서 현금흐름 대출 에이전트를 구축하며 얻은 7가지 설계 원칙</li>
</ul>

<h2>Field notes / 개발 기록</h2>
{%- assign shown = 0 -%}
{%- assign cur_part = 0 -%}
{%- for ep in site.data.episodes -%}
  {%- assign en = nil -%}
  {%- assign ko = nil -%}
  {%- for p in site.posts -%}
    {%- if p.ref == ep.ref and p.lang == "en" -%}{%- assign en = p -%}{%- endif -%}
    {%- if p.ref == ep.ref and p.lang == "ko" -%}{%- assign ko = p -%}{%- endif -%}
  {%- endfor -%}
  {%- if en or ko -%}
    {%- if ep.part != cur_part -%}
      {%- if shown > 0 %}
</ol>
      {%- endif -%}
      {%- for pt in site.data.parts -%}
        {%- if pt.id == ep.part %}
<h3>Part {{ pt.id }} · {{ pt.title_en | escape }}<br><span lang="ko">제{{ pt.id }}부 · {{ pt.title_ko | escape }}</span></h3>
          {%- break -%}
        {%- endif -%}
      {%- endfor %}
<ol class="timeline">
      {%- assign cur_part = ep.part -%}
    {%- endif -%}
    {%- assign shown = shown | plus: 1 %}
<li><span class="stamp">{{ ep.days | escape }}</span><div>{% if en %}<a href="{{ en.url | relative_url }}">{{ en.title | escape }}</a>{% endif %}{% if ko %}<br><a lang="ko" href="{{ ko.url | relative_url }}">{{ ko.title | escape }}</a>{% endif %}</div></li>
  {%- endif -%}
{%- endfor %}
{%- if shown > 0 %}
</ol>
{%- endif %}
