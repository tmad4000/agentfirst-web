# The Agent-First Web

A standard for websites that work as well for AI agents as they do for humans.
Four agent environments. Ten patterns. One reference implementation.

> **Non-normative overview.** The formal spec with MUST/SHOULD language is in
> [`spec.md`](spec.md). This file is the readable version — the same material
> organized for humans.

---

## The four environments

"Agent" is a category, not a species. Each environment has different auth,
different discovery, different latency tolerance. Plan for each one independently —
no single progressive ladder blocks the others.

| Environment | Minimum | Recommended |
|-------------|---------|-------------|
| **1. Browser agents** — Chrome + Model Context Tool Inspector, in-tab assistants, Arc Max | Same-origin API that accepts the user's existing cookie session. JSON errors. | `navigator.modelContext.registerTool()` for reads and search. Page-context tools. |
| **2. Headless coding agents** — Claude Code, Codex, Cursor background, Cortex, scripts | `AGENTS.md`. Programmatic signup. Bearer-token API. JSON errors with `Retry-After`. | Re-retrievable PAT. Credentials-file convention. `Accept: text/markdown`. Magic-login-link endpoint. |
| **3. MCP-client agents** — Claude Desktop, Cursor IDE, custom MCP hosts | `/.well-known/mcp/server-card.json` (SEP-1649) or `/.well-known/mcp` (SEP-1960). | Ship both. Typed tool definitions. Documented `setup.md`. |
| **4. Users without their own agent** — First-party agent bar, sidebar, command palette | A UI element that invokes agent behavior against your own API with the logged-in session. | A "For Agents" nav link. An *Open in your agent* handoff. Transitional UX — it fades as 1–3 become ubiquitous. |

Ship whichever environments your users actually live in. You don't owe the
browser-agent surface to a SaaS whose users all live in Claude Code.

---

## The ten patterns

Ordered by impact-per-hour-of-work. Start at the top.

### 1. Content negotiation + `.md` suffix

The single highest-leverage pattern. Every page that renders HTML should also
respond to `Accept: text/markdown` with the raw markdown source + frontmatter.
Support the `.md` suffix fallback for clients that can't set headers. Set
`Vary: Accept` and `Link: rel=alternate`. ~80% token reduction measured on
commercial CDNs; zero SEO cost.

### 2. `AGENTS.md` at site root

Plain markdown at `/AGENTS.md`. Tell an agent how to use your site: how to
sign up, where the API is, how to auth, how to clone content, where `setup.md`
lives. This format has multi-vendor adoption (Codex, Claude Code, Cursor). Don't
over-engineer it — a humans-read-this file agents happen to also read.

### 3. Programmatic signup — no email, no CAPTCHA

`POST /api/v1/accounts {"username": "..."}` returns `{user_id, username, api_key}`.
If you need abuse prevention, offer a hashcash / proof-of-work token as an
alternative to CAPTCHA. Agents can compute PoW; they can't read CAPTCHAs. Email
is an *optional* affiliation field, not a gate.

### 4. Re-retrievable PAT + credentials file

One-shot API keys lose themselves the moment a coding agent restarts. Provide
`POST /auth/key` that exchanges username+password for a current PAT. On signup,
return a `client_config` suggesting a canonical path (`~/.appname/credentials.json`,
mode 0600) and shell/Python snippets to read it.

### 5. Magic login links

An agent with a valid PAT can ask for a one-time, short-lived URL that logs the
user into the browser without exposing the key in the URL. Essential for "the
agent did the work — now let me confirm in my browser" flows.

### 6. `llms.txt` + `llms-full.txt`

AnswerDotAI-style site index at the root. Useful for credibility, onboarding,
sitemap-style crawls. **Be honest: adoption among major answer engines is under 1%.**
It's not a retrieval signal. Ship it because it's cheap and lets one-shot agent
conversations locate your entry points — don't expect traffic.

### 7. MCP discovery: `.well-known/mcp/*`

Two specs are in flight — SEP-1649 (`server-card.json`) and SEP-1960
(`.well-known/mcp` enumeration). Neither has merged into the core MCP spec. Ship
both; they're cheap. Claude Desktop and Cursor already probe for them.

### 8. WebMCP tool registration (where it works)

On every page, `navigator.modelContext.registerTool({...})` for typed read/search
tools that inherit the user's browser session. Today this is Chrome-only (flag);
Safari/Firefox silent. Registering *read/search* tools is pure win. Writes still
want a confirm step in the sidebar.

### 9. Coding-agent-with-filesystem pattern

Most of the LLM-wiki ecosystem already works this way. The agent clones your git
repo, operates on files directly (read/write/edit), and pushes back. No custom
tool API required — just a public git remote and a push token. WikiHub's Curator
formalizes this; Karpathy-style wikis informalize it.

### 10. JSON errors, CORS, and `X-Agent-Name`

Every 4xx and 429 response: `{error, retry_after_seconds, quota_remaining, docs_url}` —
never an HTML error page. `Access-Control-Allow-Origin` on all public GET endpoints.
Log an optional `X-Agent-Name` request header (no enforcement — just audit). This
is the forward-compatible shell for a future agent-identity standard.

---

## Honest tradeoffs

Every standard has sharp edges. Pretending otherwise is how standards die.

- **Traffic.** `llms.txt` will not bring you users. Under 1% adoption among
  major LLM answer engines. Ship it for credibility, not referral traffic.
- **Reach.** WebMCP is Chrome-only for now. Safari and Firefox are in the W3C
  working group, not shipping. Plan accordingly.
- **UX.** Auto-confirming every write is UX-hostile. For write-heavy tools,
  require a confirm step or an explicit opt-in. Best-in-class apps treat read
  as silent and write as sharable-for-review.
- **Identity.** "Agent identity" has no consumer-grade standard. RFC 8693 (token
  exchange) is the formal primitive, but no major agent host implements it.
  Anthropic explicitly rejected third-party OAuth. Ship PATs, log an optional
  `X-Agent-Name`, keep an `actor` column nullable in your audit tables.
- **Discovery.** MCP discovery is fragmented (and that's okay). SEP-1649 and
  SEP-1960 are the two active proposals. Neither has merged. Ship both.

---

## Badges

One site can be excellent for headless agents and irrelevant to browser agents.
Badges are awarded per environment, not cumulatively.

- **Markdown Native** — Pattern 1
- **Headless Ready** — Patterns 2, 3, 10
- **MCP Server** — Pattern 7
- **WebMCP Ready** — Patterns 1, 8, 10
- **Agent UX** — Environment 4 minimum + "For Agents" nav + handoff primitive

An [automated verifier](https://agentfirst.globalbr.ai/checker) probes a URL
and awards the badges it has actually earned.

---

## Reference implementation

[WikiHub](https://wikihub.globalbr.ai) is the reference. Every pattern above is
live and testable:

- `/AGENTS.md` — Pattern 2
- `/llms.txt`, `/llms-full.txt` — Pattern 6
- `/.well-known/mcp/server-card.json` — Pattern 7 (SEP-1649)
- `/.well-known/wikihub.json` — bootstrap manifest
- `/api/docs` — Pattern 3 + interactive API reference
- `POST /api/v1/auth/magic-link` — Pattern 5

Novel contribution: WikiHub's **Curator Agent** formalizes Pattern 9. Every
wiki can be edited by a Claude-Code-style agent that clones the wiki's bare git
repo into a session workspace, operates on markdown files with read/write/edit/bash
tools, and pushes commits back. The API is the filesystem.
