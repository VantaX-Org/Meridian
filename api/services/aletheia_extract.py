"""On-premises client of the attribute extraction model: it returns character offsets only, never a value
(docs/phase2/W5-scale-aletheia-spec.md section 6.6).

No text leaves the customer network. ``allowed`` is checked at every call and a base URL that is not on premises
raises ``NotOnPremises``. The tenant's configured assistant provider (``get_llm``) is never used, so a tenant whose
assistant is a cloud model still extracts on premises or not at all.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import socket
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from api.config import settings

logger = logging.getLogger(__name__)

BATCH = 16
TIMEOUT_S = 60
MAX_TARGETS_PER_TEXT = 20
MAX_VALUES_PER_TARGET = 50


class NotOnPremises(Exception):
    """The configured endpoint is not inside the customer network."""


def _allow_names() -> set[str]:
    return {h.strip().lower() for h in settings.onprem_hosts.split(",") if h.strip()}


def _resolve(host: str) -> list[str]:
    return sorted({str(ai[4][0]) for ai in socket.getaddrinfo(host, None)})


def _private(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    return ip.is_private or ip.is_loopback or ip.is_link_local


def _check(base_url: str) -> tuple[bool, str, str | None]:
    """(ok, reason, address the connection must use or None for an allowlisted name)."""
    try:
        u = urlsplit(base_url or "")
        host = (u.hostname or "").lower()
    except ValueError:
        return False, "The endpoint address is not a valid URL.", None
    if u.scheme not in ("http", "https") or not host:
        return False, "The endpoint must be an http or https URL with a host.", None
    if u.username or u.password:
        return False, "The endpoint URL must not carry credentials.", None
    if host in _allow_names():
        return True, "Host is on the on-premises list.", None
    try:
        addrs = _resolve(host)
    except OSError:
        return False, f"The host {host} does not resolve.", None
    if not addrs or not all(_private(a) for a in addrs):
        return False, f"The host {host} is not on the private network.", None
    return True, "Host resolves to private addresses only.", addrs[0]


def allowed(base_url: str) -> tuple[bool, str]:
    ok, reason, _ = _check(base_url)
    return ok, reason


def _pinned(base_url: str) -> str:
    """The URL to connect to: the address that was checked, so a name cannot resolve elsewhere a moment later."""
    ok, reason, addr = _check(base_url)
    if not ok:
        raise NotOnPremises(reason)
    if addr is None:
        return base_url
    u = urlsplit(base_url)
    host = f"[{addr}]" if ":" in addr else addr
    return urlunsplit((u.scheme, f"{host}:{u.port}" if u.port else host, u.path, u.query, u.fragment))


def _url() -> str:
    kind = settings.attr_model
    if settings.attr_model_url:
        return settings.attr_model_url
    return settings.ollama_base_url if kind == "ollama" else ""


def target() -> dict | None:
    """``{"kind", "base_url", "model"}``, or None when off, not configured or not allowed."""
    kind = settings.attr_model
    if kind in ("off", "aletheia"):
        # aletheia: the sidecar publishes no extraction contract, and Meridian does not guess one
        return None
    url = _url()
    if not url:
        return None
    try:
        return {"kind": kind, "base_url": _pinned(url), "model": settings.attr_model_name}
    except NotOnPremises:
        return None


def status() -> dict:
    kind = settings.attr_model
    url = _url()
    host = urlsplit(url).hostname if url else None
    out: dict[str, Any] = {"configured": kind != "off" and bool(url), "kind": kind, "host": host,
                           "allowed": False, "reason": None, "reachable": None, "model": settings.attr_model_name or None}
    if kind == "off":
        out["reason"] = "Model extraction is off. Only the deterministic stages run."
    elif kind == "aletheia":
        out["configured"] = False
        out["reason"] = "not_configured: the Aletheia sidecar publishes no extraction contract."
    elif not url:
        out["reason"] = "No endpoint is configured."
    else:
        out["allowed"], out["reason"] = allowed(url)
        if out["allowed"]:
            out["reachable"] = _reachable(url)
    return out


def _reachable(url: str) -> bool:
    try:
        import httpx

        return httpx.get(_pinned(url).rstrip("/") + "/api/tags", timeout=3).status_code < 500
    except Exception:  # noqa: BLE001 - a health probe
        return False


def _client(t: dict):
    from llm.provider import build_llm_from_config

    _pinned(t["base_url"])  # re-checked at every call
    return build_llm_from_config(provider="ollama", base_url=t["base_url"], model=t["model"], temperature=0.0,
                                 request_timeout=TIMEOUT_S)


def _prompt(texts: list[dict], targets: list[dict]) -> str:
    cands = [{"target": t["id"], "name": t.get("name"), "format": t.get("format"), "unit": t.get("unit"),
              "allowed": (t.get("values") or [])[:MAX_VALUES_PER_TARGET]} for t in targets[:MAX_TARGETS_PER_TEXT]]
    body = [{"i": i, "text": x["text"]} for i, x in enumerate(texts)]
    return ("Find where each target is stated in each text. Answer with JSON only: "
            '{"items":[{"i":<text index>,"target":<target id>,"start":<first character>,"end":<end, exclusive>}]}. '
            "Give character offsets into the text. Never give a value. If a target is not stated, leave it out.\n"
            f"targets: {json.dumps(cands, ensure_ascii=False)}\ntexts: {json.dumps(body, ensure_ascii=False)}")


def _items(raw: Any) -> list[dict]:
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    if isinstance(data, dict):
        data = data.get("items")
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


def _audit(tenant_id: str | None, texts: list[dict], model: str, started: float, ok: bool) -> None:
    chars = sum(len(x["text"]) for x in texts)
    digest = hashlib.sha256("\x1f".join(x["text"] for x in texts).encode()).hexdigest()
    if not tenant_id:
        return
    try:
        from api.utils.llm_logger import log_llm_call

        # the prompt is replaced by counts and a digest: text is never written to the audit log
        log_llm_call(tenant_id, "attr_extract", f"attr_extract: {len(texts)} texts, {chars} characters, sha256 {digest}",
                     model or "", 0, int((time.time() - started) * 1000), ok)
    except Exception:  # noqa: BLE001
        logger.warning("attribute extraction audit row not written")


def spans(texts: list[dict], targets: list[dict], tenant_id: str | None = None) -> list[list[dict]]:
    """Per text, ``[{target, start, end}]``. A text is ``{"text", "field"?}``; ``field`` is ``"TABLE.FIELD"`` and a
    sensitive source is never sent. Only target, start and end are read from the model's answer: a ``value`` key is
    ignored. Any failure gives empty lists and the caller carries on with stages 1 and 2."""
    from checks.profiling import is_sensitive

    out: list[list[dict]] = [[] for _ in texts]
    t = target()
    if t is None or not targets:
        return out
    ids = {x["id"] for x in targets}
    send = [i for i, x in enumerate(texts)
            if x.get("text") and not (x.get("field") and is_sensitive(*x["field"].split(".", 1)))]
    from llm.provider import invoke_gated

    try:
        llm = _client(t)
    except Exception as e:  # noqa: BLE001 - NotOnPremises included
        logger.warning("attribute model not used: %s", type(e).__name__)
        return out
    for lo in range(0, len(send), BATCH):
        idx = send[lo:lo + BATCH]
        batch = [texts[i] for i in idx]
        started, ok = time.time(), True
        try:
            # the gate (llm/gate.py) lets record text through for this on-premises client only
            raw = invoke_gated(llm, _prompt(batch, targets), records_on_premises=True)
            for it in _items(raw):
                i, tg, a, b = it.get("i"), it.get("target"), it.get("start"), it.get("end")
                if (isinstance(i, int) and 0 <= i < len(batch) and tg in ids
                        and isinstance(a, int) and isinstance(b, int) and 0 <= a < b <= len(batch[i]["text"])):
                    out[idx[i]].append({"target": tg, "start": a, "end": b})
        except Exception as e:  # noqa: BLE001
            ok = False
            logger.warning("attribute model batch failed: %s", type(e).__name__)
        _audit(tenant_id, batch, t["model"], started, ok)
    return out
