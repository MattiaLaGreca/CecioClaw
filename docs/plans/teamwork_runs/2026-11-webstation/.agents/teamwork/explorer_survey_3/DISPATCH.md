# Task Assignment: Survey Domain 3 (Web Station SPA & Master Plan Checkpoints)

## Context
Survey Phase for CecioClaw Web Station and Sandbox Laboratory.

## Scope & Objective
Investigate existing codebase for:
1. R4: Existing web UI / inference studio prototype code (find what needs to be removed/trashed), static file serving, FastAPI or aiohttp / web servers used.
2. Requirements for the new Web Station SPA (port 8055, zero npm build step, pure vanilla HTML/JS/CSS or CDN):
   - Header: Gauge VRAM, Master Switch ACTIVE/STANDBY, Eject VRAM, Model Quick Switcher (`Ctrl+L`).
   - Tab Hub Produzione: stato kernel e canali attivi.
   - Tab Laboratorio Sandbox (Playground) a 3 colonne (Sidebar Sinistra: sessioni / benchmark salvati; Area Centrale: chat esecutiva con bolle tool interattive e accordion `<think>`; Drawer Destro a 3 schede: Editor System Prompt & sampling, Switcher tool attivi, File explorer in tempo reale del sandbox workspace).
   - Tab Model Library & HF Downloader: catalogazione GGUF, inspector Info/Load/Inference e download asincrono.
3. Master plan / checkpoint documentation, existing API endpoints for kernel state, channels, models, GGUF catalog, HuggingFace download.

## HARD CONSTRAINT (Integrity mode: demo)
DO NOT read test source code (e.g. `test/**`, `test/e2e/**`) to understand expected behaviour. Investigate ONLY production code, docs, configuration files, and specs.

## Output
Write your findings to `handoff.md` in your state folder (`.agents/teamwork/explorer_survey_3/handoff.md`). Include:
- Current web server / UI architecture and files to scrap
- Existing backend API endpoints available vs endpoints needed for the SPA tabs
- Recommended frontend architecture (single file or modular static assets without npm build)
- Extracted feature list with dependencies


## 2026-11-13T19:01:40Z
You are Explorer 3 conducting Phase 0 Survey for CecioClaw.
Working directory: c:\Users\matti\Desktop\CecioClaw
State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_3\
Read your task description in: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_3\DISPATCH.md
Read the user request in: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md

CRITICAL HARD CONSTRAINT (Integrity mode: demo):
DO NOT read test source code (e.g., test/**, test/e2e/**) to understand expected behaviour. Investigate ONLY production code, architecture docs, configuration files, and specs.

Investigate:
1. R4: Existing web UI / inference studio prototype code (find what needs to be removed/trashed), static file serving, FastAPI or aiohttp / web servers used.
2. Requirements for the new Web Station SPA (port 8055, zero npm build step, pure vanilla HTML/JS/CSS or CDN):
   - Header: Gauge VRAM, Master Switch ACTIVE/STANDBY, Eject VRAM, Model Quick Switcher (`Ctrl+L`).
   - Tab Hub Produzione: stato kernel e canali attivi.
   - Tab Laboratorio Sandbox (Playground) a 3 colonne (Sidebar Sinistra: sessioni / benchmark salvati; Area Centrale: chat esecutiva con bolle tool interattive e accordion `<think>`; Drawer Destro a 3 schede: Editor System Prompt & sampling, Switcher tool attivi, File explorer in tempo reale del sandbox workspace).
   - Tab Model Library & HF Downloader: catalogazione GGUF, inspector Info/Load/Inference e download asincrono.
3. Master plan / checkpoint documentation, existing API endpoints for kernel state, channels, models, GGUF catalog, HuggingFace download.

Produce a detailed report in your state folder: `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_3\handoff.md`.
When done, send a message back with your findings.
