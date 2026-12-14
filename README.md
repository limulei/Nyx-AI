# Nyx

**English** | [繁體中文](README.zh-TW.md)

[![CI](https://github.com/limulei/Nyx-AI/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.13+](https://img.shields.io/badge/Python-3.13%2B-3776AB.svg)](https://www.python.org/)

**Nyx** is a lightweight, self-hosted, multi-character, multimodal personal AI companion and local coding-agent hub engineered for low-power hardware (such as an Intel i3-8100 NAS, Raspberry Pi, or mini PC).

Built strictly on **Python 3.13 + FastAPI + SQLite (WAL + FTS5)** with **zero vector databases, zero Redis/Celery, and zero heavy background daemons**, Nyx runs 24/7 within a tiny footprint (~512 MB–2 GB for core Docker runtime, under 6 GB total staggered budget including optional TTS and collectors).

> [!CAUTION]
> **Security Notice — Private Network Only**
> - Nyx has **no built-in user authentication** and includes an optional **AgentHost / Host Ops Bridge** capable of controlling host containers and local coding agents.
> - **NEVER expose Nyx directly to the public internet.** Bind strictly to `127.0.0.1` or access exclusively over a private VPN (such as Tailscale or WireGuard).
> - **Dual-file secret isolation**: non-secret configuration lives in `.env`, while all API keys and `OPS_BRIDGE_TOKEN` must live **only** in `.env.secrets` (excluded from Git via `.gitignore`).

---

## Key Highlights

- **Ultra-Lightweight Core**: Pure Python 3.13, FastAPI, and SQLite (`WAL` + `FTS5 trigram` + 2-char CJK dual-track retrieval). Zero embeddings, zero vector stores, zero frontend build step.
- **Anti-OOC Dual-Brain & Three-Layer Isolation**:
  - **Character Companion Memory (`data/nyx.db`)**: Strictly isolated per `character_id`. Features 60-minute session auto-splitting, 8-turn sliding window, 16-turn background rolling summaries, Post-Turn `core_memory` lifecycle (`Supersede` evolution chain, `Retire` soft-delete, zero-cost SQL weight decay & FTS5 recall revival), plus `DreamCycle` daily diaries and L4 `self_notes`.
  - **In-Memory Incognito Window (`IncognitoSessionStore`)**: 30-minute TTL pure-RAM scratchpad; accidental system/NAS queries during normal chat automatically route to incognito without polluting character memory.
  - **Isolated External Dictionary (`TrendRadar` & `knowledge_notes`)**: Stores trending memes and summarized notes in separate tables—never injected into the top system prompt prefix (preserving Prompt Caching).
- **Independent AgentHost Dual-Engine Orchestrator & Slim Skill Factory (`data/agent.db`)**:
  - Completely persona-free technical coordinator integrating **Host Ops Bridge** (`deploy/nas/ops_bridge.py`, pure stdlib) with **dual engines (`ops-pi` for system/Docker ops fallback + `AGY CLI` for heavy dev & skill authoring)**, three-tier routing (`routing_policy.yaml`), and full project lifecycle management (create, archive/reopen, and permanent delete with cascade cleanup).
  - **Plan C Slim Skill Factory**: host `AGY CLI` writes strictly into `staging/` via `--add-dir` -> AST static security scan + human approval promotes to `published/` -> single read-only FastMCP container (`nyx-skill-mcp-runner`) executes published tools with zero `sandbox_llm_proxy` or dev-sandbox overhead.
  - Read-only Docker container listing (`GET /v1/docker/containers`, never exposing `Config.Env`), DIUN L2 update review, pure control-plane LAN WOL wake-up, and cached host health (`GET /v1/host/health` for ZFS/Sanoid/`smartd` logs, never calling `smartctl`) are consolidated inside `nyx-ops-bridge.service`—eliminating `nyx-docker-proxy` and `nyx-host-health.timer`.
- **Full-Site Token Telemetry, Exa Search & Atomic LLM Hot-Switching (`data/llm_ops.db`)**:
  - Tracks 4 token categories (`prompt`, `cached`, `completion`, `thinking`), estimated costs, and Exa UTC monthly search budgets across 5 functional slots (`main_chat`, `background`, `web_search`, `agent`, `translation`), with automatic Gemini Grounding fallback when Exa results are sparse or over budget.
  - Hot-swap models, `thinking_level`, `service_tier` (`standard` / `flex`), AGY CLI `--model` / `--effort`, `.env.secrets` key references, and 404/429 fallback profiles directly from the Web UI without restarting.
- **Long-Term Standby Mode (Anti-Idle Burn)**:
  - One-click freeze via `runtime_settings` pauses `DreamCycle` diaries and `core_memory` time decay (0 background LLM calls). Resuming automatically shifts `last_mentioned_at` forward so memories are never falsely forgotten.
- **Zero-Build Glassmorphism Dual-Theme UI & Persistent TTS Defaults**:
  - Single-file `static/index.html` with Pure Black (OLED) & Warm Ivory themes, muted low-saturation accents, structured 4-group / 10-section settings navigation, multimodal image upload with client-side compression, universal Live2D Cubism 3/4 hot-switching stage, and Web Audio gapless playback with Barge-in interruption.
  - Defaults to `genie` primary TTS + `bibibobo` zero-dependency low-overhead fallback, persisting runtime provider switches in `runtime_settings` across container restarts.

---

## Architecture Overview (Converged Slim Stack)

```mermaid
flowchart LR
  User["Web UI / Private LAN or Tailscale"] --> Nyx["nyx Container (FastAPI + SQLite WAL/FTS5, <=2GB)"]
  subgraph Docker["Docker Containers"]
    Nyx -->|"sandbox_internal (Streamable HTTP MCP)"| MCP["nyx-skill-mcp-runner (published:ro, <=256MB)"]
    MCP -->|"mcp_egress (public egress)"| Web["Public Websites / APIs"]
  end
  subgraph Host["Debian Host Control Plane"]
    Nyx -->|"Bearer Token (172.17.0.1:18766)"| Ops["nyx-ops-bridge.service (Python stdlib)"]
    Ops -->|"GET /v1/docker/containers & lifecycle/L2 update"| DockerCLI["Docker CLI / Compose"]
    Ops -->|"GET /v1/host/health (10m cache, no smartctl)"| HostHealth["ZFS / Sanoid / systemd / smartd journal"]
    Ops -->|"POST /v1/agent/exec (read-only extension)"| OpsPi["ops-pi (System/Docker Ops Fallback)"]
    Ops -->|"POST /v1/agent/exec (--add-dir staging/)"| Agy["AGY CLI (Heavy Dev & Skill Factory)"]
    Agy -->|"write staging/ only"| Staging["sandbox_skills/staging/"]
    Staging -->|"AST Scan + Human Approval"| Published["sandbox_skills/published/ (:ro)"]
    Published -.-> MCP
  end
```

---

## UI Previews

| Dual-Theme Chat & Live2D Stage | AgentHost Project Room & Workflow | Token Monitor & LLM Hot-Switch Panel |
| :---: | :---: | :---: |
| ![Chat & Live2D Stage](docs/screenshots/chat-live2d.png) | ![AgentHost Project Room](docs/screenshots/agent-host.png) | ![Token Monitor & LLM Hot-Switch](docs/screenshots/llm-ops.png) |

---

## Module Matrix (Out-of-the-Box vs. Optional Graceful Degradation)

| Module | Tier | Requirements | Fallback Behavior When Unconfigured |
| :--- | :--- | :--- | :--- |
| Multi-character Chat & Image Vision | **Out-of-the-Box** | Any Gemini or OpenAI-compatible API key | Required for chat generation |
| TOML Character Cards & Multi-Layer SQLite Memory | **Out-of-the-Box** | Built-in (`SQLite WAL + FTS5`) | Ready immediately |
| Incognito Window & Standby Mode | **Out-of-the-Box** | Built-in | Ready immediately |
| Token Telemetry & Atomic LLM Hot-Switch | **Out-of-the-Box** | Built-in (`data/llm_ops.db`) | Ready immediately |
| **AgentHost + Host Ops Bridge (Dual-Engine, WOL, DIUN & Slim Skill Factory)** | Optional | `OPS_BRIDGE_URL`, `OPS_BRIDGE_TOKEN`, `nyx-ops-bridge.service`, optional `nyx-skill-mcp-runner` | Degrades cleanly without affecting companion chat |
| **Live2D Interactive Stage** | Optional | Cubism 3/4 model in `static/live2d/models/<id>/` + `live2dcubismcore.min.js` | Silent silhouette fallback or stage toggle off |
| **TTS Voice Synthesis** | Optional | Default `genie` + `bibibobo` fallback (also supports `gpt_sovits` official `api_v2.py` & `openai_compat`, persisted via UI) | Automatic fallback to built-in `bibibobo` or text-only mode |
| **YouTube Zero-Transcode DL & AI Subtitles** | Optional | `yt-dlp`, `ffmpeg`, `GROQ_API_KEY` | Automatically marked disabled in `/api/capabilities` |
| **NAS Read-Only Monitor & TrendRadar** | Optional | `nyx-ops-bridge.service` (`/v1/docker/containers` + `/v1/host/health`, never wakes sleeping disks) | Read-only degrade; TrendRadar toggleable at runtime |

---

## Quick Start

### 1. Install Dependencies

```bash
# Requires Python >= 3.13 and uv (https://docs.astral.sh/uv/)
uv sync
```

### 2. Configure Dual Environment Files

```bash
cp .env.example .env
cp .env.secrets.example .env.secrets
chmod 600 .env.secrets
```

Add at least one LLM key (`GEMINI_API_KEY` or `OPENAI_API_KEY`) to `.env.secrets`.

### 3. Run Locally or via Docker Compose

```bash
# Local development (bind localhost only)
uv run uvicorn nyx.web.app:app --host 127.0.0.1 --port 8000

# Or Docker Compose
docker compose up -d --build
```

Verify offline tests:

```bash
uv run pytest -v
```

---

## Deploy with AI Agent (One-Click Prompt)

Copy and paste the following prompt to your local coding agent (Claude Code, Codex, Cursor, Antigravity, etc.) inside the cloned repository:

```text
Please help me deploy and verify the Nyx project in this workspace by following these steps strictly:

1. Environment Check:
   - Check the OS, Docker / Docker Compose, Python (>= 3.13), `uv`, and optional binaries (`yt-dlp`, `ffmpeg`).
   - Report what is available and what is missing.

2. Dual-File Secret Setup (Strict Security):
   - Copy `.env.example` to `.env` and `.env.secrets.example` to `.env.secrets` if they do not exist.
   - Guide me to fill in at least one LLM API key (`GEMINI_API_KEY` or `OPENAI_API_KEY`) in `.env.secrets`.
   - NEVER write any API key or token into `.env`, NEVER print real secrets to logs/terminal, and NEVER commit `.env` or `.env.secrets`.

3. Optional Modules Interview (Ask me one by one before enabling):
   - AgentHost + Host Ops Bridge (`OPS_BRIDGE_URL`, `AGENT_ALLOWED_CWDS`, `OPS_BRIDGE_TOKEN`; refer to `deploy/nas/ops_bridge.config.example.json` and `docs/AGENT_HOST_SPEC.md`).
   - Live2D Stage (Cubism 3/4 model in `static/live2d/models/<model_id>/` and official `live2dcubismcore.min.js`; refer to `docs/LIVE2D_INTEGRATION.md`).
   - TTS Voice Synthesis (defaults to `TTS_PROVIDER=genie` + `TTS_FALLBACK_PROVIDER=bibibobo`; also supports `gpt_sovits` / `openai_compat`; refer to `docs/TTS_INTEGRATION.md`).
   - YouTube Zero-Transcode Download & AI Subtitle Translation (`GROQ_API_KEY` in `.env.secrets`).
   - Keep any declined module cleanly disabled with graceful degradation.

4. Verification & Launch:
   - Run `uv run pytest -v` and confirm all offline tests pass 100%.
   - Start Nyx via Docker Compose (`docker compose up -d --build`) or `uv run uvicorn nyx.web.app:app --host 127.0.0.1 --port 8000` (bind localhost or private VPN only—never public internet).
   - Call `GET http://127.0.0.1:8000/api/capabilities` and summarize the active/degraded status of every module.
```

---

## Documentation Index

- [API Reference](docs/API_REFERENCE.md) — Complete REST & WebSocket contracts and error envelopes
- [Live2D Integration Guide](docs/LIVE2D_INTEGRATION.md) — Cubism Core SDK setup, universal model hot-switching & motion mapping
- [TTS Integration Guide](docs/TTS_INTEGRATION.md) — Genie-TTS, built-in `bibibobo` fallback, official `RVC-Boss/GPT-SoVITS` (`api_v2.py`), and `openai_compat`
- [AgentHost Architecture Spec](docs/AGENT_HOST_SPEC.md) — Authority control plane, dual-engine routing (`ops-pi` + `AGY CLI`), approvals & Host Ops Bridge
- [LLM Ops & API Convergence Spec](docs/LLM_OPS_AND_API_CONVERGENCE_SPEC.md) — Token telemetry, atomic hot-switching & capability discovery
- [Unified Emotion API](docs/UNIFIED_EMOTION_API.md) — Dual-layer emotion SSOT & VAD transition rules

---

## Special Thanks

- **Architecture Inspiration**: [Code-Amadeus/Amadeus](https://github.com/Code-Amadeus/Amadeus)
- **Low-Overhead TTS Streaming Reference**: [High-Logic/Genie-TTS](https://github.com/High-Logic/Genie-TTS)
- **Zero-Dependency Fallback Voice Synthesis (`bibibobo`)**: [hakihakii/bibibobo](https://github.com/hakihakii/bibibobo) (MIT License)
- **Live2D Editing**: [getzipzi/zipzi-2d](https://github.com/getzipzi/zipzi-2d)

> This entire project was generated with **Gemini** — Hajimi (Gemini) is insanely awesome!

---

## License

Released under the [MIT License](LICENSE). The built-in `bibibobo` voice synthesis engine (`src/nyx/tts/bibibobo.py` and `static/kuro_voice_designer.html`) is adapted from [hakihakii/bibibobo](https://github.com/hakihakii/bibibobo) under the MIT License, with its copyright and permission notice preserved in the source files. Note that third-party Live2D Cubism SDK Core (`live2dcubismcore.min.js`) is not redistributed and remains subject to Live2D Inc.'s proprietary license.
