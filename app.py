#!/usr/bin/env python3
"""VPN Gate list relay: fetches only the official VPN Gate page and returns JSON."""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, make_response, request

app = Flask(__name__)
SOURCE_URL = "https://www.vpngate.net/cn/"
CACHE_SECONDS = max(30, int(os.environ.get("CACHE_SECONDS", "300")))
FALLBACK_FILE = Path(__file__).with_name("servers.json")
_lock = threading.Lock()
_cached_payload: dict | None = None
_cached_at = 0.0
_last_good_at: str | None = None


def _text(fragment: str) -> str:
    value = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def _fetch_page() -> str:
    req = urllib.request.Request(
        SOURCE_URL,
        headers={"User-Agent": "Mozilla/5.0 (compatible; VpnGateListRelay/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        raw = response.read(4_000_000)
        charset = response.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def _parse_servers(page: str) -> list[dict]:
    tables = re.finditer(
        r"<table\b[^>]*\bid\s*=\s*['\"]vg_hosts_table_id['\"][^>]*>(.*?)</table>",
        page, re.I | re.S,
    )
    table = None
    for match in tables:
        body = match.group(1)
        if re.search(r"国家\s*/\s*地区", body) and re.search(r"L2TP/IPsec", body, re.I):
            table = body
            break
    if table is None:
        raise RuntimeError("Official VPN Gate table not found")

    servers: list[dict] = []
    for row in re.finditer(r"<tr\b[^>]*>(.*?)</tr>", table, re.I | re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row.group(1), re.I | re.S)
        if len(cells) < 8 or not re.search(r"yes_33\.png", cells[5], re.I):
            continue
        ip_match = re.search(r"(?<!\d)(?:\d{1,3}\.){3}\d{1,3}(?!\d)", _text(cells[1]))
        if not ip_match:
            continue
        quality = _text(cells[3])
        sessions_text = _text(cells[2])
        ping_match = re.search(r"Ping\s*:\s*(\d+)\s*ms", quality, re.I)
        speed_match = re.search(r"([\d,.]+)\s*Mbps", quality, re.I)
        sessions_match = re.search(r"(\d+)\s*会话", sessions_text)
        uptime_match = re.search(r"(\d+)\s*天", sessions_text)
        try:
            speed = float(speed_match.group(1).replace(",", "")) if speed_match else 0.0
        except ValueError:
            speed = 0.0
        servers.append({
            "country": _text(cells[0]),
            "ip": ip_match.group(0),
            "ping": int(ping_match.group(1)) if ping_match else 0,
            "speed": speed,
            "sessions": int(sessions_match.group(1)) if sessions_match else 0,
            "uptimeDays": int(uptime_match.group(1)) if uptime_match else None,
            "sourceRank": len(servers) + 1,
            "l2tpIpsec": True,
        })

    if not servers:
        raise RuntimeError("No VPN Gate L2TP/IPsec servers parsed")
    # Pick the 15 highest-throughput eligible relays; preserve source order for ties.
    servers.sort(key=lambda server: (-server["speed"], server["sourceRank"]))
    return servers[:15]


def _fallback() -> dict:
    try:
        obj = json.loads(FALLBACK_FILE.read_text(encoding="utf-8"))
        servers = obj.get("servers", [])
        if servers:
            servers = sorted(servers, key=lambda server: (-float(server.get("speed", 0) or 0), int(server.get("sourceRank", 0) or 0)))[:15]
            return {
                "source": SOURCE_URL,
                "updatedAtUtc": obj.get("updatedAtUtc", ""),
                "sortOrder": obj.get("sortOrder", "speed-desc"),
                "servers": servers[:15],
                "sourceStatus": "stale-fallback",
            }
    except Exception:
        pass
    return {"source": SOURCE_URL, "updatedAtUtc": "", "servers": [], "sourceStatus": "unavailable"}


def _set_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.after_request
def add_headers(response):
    return _set_headers(response)


@app.route("/health", methods=["GET", "OPTIONS"])
def health():
    if request.method == "OPTIONS":
        return _set_headers(make_response("", 204))
    return jsonify({"ok": True, "service": "VPN Gate official-list relay"})


@app.route("/servers", methods=["GET", "OPTIONS"])
def servers():
    global _cached_payload, _cached_at, _last_good_at
    if request.method == "OPTIONS":
        return _set_headers(make_response("", 204))

    force = request.args.get("refresh", "").lower() in ("1", "true", "yes")
    now = time.monotonic()
    with _lock:
        if _cached_payload is not None and not force and now - _cached_at < CACHE_SECONDS:
            result = dict(_cached_payload)
            if result.get("sourceStatus") == "live":
                result["sourceStatus"] = "cached"
            return jsonify(result)

        # Limit forced refreshes to at most one every 30 seconds to avoid hammering the source.
        if force and _cached_payload is not None and now - _cached_at < 30:
            result = dict(_cached_payload)
            if result.get("sourceStatus") == "live":
                result["sourceStatus"] = "cached"
            return jsonify(result)

        try:
            fresh = {
                "source": SOURCE_URL,
                "updatedAtUtc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "sortOrder": "speed-desc",
                "servers": _parse_servers(_fetch_page()),
                "sourceStatus": "live",
            }
            _cached_payload = fresh
            _cached_at = time.monotonic()
            _last_good_at = fresh["updatedAtUtc"]
            return jsonify(fresh)
        except Exception as exc:
            _cached_at = time.monotonic()  # back off after source failures too
            if _cached_payload is not None:
                result = dict(_cached_payload)
                result["sourceStatus"] = "stale-cache"
                result["refreshError"] = str(exc)[:180]
                _cached_payload = result
                return jsonify(result)
            result = _fallback()
            if result["servers"]:
                result["refreshError"] = str(exc)[:180]
                _cached_payload = result
                return jsonify(result)
            return jsonify({"error": "VPN Gate source unavailable", "detail": str(exc)[:180]}), 502


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
