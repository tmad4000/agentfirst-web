"""
Agent-First Web verifier.

GET /check?url=https://example.com
  -> JSON report of which surfaces the site implements and which
     per-environment badges it has earned.

Serves:
  /           -> simple HTML form so humans can kick off a check
  /check      -> JSON API, the real thing

Run with:  gunicorn -b 127.0.0.1:7431 agentfirst_checker:app
"""
from __future__ import annotations

import json
import re
import socket
from dataclasses import dataclass, field, asdict
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from flask import Flask, jsonify, request, Response

REQUEST_TIMEOUT = 8  # seconds per HTTP request
USER_AGENT = "AgentFirstWebChecker/1.0 (+https://agentfirst.globalbr.ai/check)"

app = Flask(__name__)


# ---------- SAFETY: don't let /check become an SSRF cannon ----------

_PRIVATE_NETS = [
    ("10.", None), ("192.168.", None), ("127.", None), ("0.", None),
    ("169.254.", None), ("::1", None), ("fc", None), ("fd", None),
]

def _is_private(host: str) -> bool:
    try:
        ip = socket.gethostbyname(host)
    except socket.gaierror:
        return True
    # rough private-ranges check
    if ip.startswith(("10.", "127.", "0.", "169.254.")):
        return True
    if ip.startswith("192.168."):
        return True
    if ip.startswith("172."):
        try:
            second = int(ip.split(".")[1])
            if 16 <= second <= 31:
                return True
        except (ValueError, IndexError):
            return True
    return False


def _normalize(url: str) -> str | None:
    """Force a https URL and reject anything that doesn't parse to an http(s) origin."""
    url = url.strip()
    if not url:
        return None
    if "://" not in url:
        url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return None
    if not parsed.netloc:
        return None
    if _is_private(parsed.hostname or ""):
        return None
    # strip any path — we probe relative to origin
    return urlunparse((parsed.scheme, parsed.netloc, "/", "", "", ""))


# ---------- REPORT STRUCTURE ----------

@dataclass
class Probe:
    name: str
    url: str
    passed: bool
    detail: str = ""
    status: int | None = None

@dataclass
class Report:
    origin: str
    probes: list[Probe] = field(default_factory=list)
    badges: list[str] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)


def _get(url: str, headers: dict[str, str] | None = None) -> tuple[int | None, dict[str, str], str]:
    try:
        r = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, **(headers or {})},
            timeout=REQUEST_TIMEOUT,
            allow_redirects=True,
            stream=False,
        )
        # only take the first 128KB of the body — enough to detect everything
        body = r.text if len(r.content) < 128 * 1024 else r.content[:128 * 1024].decode("utf-8", errors="replace")
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, body
    except requests.RequestException as e:
        return None, {}, f"__error__: {type(e).__name__}: {e}"


# ---------- PROBES (one per pattern in the spec) ----------

def probe_content_negotiation(origin: str) -> Probe:
    """Pattern 01: Accept: text/markdown."""
    status, headers, body = _get(origin, headers={"Accept": "text/markdown"})
    if status is None:
        return Probe("content_negotiation", origin, False, f"request failed ({body[:200]})")
    ct = headers.get("content-type", "")
    passes_md = "text/markdown" in ct
    passes_vary = "accept" in headers.get("vary", "").lower()
    link_alt = "text/markdown" in headers.get("link", "")
    if passes_md:
        return Probe(
            "content_negotiation", origin, True,
            f"Content-Type: {ct}; Vary: {headers.get('vary','—')}; Link alt: {link_alt}",
            status,
        )
    # try .md suffix on origin's index (best-effort; most sites don't index.md)
    return Probe(
        "content_negotiation", origin, False,
        f"no text/markdown on home (got {ct or 'unknown'}); Vary:{passes_vary} Link-alt:{link_alt}",
        status,
    )


def probe_agents_md(origin: str) -> Probe:
    url = urljoin(origin, "/AGENTS.md")
    status, headers, body = _get(url)
    if status == 200 and "# " in body[:2000] or (status == 200 and len(body) > 100):
        hints = []
        if re.search(r"(?i)api[-_ ]?key|bearer|authorization", body):
            hints.append("auth")
        if re.search(r"(?i)sign[\s-]?up|/accounts|register", body):
            hints.append("signup")
        if re.search(r"(?i)/llms\.txt", body):
            hints.append("llms.txt")
        if re.search(r"(?i)/\.well-known/mcp", body):
            hints.append("mcp")
        return Probe("agents_md", url, True, f"{len(body)}B; mentions: {', '.join(hints) or 'none'}", status)
    return Probe("agents_md", url, False, f"not found (status {status})", status)


def probe_llms_txt(origin: str) -> Probe:
    url = urljoin(origin, "/llms.txt")
    status, headers, body = _get(url)
    if status == 200:
        has_h1 = bool(re.match(r"^#\s", body.strip()))
        has_sections = body.count("\n## ") > 0 or body.count("\n# ") > 0
        return Probe(
            "llms_txt", url, True,
            f"{len(body)}B; H1:{has_h1} sections:{has_sections}",
            status,
        )
    return Probe("llms_txt", url, False, f"not found (status {status})", status)


def probe_mcp_server_card(origin: str) -> Probe:
    url = urljoin(origin, "/.well-known/mcp/server-card.json")
    status, headers, body = _get(url)
    if status == 200:
        try:
            j = json.loads(body)
            tools = j.get("tools", [])
            return Probe(
                "mcp_server_card", url, True,
                f"SEP-1649 card; tools: {len(tools) if isinstance(tools, list) else 'n/a'}",
                status,
            )
        except json.JSONDecodeError:
            return Probe("mcp_server_card", url, False, "not JSON", status)
    return Probe("mcp_server_card", url, False, f"not found (status {status})", status)


def probe_mcp_enumeration(origin: str) -> Probe:
    url = urljoin(origin, "/.well-known/mcp")
    status, headers, body = _get(url)
    if status == 200:
        try:
            j = json.loads(body)
            endpoints = j.get("endpoints", [])
            return Probe(
                "mcp_enumeration", url, True,
                f"SEP-1960 enum; endpoints: {len(endpoints) if isinstance(endpoints, list) else 'n/a'}",
                status,
            )
        except json.JSONDecodeError:
            return Probe("mcp_enumeration", url, True, "present (non-JSON response)", status)
    return Probe("mcp_enumeration", url, False, f"not found (status {status})", status)


def probe_webmcp(origin: str) -> Probe:
    """Look at the HTML of origin for clues that WebMCP tools are registered."""
    status, headers, body = _get(origin)
    if status is None:
        return Probe("webmcp", origin, False, "origin fetch failed")
    if "modelContext.registerTool" in body or "navigator.modelContext" in body:
        return Probe("webmcp", origin, True, "navigator.modelContext present in HTML", status)
    # also check any linked scripts with 'webmcp' in name
    scripts = re.findall(r'<script[^>]+src="([^"]+)"', body)
    for src in scripts:
        if "webmcp" in src.lower():
            return Probe("webmcp", urljoin(origin, src), True, f"referenced {src}", status)
    return Probe("webmcp", origin, False, "no navigator.modelContext or webmcp script tag", status)


def probe_signup(origin: str) -> Probe:
    """Heuristic: look at /AGENTS.md and /llms.txt for a 'POST /.../accounts' pattern,
    or try to hit common signup endpoints and see if we get a well-shaped JSON
    4xx (not HTML)."""
    candidates = [
        "/api/v1/accounts",
        "/api/v1/auth/register",
        "/api/accounts",
        "/api/register",
    ]
    # A GET to a POST-only signup endpoint typically returns 405 with JSON.
    # If any of them return JSON (any code), that's a strong signal the
    # endpoint exists and is agent-facing.
    for path in candidates:
        url = urljoin(origin, path)
        status, headers, body = _get(url)
        ct = headers.get("content-type", "")
        if status and "json" in ct:
            return Probe("programmatic_signup", url, True, f"endpoint present (status {status}, JSON)", status)
    return Probe("programmatic_signup", origin, False, "no common signup endpoint returned JSON")


def probe_json_errors(origin: str) -> Probe:
    """Hit a path unlikely to exist and see if we get JSON back (per §4.10)."""
    url = urljoin(origin, "/api/v1/__agentfirst_nonexistent__")
    status, headers, body = _get(url)
    ct = headers.get("content-type", "")
    if status and status >= 400 and "json" in ct:
        return Probe("json_errors", url, True, f"status {status}, Content-Type: {ct}", status)
    return Probe(
        "json_errors", url, False,
        f"expected 4xx JSON, got status {status} Content-Type: {ct or '—'}",
        status,
    )


def probe_cors(origin: str) -> Probe:
    """Agent-facing GETs SHOULD send ACAO. Check the homepage."""
    status, headers, _ = _get(origin)
    acao = headers.get("access-control-allow-origin")
    if acao:
        return Probe("cors", origin, True, f"Access-Control-Allow-Origin: {acao}", status)
    return Probe("cors", origin, False, "no Access-Control-Allow-Origin on homepage", status)


def probe_bootstrap(origin: str) -> Probe:
    """Optional, informational: any /.well-known/*.json bootstrap manifest."""
    for path in ["/.well-known/agent-bootstrap.json", "/.well-known/wikihub.json", "/.well-known/openapi.json"]:
        url = urljoin(origin, path)
        status, headers, body = _get(url)
        if status == 200:
            return Probe("bootstrap_manifest", url, True, f"found at {path}", status)
    return Probe("bootstrap_manifest", origin, False, "no bootstrap manifest found")


# ---------- ORCHESTRATION + BADGES ----------

ALL_PROBES = [
    probe_content_negotiation,
    probe_agents_md,
    probe_llms_txt,
    probe_mcp_server_card,
    probe_mcp_enumeration,
    probe_webmcp,
    probe_signup,
    probe_json_errors,
    probe_cors,
    probe_bootstrap,
]


def _compute_badges(probes: list[Probe]) -> list[str]:
    by_name = {p.name: p.passed for p in probes}
    badges = []
    if by_name.get("content_negotiation"):
        badges.append("Markdown Native")
    if by_name.get("agents_md") and by_name.get("json_errors") and by_name.get("programmatic_signup"):
        badges.append("Headless Ready")
    if by_name.get("mcp_server_card") or by_name.get("mcp_enumeration"):
        badges.append("MCP Server")
    if by_name.get("webmcp"):
        badges.append("WebMCP Ready")
    # Agent UX requires a surface we can't reliably detect from the outside,
    # so we don't award it from the verifier.
    return badges


def check(url: str) -> Report:
    origin = _normalize(url)
    if origin is None:
        return Report(origin=url, probes=[], badges=[], summary={"error": "invalid or disallowed URL"})
    report = Report(origin=origin)
    for fn in ALL_PROBES:
        try:
            report.probes.append(fn(origin))
        except Exception as e:  # noqa: BLE001
            report.probes.append(Probe(fn.__name__.removeprefix("probe_"), origin, False, f"probe errored: {e}"))
    report.badges = _compute_badges(report.probes)
    passed = sum(1 for p in report.probes if p.passed)
    report.summary = {
        "probes_total": len(report.probes),
        "probes_passed": passed,
        "badges_earned": len(report.badges),
    }
    return report


# ---------- HTTP LAYER ----------

@app.route("/")
def home():
    html = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<title>Agent-First Web Check</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, 'Inter', sans-serif;
         background:#0a0a12;color:#e8e8f0;max-width:720px;margin:3rem auto;
         padding:0 1.5rem;line-height:1.65; }
  h1 { background:linear-gradient(135deg,#e8e8f0 30%,#8b5cf6 60%,#3b82f6 100%);
       -webkit-background-clip:text;-webkit-text-fill-color:transparent;
       font-size:2rem;margin-bottom:0.5rem; letter-spacing:-0.02em;}
  p { color:#9999b8; }
  form { margin:2rem 0; display:flex; gap:0.5rem; }
  input[type=url] { flex:1; padding:0.7rem 1rem; font-size:1rem;
                    background:#181828;border:1px solid #2a2a44;
                    border-radius:8px; color:#e8e8f0; font-family:inherit;}
  input[type=url]:focus { outline:none;border-color:#8b5cf6; }
  button { padding:0.7rem 1.5rem;background:linear-gradient(135deg,#8b5cf6,#3b82f6);
           border:none;border-radius:8px;color:#fff;font-weight:600;cursor:pointer;
           font-family:inherit;font-size:0.95rem; }
  button:hover { box-shadow:0 4px 20px rgba(139,92,246,0.3); }
  #out { margin-top:1.5rem; font-family:'SF Mono',Consolas,monospace;
         font-size:0.85rem; background:#0d0d18;border:1px solid #2a2a44;
         border-radius:8px;padding:1.2rem;white-space:pre-wrap;overflow-x:auto;
         color:#9999b8;max-height:70vh;overflow-y:auto;}
  .badge { display:inline-block;padding:0.3rem 0.7rem;margin:0.2rem 0.3rem 0.2rem 0;
           background:rgba(139,92,246,0.15);color:#8b5cf6;
           border:1px solid rgba(139,92,246,0.3);border-radius:6px;
           font-size:0.8rem;font-weight:600;}
  .pass { color:#10b981; }
  .fail { color:#f43f5e; }
  a { color:#06b6d4; }
</style>
</head>
<body>
<h1>Agent-First Web Check</h1>
<p>Probe a URL and see which <a href="/">Agent-First Web</a> patterns it implements.
Returns <a href="/check?url=https://wikihub.globalbr.ai">JSON</a> if you call <code>/check</code> directly.</p>
<form onsubmit="check(event)">
  <input type="url" id="url" placeholder="https://yoursite.com" required>
  <button type="submit">Check</button>
</form>
<div id="out">Try one:  <a href="#" onclick="go('https://wikihub.globalbr.ai');return false">wikihub</a> &middot; <a href="#" onclick="go('https://listhub.globalbr.ai');return false">listhub</a> &middot; <a href="#" onclick="go('https://github.com');return false">github.com</a></div>
<script>
async function go(u){ document.getElementById('url').value=u; check({preventDefault:()=>{}}); }
async function check(e){
  e.preventDefault();
  const url = document.getElementById('url').value;
  const out = document.getElementById('out');
  out.textContent = 'Checking ' + url + '…';
  try {
    const r = await fetch('/check?url=' + encodeURIComponent(url));
    const j = await r.json();
    let html = '';
    html += '<b>Origin:</b> ' + (j.origin||'—') + '\\n\\n';
    html += '<b>Badges earned:</b>\\n';
    if (j.badges && j.badges.length) {
      html += j.badges.map(b=>'<span class="badge">'+b+'</span>').join(' ') + '\\n\\n';
    } else {
      html += '  <i style="color:#666">none yet</i>\\n\\n';
    }
    html += '<b>Probes:</b>\\n';
    (j.probes||[]).forEach(p=>{
      const icon = p.passed ? '<span class="pass">PASS</span>' : '<span class="fail">FAIL</span>';
      html += '  [' + icon + ']  ' + p.name.padEnd(24) + '  ' + (p.detail||'') + '\\n';
    });
    html += '\\n<b>Summary:</b> ' + JSON.stringify(j.summary);
    out.innerHTML = html;
  } catch(err){
    out.textContent = 'Error: ' + err;
  }
}
</script>
<script>
// The proxy can mount Flask's / at /checker. Never track a supplied URL.
window.addEventListener('load', () => {
  if (location.origin !== 'https://agentfirst.ideaflow.app' ||
      !['/', '/checker', '/checker/'].includes(location.pathname) ||
      location.search || location.hash || window.top !== window) return;

  const dnt = [navigator.doNotTrack, navigator.msDoNotTrack, window.doNotTrack];
  if (navigator.globalPrivacyControl || dnt.some(v => [1, '1', 'yes'].includes(v))) return;
  try {
    if (localStorage.getItem('umami.disabled')) return;
  } catch {
    return; // Cannot verify the opt-out.
  }

  // Include pending scripts inserted by other bootstraps, before globals exist.
  const src = 'https://analytics.ideaflow.app/ideaflow.js';
  if (window.ideaflow || window.umami) return;
  for (const script of document.scripts) {
    if (script.hasAttribute('data-website-id')) return;
    const url = script.src.split(/[?#]/, 1)[0];
    if (url === src || url === 'https://analytics.ideaflow.app/if.js') return;
  }

  const loader = document.createElement('script');
  loader.async = true;
  loader.src = src;
  loader.referrerPolicy = 'no-referrer';
  loader.setAttribute('data-product', 'agentfirst');
  loader.setAttribute('data-respect-dnt', 'true');
  loader.setAttribute('data-privacy', 'strict');
  document.head.appendChild(loader);
}, {once: true});
</script>
</body></html>"""
    return Response(html, mimetype="text/html")


@app.route("/check")
def api_check():
    url = request.args.get("url", "").strip()
    if not url:
        return jsonify({"error": "missing url parameter"}), 400
    report = check(url)
    # JSON errors per the spec itself, because why not dogfood
    if report.summary.get("error"):
        return jsonify({
            "error": report.summary["error"],
            "origin": report.origin,
        }), 400
    return jsonify({
        "origin": report.origin,
        "badges": report.badges,
        "probes": [asdict(p) for p in report.probes],
        "summary": report.summary,
    })


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=7431)
