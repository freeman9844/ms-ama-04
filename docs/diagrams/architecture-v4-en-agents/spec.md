# Detailed drawing spec — AMALend as-built architecture, AGENT EMPHASIS (one slide, three vertical tiers)

- Author: MainAgent code (not a model). Sources: live resource list (rg-amalend), docs/architecture.md, docs/agents.md, infra/resources.bicep.
- Diagram type: single-region detailed view · State: deployed (as-built, live demo) · Scope: Korea Central only, rg-amalend.
- PURPOSE: the 10 AI agents are the hero of this slide. The Foundry agent area is the largest and most colorful region; everything else is compact supporting infrastructure.
- Fixed counts: 37 objects (including 10 agent cards) · 25 connections. Do not add, remove or duplicate anything outside these lists.
- Forbidden: Virtual WAN, Azure Firewall, VPN Gateway, ExpressRoute, AKS, SQL Database, Event Hub, Databricks, other regions. No AS-IS/TO-BE labels, no file paths, no ellipses.
- ALL text in the image must be in ENGLISH. No Korean characters.

## 1. Objects (fixed)
- **EXT-USER** | "Users — Loan Officers · Sellers · Operators" | zone Z2 | Browser · operator public IP only / /apply intake · officer console · borrower simulator
- **EXT-INET** | "Internet / Public DNS" | zone Z2 | amalend-*.koreacentral.cloudapp.azure.com / HTTPS 443 · single public entry
- **EXT-ENTRA** | "Microsoft Entra ID" | zone Z2 | Managed identity tokens · RBAC (keyless)
- **EXT-OPS** | "Operator Deploy Window" | zone Z2 | azd · ops deploy / smoke / eval / Operator IP allowed only during the window
- **EXT-PROV** | "External Data Providers (production target)" | zone Z2 | Bank data · tax filings · PG · marketplaces / Mock API stands in for the demo
- **ING-PIP** | "Public IP ×1" | zone T1 | pip-agw-amalend
- **ING-APPGW** | "Application Gateway WAF v2 ×1" | zone T1 | agw-amalend · snet-appgw 192.168.7.0/24 / WAF Prevention · OWASP DRS 2.1 · operator IP only
- **M-DNS** | "Private DNS Zones ×14" | zone T1 | privatelink.* for every PaaS + APIM · ACA
- **M-MI** | "Managed Identities ×8" | zone T1 | id-orch · id-console · id-apps · id-appgw / id-mockapi · id-smoke · id-eval · id-ops
- **M-NSG** | "NSGs ×6" | zone T1 | one per subnet
- **OPS-ACR** | "Container Registry ×1" | zone T1 | acrgaz7yh2zic7zc · app and job images
- **OPS-OBS** | "Log Analytics + App Insights ×1" | zone T1 | log-amalend · appi-amalend / agent step traces · 4 alert rules + smart detection
- **ACA-ENV** | "Container Apps Environment (internal) ×1" | zone T2 | cae-int-amalend · snet-apps-int 192.168.4.0/24
- **ACA-CONSOLE** | "Officer Console ×1" | zone T2 | ca-console · FastAPI + HTMX · English UI + Korean catalog / Review · approve/decline (HITL) · officer chat
- **ACA-POLICY** | "Policy Engine ×1" | zone T2 | ca-policy · deterministic YAML ruleset usd-v2 / Credit rules outside the LLM · fail-closed
- **ACA-MOCK** | "Mock API ×1" | zone T2 | ca-mockapi · consent tokens · /mydata /tax /pg /marketplace
- **ACA-JOBS** | "Container Apps Jobs ×3" | zone T2 | job-smoke · job-eval · job-ops
- **FN-ORCH** | "Journey Orchestrator — Functions Flex ×1" | zone T2 | func-gaz7yh2zic7zc · FC1 · snet-functions 192.168.2.0/26 / Durable Functions state graph · calls every agent / Executes agent tool calls inside the VNet / Change-feed pretranslate triggers ×4
- **AI-APIM** | "API Management — AI Gateway ×1" | zone T2 | apim-gaz7yh2zic7zc · internal VNet mode · snet-apim 192.168.6.0/27 / Prompt Shields → per-agent TPM → MI auth → token metrics / 11 Foundry BYOM connections gw-* · Decision-1.1 API
- **AI-FOUNDRY** | "Microsoft Foundry Agent Service ×1" | zone T2 | ais-gaz7yh2zic7zc / project proj-lending · Standard setup · snet-agents 192.168.0.0/24 / 10 prompt agents · Responses API · conversations · output schema validation
- **AG-DATA** | "data-assembly" | zone AG1 | L3 · gpt-5.6-luna · gw 40K TPM / Collect consented sources · tool fetch_source
- **AG-TXN** | "txn-classifier" | zone AG1 | L2 · rules → decision-1-1 → gpt-5.6-luna fallback · gw 20K / Only rule-unclassified memos, pseudonymized
- **AG-ANALYST** | "underwriting-analyst" | zone AG1 | L2 · gpt-5.6-sol · gw 250K TPM / Credit memo · metrics, series, ledger tools / + Code Interpreter · grounding check
- **AG-REVIEWER** | "underwriting-reviewer" | zone AG1 | L2 · gpt-5.6-luna · gw 50K TPM / Critiques the memo · up to 3 rounds
- **AG-EW** | "early-warning-investigator" | zone AG2 | L4 · gpt-5.6-luna · gw 150K TPM / Weekly signals · baseline · peer cohort / Tool raise_alert (only write)
- **AG-COLL** | "collections-agent" | zone AG2 | L3 · gpt-5.6-luna · gw 10K TPM / Proposes message · sent only after officer approval
- **AG-CONSENT** | "consent-notice-agent" | zone AG2 | L4 · gpt-5.6-luna · gw 5K / Consent expiry and renewal notices
- **AG-GRIEV** | "grievance-reply-agent" | zone AG2 | L3 · gpt-5.6-luna · gw 5K / Drafts borrower grievance replies
- **AG-CHAT** | "officer-assistant" | zone AG3 | L1 · gpt-6-luna · gw 200K TPM / Answers officer questions on a pseudonymized snapshot
- **AG-TRANS** | "console-translator" | zone AG3 | L1 · gpt-6-luna · gw 50K TPM / English view: on-demand + pre-translation
- **AI-MODELS** | "Model Deployments (Global Standard) ×8" | zone T2 | gpt-5.6-sol · gpt-5.6-luna · gpt-6-luna · decision-1-1 / gpt-5.4 · gpt-5.4-mini · gpt-6.1-sol · decision-1 (rollback)
- **AI-SEARCH** | "Azure AI Search ×1" | zone T2 | srch-gaz7yh2zic7zc · agent vector store
- **PE-ALL** | "Private Endpoints ×11" | zone PE | snet-pe 192.168.1.0/24 · Cosmos · Blob ×3 · Queue · Table · Key Vault · AI Search · Foundry · ACR · Functions
- **D-COSMOS** | "Azure Cosmos DB for NoSQL ×1" | zone T3 | cosmos-gaz7yh2zic7zc · lending · 9 containers / applications · consents · classifications · loans · alerts / deletion_proofs · grievances · translations · leases
- **D-ST** | "Storage Accounts ×3" | zone T3 | stdat source data · stfn 8 queues + Durable state / stagt Foundry agent files
- **D-SB** | "Service Bus Premium ×1 (paused by default)" | zone T3 | 5 topics · queue fallback when deleted
- **D-KV** | "Key Vault ×1" | zone KV | kvgaz7yh2zic7zc · TLS certificate · consent signing secret

## 2. Connections (fixed, each drawn once, orthogonal lines, exactly one numbered badge per line = connection number)
- #1 | EXT-USER (Users — Loan Officers · Sellers · Operators) → EXT-INET (Internet / Public DNS) | teal blue #0070C0 solid · one-way | capsule "HTTPS"
- #2 | EXT-INET (Internet / Public DNS) → ING-APPGW (Application Gateway WAF v2 ×1) | teal blue #0070C0 solid · one-way | capsule "HTTPS 443 · WAF"
- #3 | ING-APPGW (Application Gateway WAF v2 ×1) → ACA-CONSOLE (Officer Console ×1) | teal blue #0070C0 solid · one-way | capsule "Backend HTTPS"
- #4 | ACA-CONSOLE (Officer Console ×1) → D-ST (Storage Accounts ×3) | teal blue #0070C0 solid · one-way | capsule "Command queues · PE"
- #5 | D-ST (Storage Accounts ×3) → FN-ORCH (Journey Orchestrator — Functions Flex ×1) | purple #7030A0 solid (double arrowheads) · two-way | capsule "Queue triggers · Durable state"
- #6 | ACA-CONSOLE (Officer Console ×1) → D-COSMOS (Azure Cosmos DB for NoSQL ×1) | teal blue #0070C0 solid · one-way | capsule "Read case · translations"
- #7 | FN-ORCH (Journey Orchestrator — Functions Flex ×1) → D-COSMOS (Azure Cosmos DB for NoSQL ×1) | purple #7030A0 solid (double arrowheads) · two-way | capsule "Step snapshots · change feed"
- #8 | FN-ORCH (Journey Orchestrator — Functions Flex ×1) → AI-FOUNDRY (Microsoft Foundry Agent Service ×1) | thick gold #E8A100 solid (agent invocation) · two-way | capsule "Run agents · function_call loop (tools run in VNet)"
- #9 | AI-FOUNDRY (Microsoft Foundry Agent Service ×1) → AI-APIM (API Management — AI Gateway ×1) | teal blue #0070C0 solid · one-way | capsule "Agent model calls via gw-<agent>"
- #10 | AI-APIM (API Management — AI Gateway ×1) → AI-MODELS (Model Deployments (Global Standard) ×8) | teal blue #0070C0 solid · one-way | capsule "MI auth · token limits"
- #11 | FN-ORCH (Journey Orchestrator — Functions Flex ×1) → AI-APIM (API Management — AI Gateway ×1) | teal blue #0070C0 solid · one-way | capsule "Decision-1.1 classification (decision API)"
- #12 | FN-ORCH (Journey Orchestrator — Functions Flex ×1) → ACA-POLICY (Policy Engine ×1) | teal blue #0070C0 solid · one-way | capsule "Policy decision (fail-closed)"
- #13 | FN-ORCH (Journey Orchestrator — Functions Flex ×1) → ACA-MOCK (Mock API ×1) | teal blue #0070C0 solid · one-way | capsule "Consent · data fetch"
- #14 | ACA-CONSOLE (Officer Console ×1) → AI-FOUNDRY (Microsoft Foundry Agent Service ×1) | thick gold #E8A100 solid (agent invocation) · one-way | capsule "Officer chat · translation (pseudonymized)"
- #15 | FN-ORCH (Journey Orchestrator — Functions Flex ×1) → D-ST (Storage Accounts ×3) | teal blue #0070C0 solid · one-way | capsule "Source data Blob"
- #16 | FN-ORCH (Journey Orchestrator — Functions Flex ×1) → D-SB (Service Bus Premium ×1 (paused by default)) | orange-red #D9534F dashed · two-way | capsule "Post-loan events (when active)"
- #17 | FN-ORCH (Journey Orchestrator — Functions Flex ×1) → D-KV (Key Vault ×1) | purple #7030A0 solid (double arrowheads) · two-way | capsule "Secret lookup · PE"
- #18 | AI-FOUNDRY (Microsoft Foundry Agent Service ×1) → AI-SEARCH (Azure AI Search ×1) | orange-red #D9534F dashed · one-way | capsule "Vector store"
- #19 | OPS-ACR (Container Registry ×1) → ACA-ENV (Container Apps Environment (internal) ×1) | purple #7030A0 solid (double arrowheads) · one-way | capsule "Image pull (AcrPull)"
- #20 | ACA-ENV (Container Apps Environment (internal) ×1) → OPS-OBS (Log Analytics + App Insights ×1) | orange-red #D9534F dashed · one-way | capsule "Diagnostics · OpenTelemetry"
- #21 | ING-APPGW (Application Gateway WAF v2 ×1) → D-KV (Key Vault ×1) | orange-red #D9534F dashed · one-way | capsule "TLS certificate"
- #22 | EXT-OPS (Operator Deploy Window) → FN-ORCH (Journey Orchestrator — Functions Flex ×1) | orange-red #D9534F dashed · one-way | capsule "Deploy window (temporary)"
- #23 | M-MI (Managed Identities ×8) → EXT-ENTRA (Microsoft Entra ID) | purple #7030A0 solid (double arrowheads) · two-way | capsule "Managed identity tokens"
- #24 | AI-FOUNDRY (Microsoft Foundry Agent Service ×1) → D-ST (Storage Accounts ×3) | orange-red #D9534F dashed · one-way | capsule "Agent files (stagt)"
- #25 | AG-ANALYST (underwriting-analyst) → AG-REVIEWER (underwriting-reviewer) | thick gold #E8A100 solid (agent invocation) · two-way | capsule "Critique loop ≤3 rounds"

## 3. Layout (vertical flow, top → bottom)
16:9 white background. Supporting cards are small and horizontal (official Azure icon at left, bold title, 1–3 lines of small chip text). Top to bottom: external contact & network management → app & AGENT processing → data. The receiver of external traffic sits directly below the entry card on the same x. Lines flow downward and never run across card bodies.

**Z1 header**: title "AMALend — Agentic Cash-Flow Lending on Azure: 10 AI Agents", subtitle "Korea Central · rg-amalend · USD underwriting · Foundry Agent Service behind an APIM AI gateway · VNet + Private Endpoints · keyless auth · 37 objects / 25 connections". Right side: badge [LIVE DEMO] + capsule "Azure Master Architect Capstone · Case 18".

**Z2 external bar (one thin row under the header, outside the region frame)**: EXT-USER, EXT-INET, EXT-ENTRA, EXT-OPS (orange dashed border), EXT-PROV at the far right (grey dashed, tag [OUT OF SCOPE · Mock API in demo], no lines).

**Z3 region frame**: orange dashed "Azure Region — Korea Central · Subscription ME-MngEnvMCAP974883" with a dark-blue VNet frame "vnet-amalend · 192.168.0.0/16 · 6 subnets". Tier labels at the far left: ① Entry & management, ② Apps & AI agents, ③ Data.

**ONE VERTICAL ENTRY AXIS**: EXT-INET, ING-APPGW and ACA-CONSOLE stacked in ONE column at the SAME x near the left edge. #2 and #3 are straight vertical lines.

**Tier 1 (thin, about 12% of height)**: left: subnet box "snet-appgw" with ING-PIP + ING-APPGW (below EXT-INET). Right: grey panel "Management · Operations" with five small cards in one row: M-DNS, M-MI, M-NSG, OPS-ACR, OPS-OBS.

**Tier 2 (about 55% of height) — three columns:**
- Left column (about 22% width): subnet "snet-apps-int" with green dotted group ACA-ENV, 2×2 grid: ACA-CONSOLE (directly below ING-APPGW) · ACA-POLICY / ACA-MOCK · ACA-JOBS.
- Middle column (about 18% width): subnet "snet-functions" with FN-ORCH (tall card). Below it subnet "snet-apim" with AI-APIM.
- Right area (about 60% width) = THE HERO: subnet "snet-agents 192.168.0.0/24" containing a thick blue-violet gradient frame "Microsoft Foundry · AI Agents". At its top a full-width header card AI-FOUNDRY. Under it THREE LANES side by side, each a light-tinted rounded frame with a lane title:
  - Lane A "Origination — before the loan" (light blue tint): 2×2 grid AG-DATA · AG-TXN / AG-ANALYST · AG-REVIEWER. Connection #25 is a short gold double-headed line between AG-ANALYST and AG-REVIEWER.
  - Lane B "Post-loan monitoring" (light amber tint): 2×2 grid AG-EW · AG-COLL / AG-CONSENT · AG-GRIEV.
  - Lane C "Officer console" (light green tint): AG-CHAT above AG-TRANS.
  - Below the lanes, a bottom strip inside the frame: AI-MODELS (wide) and AI-SEARCH at its right.
- AGENT CARD STYLE (all 10 identical style, visibly different from infrastructure cards): white card, thick violet left accent bar, a small robot/agent glyph next to the Foundry icon, agent name in bold monospace, a colored autonomy pill at top-right (L1 grey, L2 blue, L3 amber, L4 red), and the chip lines underneath. The first chip line starts with the autonomy level, then the model, then the gateway TPM.
- #8 is a thick gold line from FN-ORCH into the left edge of the AI-FOUNDRY header card. #14 is a thick gold line from ACA-CONSOLE running above FN-ORCH (not through it) to the AI-FOUNDRY header card. #9 goes from the bottom of the Foundry frame down-left to AI-APIM, #10 from AI-APIM right to AI-MODELS.

**PE band (between tier 2 and tier 3, thin)**: subnet "snet-pe" with PE-ALL and small text "All PaaS public access disabled". Lines #4, #6, #7, #15, #17, #24 pass through it.

**Tier 3 (data, thin, about 12% of height)**: purple dashed frame "Data · Messaging (Private Endpoint only)" with D-COSMOS, D-ST, D-SB (dashed, tag 'paused by default'); separate frame "Secrets" with D-KV at the right. No lines between data cards. #24 is an orange-red dashed line from the Foundry frame down to D-ST.

**Z6 footer (three cells)**: ① Legend: thick gold = agent invocation, teal solid = request (one-way), purple double-headed = two-way integration, orange-red dashed = auxiliary/conditional, autonomy pills L1 assist · L2 recommend · L3 act with approval · L4 autonomous with fail-safe. ② "Agent guardrails": pseudonymized inputs only · tools executed by the orchestrator inside the VNet · only raise_alert and propose can write · schema-validated output + grounding check · Prompt Shields and per-agent TPM at APIM · Decision-1.1 via the APIM decision API (managed identity, call-rate limit). ③ "Humans stay in control": credit decision by the officer (HITL) · collections messages sent only after approval · credit rules live in the Policy Engine, not in the LLM · agent failure → template or rules fallback.

## 4. Drawing rules
- Each line touches exactly its two specified cards' borders, with one numbered circle badge and one capsule label.
- Card titles and chip text exactly as listed (agent names in lowercase with hyphens, numbers, ×N quantities). Never repeat a card.
- Official Azure architecture icon style for infrastructure (Application Gateway, Container Apps, Function App, API Management, Foundry, AI Search, Container Registry, Log Analytics, Cosmos DB, Storage, Service Bus, Key Vault, Private Endpoint, DNS, Managed Identity, NSG, Entra ID, Public IP).
