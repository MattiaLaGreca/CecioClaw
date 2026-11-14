# BRIEFING — 2026-11-13T19:08:45Z

## Mission
Survey Domain 3: Web Station SPA & Master Plan Checkpoints for CecioClaw.

## 🔒 My Identity
- Archetype: SPECIFICATION MINER
- Roles: Teamwork specialist, Specification Miner
- Working directory: c:\Users\matti\Desktop\CecioClaw
- State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_3\
- Original parent: fdeb2485-73e1-4e05-b7d0-9b7321465ca1
- Milestone: Phase 0 Survey - Domain 3 (COMPLETED)

## 🔒 Key Constraints
- Integrity mode: demo. DO NOT read test source code (e.g., test/**, test/e2e/**) to understand expected behaviour. Investigate ONLY production code, architecture docs, configuration files, and specs.
- Do NOT implement anything — read-only specification mining and architectural survey.
- Output report in state folder: `handoff.md`.

## Current Parent
- Conversation ID: fdeb2485-73e1-4e05-b7d0-9b7321465ca1
- Updated: 2026-11-13T19:08:45Z

## Task Summary
- **What to survey**:
  1. R4: Existing web UI / inference studio prototype code (identify files to scrap), static file serving, FastAPI or aiohttp / web servers used.
  2. Requirements for the new Web Station SPA (port 8055, zero npm build step, pure vanilla HTML/JS/CSS or CDN):
     - Header: Gauge VRAM, Master Switch ACTIVE/STANDBY, Eject VRAM, Model Quick Switcher (`Ctrl+L`).
     - Tab Hub Produzione: stato kernel e canali attivi.
     - Tab Laboratorio Sandbox (Playground) a 3 colonne (Sidebar Sinistra: sessioni / benchmark salvati; Area Centrale: chat esecutiva con bolle tool interattive e accordion `<think>`; Drawer Destro a 3 schede: Editor System Prompt & sampling, Switcher tool attivi, File explorer in tempo reale del sandbox workspace).
     - Tab Model Library & HF Downloader: catalogazione GGUF, inspector Info/Load/Inference e download asincrono.
  3. Master plan / checkpoint documentation, existing API endpoints for kernel state, channels, models, GGUF catalog, HuggingFace download.
- **Success criteria**: Comprehensive handoff.md mapping existing code vs new requirements, API gaps, file scrap candidates, and UI architecture.
- **Interface contracts**: Master plan docs, architecture docs, existing FastAPI endpoints.
- **Code layout**: Production code in workspace, docs in root or docs/, state in `.agents/teamwork/explorer_survey_3/`.

## Key Decisions Made
- Identified exact prototype code to scrap: `core/inference_monitor/static/index.html` (legacy 6 tabs), `core/inference_monitor/static/web/monitor_app.js` (legacy sniffer JS), and LM Studio log sniffer background loop in `app.py`.
- Identified assets to keep: `tokens.css`, `components.css`, `sprite.svg`, and local fonts.
- Designed complete layout for the 3 tabs and header components.
- Identified 5 missing/partial backend endpoints needed for the SPA sandbox and file explorer.

## Artifact Index
- `.agents/teamwork/explorer_survey_3/DISPATCH.md` — Dispatch prompt and scope
- `.agents/teamwork/explorer_survey_3/handoff.md` — Final Phase 0 Survey Report
- `.agents/teamwork/explorer_survey_3/progress.md` — Liveness and progress tracking
