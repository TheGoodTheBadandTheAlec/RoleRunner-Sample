# RoleRunner — Sample Repository

**Live product:** [rolerunner.online](https://rolerunner.online)  
**Desktop installer:** available from the site (Windows)

RoleRunner is a desktop app for **SEEK Quick Apply** in New Zealand and Australia. Users onboard with a resume, search SEEK, score fit, generate cover letters, answer employer questionnaires, and submit applications through their own logged-in Brave session.

The live app is the real demo. This repo is a **hand-picked slice** of the codebase — enough to show how it was built, without open-sourcing the parts that make it easy to clone.

---

## What it does (product)

- Guided onboarding → structured candidate profile + resume context
- Keyword-driven SEEK search across NZ/AU
- **Fit scoring** before spending credits on applications
- **Cover letter generation** grounded in the user’s resume (not generic templates)
- **Form answering** for variable employer questionnaires (dropdowns, radios, text)
- Local application history (fit scores, cover letters, answers, errors)
- Credit-based usage ($5 / 500 credits) with no API keys on the client

---

## Architecture (high level)

```
┌─────────────────────────────────────┐
│  Desktop app (Tauri + web UI)       │
│  Python sidecar — automation core   │
│  Playwright → user’s Brave browser  │
└──────────────┬──────────────────────┘
               │ HTTPS + licence key
               ▼
┌─────────────────────────────────────┐
│  API proxy (FastAPI on Hetzner)    │
│  Licence / credits / rate limits    │
│  LLM routing + quality harness      │
└──────────────┬──────────────────────┘
               │
               ▼
         DeepSeek API (keys server-side only)

Static marketing site: Cloudflare Pages (rolerunner.online)
```

**Design choices:**

| Decision | Rationale |
|----------|-----------|
| API keys only on server | Users never handle DeepSeek credentials |
| Credit reserve + refund | Bill only for successful LLM work |
| Cheap classifier + expensive generator | Flash routes “profile fact” vs “needs reasoning” before Pro calls |
| Browser automation, not scraping alone | Applications run through real SEEK login + Quick Apply UI |
| SQLite on VPS | Simple ledger for licences/credits at MVP scale |
| Tauri + Python sidecar | Native installer without rewriting automation in Rust |

---

## Tech stack

| Layer | Technologies |
|-------|----------------|
| Automation | Python, Playwright, Chrome DevTools Protocol (Brave) |
| Desktop | Tauri 2, HTML/CSS/JS shell, PyInstaller sidecar |
| Backend | Python, FastAPI, SQLite |
| LLM | DeepSeek V4 (Flash for classify/fit/forms, Pro for cover letters) |
| Hosting | Hetzner VPS, Caddy, Cloudflare Pages |
| Payments | Credit packs (USDC / licence keys); details in private deployment |

---

## What’s in this sample

Each file is intentional. Together they cover desktop integration, client AI/product logic, browser launch, server billing, and server security.

### Desktop bridge

| File | What it shows |
|------|----------------|
| `client/desktop_sidecar.py` | Line-oriented JSON protocol between the Tauri shell and the Python automation process (stdin/stdout RPC, errors on stderr). |

### Client — API and product logic

| File | What it shows |
|------|----------------|
| `client/llm_client.py` | Licence-key client to the API proxy — no DeepSeek keys on the user’s machine, retries, typed task routing. |
| `client/http_headers.py` | Shared request headers (dependency of `llm_client`). |
| `client/profile_generator.py` | Onboarding: resume text → structured candidate profile via LLM + schema validation. |
| `client/seek_region.py` | NZ/AU region handling used during profile generation. |
| `client/keyword_generator.py` | Resume → 21 distinct SEEK search keywords (prompt design grounded in how Seek search behaves). |
| `client/matcher_runtime.py` | Batch fit scoring (1–10) before credits are spent on an application cycle. |

### Client — browser (launch only)

| File | What it shows |
|------|----------------|
| `client/browser_launcher.py` | Brave discovery, CDP attach, and launch policy — real browser integration without the DOM automation layer. |

### Server

| File | What it shows |
|------|----------------|
| `server/credits.py` | Credit ledger: reserve → commit or refund so users are only charged for successful LLM work. |
| `server/security.py` | Threat model, rate limits, HMAC signing, input validation, and response sanitization for a pay-per-use LLM proxy. |

### Excerpt (not the full API)

| File | What it shows |
|------|----------------|
| `examples/proxy_completion.py` | Cut from production `proxy.py`: authenticate licence → reserve credits → call DeepSeek → commit or refund on failure. |

### Config

| File | What it shows |
|------|----------------|
| `requirements.txt` | Python dependencies for the modules above. |
| `.env.example` | Configuration shape only — no secrets. |

---

## Not included (private production)

- Full DOM automation and apply pipeline (`inspect_selectors_runtime.py`, ~4k lines)
- Full form/classify/cover-letter orchestration (`answerer_runtime.py`, `desktop_core.py`)
- Complete `server/proxy.py` and payment-provider integration
- Architecture/deployment doc dumps, production configs, user data, release pipeline

Those stay in the private tree. The automation and orchestration layers are the product; this sample is proof of engineering across the stack, not a fork kit.

---

## Security and privacy

- Applications run in the **user’s own** SEEK session; SEEK passwords are not stored.
- Application history stays on the user’s machine.
- Licence keys authenticate to the proxy; LLM usage is metered per account.

---

## Author

**Alec Curry** — built and shipped RoleRunner solo (June 2026).

Questions or a walkthrough of the live app: [rolerunner.online](https://rolerunner.online).

---

*Portfolio sample. Full source and production deployment remain private.*
