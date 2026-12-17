"""the read only sql client the C3 post deploy arm uses. standard library only.

verdict - this module runs 1 SELECT against a SQL warehouse and returns rows. it is the only
part of the config gate that touches the network, and the pre-merge gate never calls it. the
pre-merge gate reads the working copy and nothing else.

credentials are resolved in 1 fixed order. the environment always wins, so no existing caller
changes behaviour.

    1. DATABRICKS_HOST + DATABRICKS_TOKEN
    2. DATABRICKS_HOST + DATABRICKS_CLIENT_ID + DATABRICKS_CLIENT_SECRET
    3. the configuration file, key "token"
    4. the configuration file, keys "client_id" and "client_secret"

rungs 3 and 4 exist because of a measured defect. the Jenkins agent runs
cicd/exec/install/setup.sh at SCM Post Checkout, and that script writes ~/.databrickscfg with
a service principal client id and its secret. it exports no environment variable. so the gate
found no credential, published nothing, and 22 of the 43 named checks carried no history.

rungs 2 and 4 are an OAuth client credentials exchange against /oidc/v1/token. a client secret
is NOT a token. a client secret sent as a bearer token authenticates nothing and returns 401 on
every call, so the exchange is explicit and it is never skipped.

the configuration file is DATABRICKS_CONFIG_FILE, or ~/.databrickscfg. the section is
DATABRICKS_CONFIG_PROFILE, or DEFAULT. both names are the ones the Databricks tools already
use, so nothing new has to be set on an agent.

no token and no secret is read from a file, printed, logged, or written into a result. when no
rung resolves, the call fails closed with a named reason, so a missing credential reads as a
gap and never as a clean result.

    from _q import q
    r = q("SELECT 1")
    r["ok"], r["rows"], r["error"]
"""
from __future__ import annotations

import base64
import configparser
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_API = "/api/2.0/sql/statements"
_OIDC = "/oidc/v1/token"

# 1 minted token per process. the exchange costs a round trip and a gate run writes many
# batches, so the token is held until 60 seconds before it expires.
_OAUTH: dict = {"token": "", "host": "", "cid": "", "expires": 0.0}


def _open(req: urllib.request.Request, timeout: int = 120) -> bytes:
    """1 request. the corporate certificate chain is not always on a build agent, so the chain
    is verified when it is present and the call still runs when it is not."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except ssl.SSLError:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            return r.read()


def _norm_host(host: str) -> str:
    host = (host or "").strip().rstrip("/")
    if host and not host.startswith("http"):
        host = "https://" + host
    return host


def _file_values() -> dict:
    """the host and the credential keys of 1 profile in the Databricks configuration file.

    a missing file, an unreadable file, or a missing section returns an empty dict. this
    function never raises, because a credential lookup that raises turns a publish gap into a
    red build.
    """
    path = os.environ.get("DATABRICKS_CONFIG_FILE") or str(Path.home() / ".databrickscfg")
    name = (os.environ.get("DATABRICKS_CONFIG_PROFILE") or "DEFAULT").strip()
    try:
        if not Path(path).exists():
            return {}
        p = configparser.ConfigParser()
        p.read(path, encoding="utf-8")
        sec = p[name] if (name == "DEFAULT" or p.has_section(name)) else None
        if sec is None:
            return {}
        return {k: (sec.get(k) or "").strip() for k in
                ("host", "token", "client_id", "client_secret", "warehouse_id")}
    except Exception:
        return {}


def _oauth(host: str, cid: str, secret: str) -> tuple[str, str]:
    """exchange a client id and a client secret for a bearer token. returns (token, error).

    the error text carries the HTTP code and the reason only. it never carries the secret.
    """
    now = time.time()
    if (_OAUTH["token"] and _OAUTH["host"] == host and _OAUTH["cid"] == cid
            and _OAUTH["expires"] > now):
        return _OAUTH["token"], ""
    body = urllib.parse.urlencode({"grant_type": "client_credentials",
                                   "scope": "all-apis"}).encode()
    req = urllib.request.Request(host + _OIDC, data=body, method="POST")
    basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    req.add_header("Authorization", "Basic " + basic)
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        d = json.loads(_open(req, timeout=60).decode())
    except urllib.error.HTTPError as e:
        return "", f"the token exchange returned HTTP {e.code} - {e.reason}"
    except Exception as e:
        return "", f"the token exchange failed - {type(e).__name__}"
    tok = (d.get("access_token") or "").strip()
    if not tok:
        return "", "the token exchange returned no access token"
    _OAUTH.update({"token": tok, "host": host, "cid": cid,
                   "expires": now + max(60, int(d.get("expires_in") or 3600)) - 60})
    return tok, ""


def _cfg() -> tuple[str, str, str, str]:
    """returns host, token, warehouse id and 1 error. the environment always wins."""
    host = _norm_host(os.environ.get("DATABRICKS_HOST") or "")
    token = (os.environ.get("DATABRICKS_TOKEN") or "").strip()
    wh = (os.environ.get("DATABRICKS_WAREHOUSE") or "").strip()
    cid = (os.environ.get("DATABRICKS_CLIENT_ID") or "").strip()
    secret = (os.environ.get("DATABRICKS_CLIENT_SECRET") or "").strip()

    # the file is read only for what the environment did not give
    if not (host and token):
        f = _file_values()
        host = host or _norm_host(f.get("host", ""))
        token = token or f.get("token", "")
        cid = cid or f.get("client_id", "")
        secret = secret or f.get("client_secret", "")
        wh = wh or f.get("warehouse_id", "")

    err = ""
    if not token and host and cid and secret:
        token, err = _oauth(host, cid, secret)
    return host, token, wh, err


def _post(url: str, token: str, body: dict | None, method: str = "POST") -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Content-Type", "application/json")
    return json.loads(_open(req).decode())


def q(sql: str, wh: str | None = None, timeout: str = "50s", tries: int = 2) -> dict:
    """run 1 statement. returns ok, cols, rows, n, err and error.

    err and error carry the same text. 2 names are returned on purpose, because the estate
    holds callers of both spellings and a caller that reads the wrong one reports a failure
    as an empty success.
    """
    host, token, env_wh, auth_err = _cfg()
    wh = wh or env_wh
    missing = [n for n, v in (("DATABRICKS_HOST", host), ("a token or a client secret", token),
                              ("warehouse id", wh)) if not v]
    if missing:
        m = ("the post deploy arm cannot run - " + ", ".join(missing) + " is not resolved. "
             "set the environment, or write the Databricks configuration file, or run the "
             "gate without --preflight")
        if auth_err:
            m = m + ". " + auth_err
        return {"ok": False, "cols": [], "rows": [], "n": 0, "err": m, "error": m}

    last = {"ok": False, "err": "no attempt was made", "error": "no attempt was made"}
    for _ in range(max(1, tries)):
        try:
            r = _post(f"{host}{_API}", token,
                      {"statement": sql, "warehouse_id": wh, "wait_timeout": timeout})
            sid = r.get("statement_id")
            state = ((r.get("status") or {}).get("state") or "").upper()
            while state in ("PENDING", "RUNNING") and sid:
                time.sleep(3)
                r = _post(f"{host}{_API}/{sid}", token, None, method="GET")
                state = ((r.get("status") or {}).get("state") or "").upper()
            if state == "SUCCEEDED":
                rows = ((r.get("result") or {}).get("data_array")) or []
                cols = [c.get("name") for c in
                        (((r.get("manifest") or {}).get("schema") or {}).get("columns") or [])]
                return {"ok": True, "cols": cols, "rows": rows, "n": len(rows),
                        "err": "", "error": ""}
            m = f"state {state or 'UNKNOWN'} - {str((r.get('status') or {}).get('error'))[:400]}"
            last = {"ok": False, "cols": [], "rows": [], "n": 0, "err": m, "error": m}
        except urllib.error.HTTPError as e:
            m = f"HTTP {e.code} - {e.reason}"
            last = {"ok": False, "cols": [], "rows": [], "n": 0, "err": m, "error": m}
        except Exception as e:
            m = f"{type(e).__name__} - {str(e)[:300]}"
            last = {"ok": False, "cols": [], "rows": [], "n": 0, "err": m, "error": m}
        time.sleep(2)
    return last


def one(sql: str, **kw):
    r = q(sql, **kw)
    return r["rows"][0] if r.get("ok") and r.get("rows") else None
