# Agent-First Web verifier

Small Flask service that probes a URL for the ten patterns defined in the
[spec](../spec.md#4-patterns) and awards [badges](../spec.md#5-badges).

Deployed at <https://agentfirst.globalbr.ai/checker>. Use `/check?url=…` for
the JSON API.

## What it probes

| Probe | Spec section |
|-------|--------------|
| `content_negotiation` | §4.1 — `Accept: text/markdown` |
| `agents_md` | §4.2 — `/AGENTS.md` |
| `llms_txt` | §4.6 — `/llms.txt` |
| `mcp_server_card` | §4.7 — SEP-1649 |
| `mcp_enumeration` | §4.7 — SEP-1960 |
| `webmcp` | §4.8 — `navigator.modelContext` in home HTML |
| `programmatic_signup` | §4.3 — JSON from a candidate signup path |
| `json_errors` | §4.10 — 4xx returns JSON |
| `cors` | §4.10 — `Access-Control-Allow-Origin` |
| `bootstrap_manifest` | informational — any `/.well-known/*.json` |

## Run locally

```bash
python3 -m venv venv
./venv/bin/pip install flask requests gunicorn
./venv/bin/gunicorn -b 127.0.0.1:7431 app:app
# then hit http://127.0.0.1:7431/check?url=https://example.com
```

Or just `./venv/bin/python app.py` — Flask dev server.

## Public checker analytics

Only the HTML form loads Ideaflow analytics, after window load on the exact
HTTPS origin `agentfirst.ideaflow.app`. The browser checks the public mount
(`/checker`, `/checker/` or Flask's own `/`), skips queries, fragments and
embeds, and honors DNT, Global Privacy Control and `umami.disabled`. Strict
mode records an anonymous pageview with a fixed `/` URL and `agentfirst`
title. No check submissions, results or identities are tracked.

Run `node checker/analytics.test.mjs` from the repository root with Node 22
and the checker dependencies available to `python3`. Tests use Flask's test
client and a simulated browser with no network access.

Before release, confirm that the public proxy serves this form at `/checker`.
The separate landing and spec page renderers are absent from this repository.
Verify any proxy consent rules and CSP for the inline bootstrap and the exact
`https://analytics.ideaflow.app` script and connection origin. Check for existing
injected trackers. Verify the reviewed strict wrapper is live and its 300-second
cache window has elapsed before enabling the checker change. Older wrappers
ignore the strict privacy attribute.

## Deploy

`agentfirst-checker.service` is the systemd unit used in production.

```bash
sudo cp app.py /opt/agentfirst-checker/app.py
sudo cp agentfirst-checker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now agentfirst-checker
```

Then reverse-proxy `/check` and `/checker` from your public hostname to
`127.0.0.1:7431` (example nginx block in
[`../examples/nginx.conf`](../examples/nginx.conf) — if present).

## Known limits

- **Best-effort content negotiation.** The probe only tries the origin root.
  Some sites serve markdown on article pages but HTML on `/`. PRs welcome.
- **Agent UX badge is not awarded from the outside.** The "For Agents" nav
  entry and handoff primitive need subjective evaluation.
- **No auth.** The verifier only probes public surfaces. It can't test
  programmatic signup end-to-end (which would require actually creating an
  account, which would pollute your user space).
- **No SSRF to private ranges.** The `_is_private` check rejects 10.x / 192.168
  / 127.x / 169.254.x / 172.16–31.x.
