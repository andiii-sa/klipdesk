from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlencode

import httpx

from app import config
from app.models import AppSettings, OAuthConnectionStatus, OAuthProvider

SUPPORTED_PROVIDERS: tuple[OAuthProvider, ...] = ("youtube", "tiktok", "instagram", "facebook")
STATE_TTL_SECONDS = 600
_REFRESH_BUFFER_SECONDS = 120

_PROVIDER_CONFIG: dict[str, dict[str, Any]] = {
    "youtube": {
        "label": "YouTube",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "scopes": [
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.readonly",
        ],
        "scope_sep": " ",
    },
    "tiktok": {
        "label": "TikTok",
        "auth_url": "https://www.tiktok.com/v2/auth/authorize/",
        "token_url": "https://open.tiktokapis.com/v2/oauth/token/",
        "scopes": [
            "user.info.basic",
            "video.upload",
            "video.publish",
        ],
        "scope_sep": ",",
    },
    "instagram": {
        "label": "Instagram",
        "auth_url": "https://www.facebook.com/v21.0/dialog/oauth",
        "token_url": "https://graph.facebook.com/v21.0/oauth/access_token",
        "scopes": [
            "instagram_basic",
            "instagram_content_publish",
            "pages_show_list",
            "pages_read_engagement",
            "business_management",
        ],
        "scope_sep": ",",
    },
    "facebook": {
        "label": "Facebook",
        "auth_url": "https://www.facebook.com/v21.0/dialog/oauth",
        "token_url": "https://graph.facebook.com/v21.0/oauth/access_token",
        "scopes": [
            "pages_show_list",
            "pages_read_engagement",
            "pages_manage_posts",
            "business_management",
        ],
        "scope_sep": ",",
    },
}

_STATE_LOCK = threading.Lock()
_PENDING_STATES: dict[str, dict[str, Any]] = {}
_TOKEN_FILE_LOCK = threading.Lock()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now_iso() -> str:
    return _utc_now().isoformat()


def _validate_provider(provider: str) -> OAuthProvider:
    if provider not in _PROVIDER_CONFIG:
        raise ValueError(f"Provider OAuth tidak didukung: {provider}")
    return provider  # type: ignore[return-value]


def _get_client_credentials(provider: str, settings: AppSettings) -> tuple[str, str]:
    if provider == "youtube":
        return (settings.youtube_client_id or "").strip(), (settings.youtube_client_secret or "").strip()
    if provider == "tiktok":
        return (settings.tiktok_client_key or "").strip(), (settings.tiktok_client_secret or "").strip()
    if provider in ("instagram", "facebook"):
        return (settings.meta_app_id or "").strip(), (settings.meta_app_secret or "").strip()
    return "", ""


def has_client_config(provider: str, settings: AppSettings) -> bool:
    if provider not in _PROVIDER_CONFIG:
        return False
    client_id, client_secret = _get_client_credentials(provider, settings)
    return bool(client_id and client_secret)


def _purge_expired_states_locked(now_ts: Optional[float] = None) -> None:
    now = now_ts if now_ts is not None else time.time()
    expired = [k for k, v in _PENDING_STATES.items() if float(v.get("expires_at", 0.0)) <= now]
    for k in expired:
        _PENDING_STATES.pop(k, None)


def _generate_pkce_pair(use_hex: bool = False) -> tuple[str, str]:
    code_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    if use_hex:
        code_challenge = digest.hex()
    else:
        code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return code_verifier, code_challenge


def _read_tokens_file() -> dict[str, dict[str, Any]]:
    path = Path(config.OAUTH_TOKENS_PATH)
    with _TOKEN_FILE_LOCK:
        if not path.is_file():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except Exception:
            return {}
    return {}


def _write_tokens_file(data: dict[str, dict[str, Any]]) -> None:
    path = Path(config.OAUTH_TOKENS_PATH)
    with _TOKEN_FILE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(path)
        os.chmod(path, 0o600)


def _parse_scopes(raw_scope: Any, default_scopes: list[str]) -> list[str]:
    if isinstance(raw_scope, list):
        cleaned = [str(s).strip() for s in raw_scope if str(s).strip()]
        return cleaned or list(default_scopes)
    if isinstance(raw_scope, str) and raw_scope.strip():
        normalized = raw_scope.replace(",", " ")
        cleaned = [s.strip() for s in normalized.split() if s.strip()]
        return cleaned or list(default_scopes)
    return list(default_scopes)


def _compute_expires_at(expires_in: Any) -> Optional[str]:
    if expires_in is None:
        return None
    try:
        seconds = int(float(expires_in))
        if seconds <= 0:
            return None
        return (_utc_now() + timedelta(seconds=seconds)).isoformat()
    except (TypeError, ValueError):
        return None


def _parse_iso_dt(value: Optional[str]) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def create_auth_url(provider: str, settings: AppSettings, redirect_uri: str) -> dict[str, str]:
    prov = _validate_provider(provider)
    cfg = _PROVIDER_CONFIG[prov]
    if not has_client_config(prov, settings):
        raise ValueError(
            f"Isi Client ID dan Client Secret {cfg['label']} di Settings terlebih dahulu sebelum login 1-klik."
        )

    client_id, _ = _get_client_credentials(prov, settings)
    state = f"fb_{secrets.token_urlsafe(24)}" if prov == "facebook" else secrets.token_urlsafe(24)
    code_verifier, code_challenge = _generate_pkce_pair(use_hex=(prov == "tiktok"))
    scope_str = cfg["scope_sep"].join(cfg["scopes"])

    if prov == "youtube":
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope_str,
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    elif prov == "tiktok":
        params = {
            "client_key": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope_str,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    else:  # instagram & facebook (Meta Graph Login v21 uses client_secret + state without manual PKCE)
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scope_str,
            "state": state,
            "auth_type": "rerequest",
        }

    now_ts = time.time()
    with _STATE_LOCK:
        _purge_expired_states_locked(now_ts)
        _PENDING_STATES[state] = {
            "provider": prov,
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "created_at": now_ts,
            "expires_at": now_ts + STATE_TTL_SECONDS,
        }

    query_safe = "," if prov == "tiktok" else ""
    auth_url = f"{cfg['auth_url']}?{urlencode(params, safe=query_safe, quote_via=quote)}"
    return {
        "auth_url": auth_url,
        "state": state,
        "redirect_uri": redirect_uri,
    }


async def _fetch_account_name(
    client: httpx.AsyncClient,
    provider: OAuthProvider,
    access_token: str,
) -> str:
    try:
        if provider == "youtube":
            resp = await client.get(
                "https://www.googleapis.com/youtube/v3/channels",
                params={"part": "snippet", "mine": "true"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code < 400:
                items = resp.json().get("items") or []
                if items and isinstance(items[0], dict):
                    title = str((items[0].get("snippet") or {}).get("title") or "").strip()
                    if title:
                        return title
        elif provider == "tiktok":
            resp = await client.get(
                "https://open.tiktokapis.com/v2/user/info/",
                params={"fields": "display_name,username"},
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code < 400:
                user = ((resp.json().get("data") or {}).get("user") or {})
                name = str(user.get("display_name") or user.get("username") or "").strip()
                if name:
                    return name
        elif provider == "instagram":
            resp = await client.get(
                "https://graph.facebook.com/v21.0/me",
                params={"fields": "id,name", "access_token": access_token},
            )
            if resp.status_code < 400:
                name = str(resp.json().get("name") or "").strip()
                if name:
                    return name
        elif provider == "facebook":
            pages_resp = await client.get(
                "https://graph.facebook.com/v21.0/me/accounts",
                params={"fields": "id,name", "access_token": access_token},
            )
            if pages_resp.status_code < 400:
                pages = pages_resp.json().get("data") or []
                for page in pages:
                    if isinstance(page, dict):
                        page_name = str(page.get("name") or "").strip()
                        if page_name:
                            return page_name
            me_resp = await client.get(
                "https://graph.facebook.com/v21.0/me",
                params={"fields": "id,name", "access_token": access_token},
            )
            if me_resp.status_code < 400:
                name = str(me_resp.json().get("name") or "").strip()
                if name:
                    return name
    except Exception:
        return ""
    return ""


async def exchange_code_for_token(
    provider: str,
    code: str,
    state: str,
    settings: AppSettings,
    redirect_uri: str,
) -> OAuthConnectionStatus:
    prov = _validate_provider(provider)
    cfg = _PROVIDER_CONFIG[prov]

    now_ts = time.time()
    with _STATE_LOCK:
        _purge_expired_states_locked(now_ts)
        state_entry = _PENDING_STATES.pop(state, None)

    if not state_entry or state_entry.get("provider") != prov:
        raise ValueError("Sesi login OAuth tidak valid atau kedaluwarsa.")

    if not has_client_config(prov, settings):
        raise ValueError(
            f"Isi Client ID dan Client Secret {cfg['label']} di Settings terlebih dahulu sebelum login 1-klik."
        )

    code_clean = (code or "").strip()
    if not code_clean:
        raise ValueError("Kode otorisasi OAuth kosong.")

    client_id, client_secret = _get_client_credentials(prov, settings)
    code_verifier = str(state_entry.get("code_verifier") or "")
    effective_redirect = str(state_entry.get("redirect_uri") or "") or redirect_uri

    async with httpx.AsyncClient(timeout=20.0) as client:
        if prov == "youtube":
            resp = await client.post(
                cfg["token_url"],
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code_clean,
                    "code_verifier": code_verifier,
                    "grant_type": "authorization_code",
                    "redirect_uri": effective_redirect,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        elif prov == "tiktok":
            resp = await client.post(
                cfg["token_url"],
                data={
                    "client_key": client_id,
                    "client_secret": client_secret,
                    "code": code_clean,
                    "code_verifier": code_verifier,
                    "grant_type": "authorization_code",
                    "redirect_uri": effective_redirect,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        else:  # instagram & facebook (Meta Graph v21)
            resp = await client.post(
                cfg["token_url"],
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code_clean,
                    "redirect_uri": effective_redirect,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )

        if resp.status_code >= 400:
            raise RuntimeError(
                f"Penukaran token OAuth {cfg['label']} gagal ({resp.status_code}): {resp.text[:300]}"
            )

        payload = resp.json()
        if isinstance(payload, dict) and isinstance(payload.get("data"), dict) and "access_token" not in payload:
            token_data = payload["data"]
        else:
            token_data = payload if isinstance(payload, dict) else {}

        access_token = str(token_data.get("access_token") or "").strip()
        if not access_token:
            err_desc = token_data.get("error_description") or token_data.get("error") or str(payload)[:200]
            raise RuntimeError(f"Token akses {cfg['label']} tidak diterima: {err_desc}")

        refresh_token = str(token_data.get("refresh_token") or "").strip()
        expires_at = _compute_expires_at(token_data.get("expires_in"))
        scopes = _parse_scopes(token_data.get("scope"), cfg["scopes"])
        account_name = await _fetch_account_name(client, prov, access_token)

    stored = _read_tokens_file()
    existing_refresh = str((stored.get(prov) or {}).get("refresh_token") or "").strip()
    stored[prov] = {
        "access_token": access_token,
        "refresh_token": refresh_token or existing_refresh,
        "expires_at": expires_at,
        "account_name": account_name,
        "scopes": scopes,
        "updated_at": _utc_now_iso(),
    }
    _write_tokens_file(stored)

    return OAuthConnectionStatus(
        provider=prov,
        connected=True,
        account_name=account_name,
        expires_at=expires_at,
        has_client_config=has_client_config(prov, settings),
        scopes=scopes,
    )


async def _refresh_access_token(
    provider: OAuthProvider,
    refresh_token: str,
    settings: AppSettings,
) -> Optional[dict[str, Any]]:
    if provider not in ("youtube", "tiktok"):
        return None
    if not refresh_token or not has_client_config(provider, settings):
        return None

    cfg = _PROVIDER_CONFIG[provider]
    client_id, client_secret = _get_client_credentials(provider, settings)
    form_data = (
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        if provider == "youtube"
        else {
            "client_key": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    )

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                cfg["token_url"],
                data=form_data,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if resp.status_code >= 400:
                return None
            payload = resp.json()
            if isinstance(payload, dict) and isinstance(payload.get("data"), dict) and "access_token" not in payload:
                token_data = payload["data"]
            else:
                token_data = payload if isinstance(payload, dict) else {}
            new_access = str(token_data.get("access_token") or "").strip()
            if not new_access:
                return None
            return {
                "access_token": new_access,
                "refresh_token": str(token_data.get("refresh_token") or "").strip() or refresh_token,
                "expires_at": _compute_expires_at(token_data.get("expires_in")),
                "scope": token_data.get("scope"),
            }
    except Exception:
        return None


async def get_valid_access_token(provider: str, settings: AppSettings) -> Optional[str]:
    if provider not in _PROVIDER_CONFIG:
        return None
    prov: OAuthProvider = provider  # type: ignore[assignment]
    stored = _read_tokens_file()
    entry = stored.get(prov)
    if not isinstance(entry, dict):
        return None

    access_token = str(entry.get("access_token") or "").strip()
    if not access_token:
        return None

    expires_dt = _parse_iso_dt(entry.get("expires_at"))
    now = _utc_now()
    needs_refresh = expires_dt is not None and expires_dt <= (now + timedelta(seconds=_REFRESH_BUFFER_SECONDS))
    is_expired = expires_dt is not None and expires_dt <= now

    if needs_refresh:
        refresh_token = str(entry.get("refresh_token") or "").strip()
        refreshed = await _refresh_access_token(prov, refresh_token, settings)
        if refreshed and refreshed.get("access_token"):
            cfg = _PROVIDER_CONFIG[prov]
            entry["access_token"] = refreshed["access_token"]
            entry["refresh_token"] = refreshed["refresh_token"]
            if refreshed.get("expires_at") is not None:
                entry["expires_at"] = refreshed["expires_at"]
            if refreshed.get("scope"):
                entry["scopes"] = _parse_scopes(refreshed["scope"], cfg["scopes"])
            entry["updated_at"] = _utc_now_iso()
            stored[prov] = entry
            _write_tokens_file(stored)
            return str(entry["access_token"])
        if is_expired:
            return None

    return access_token


def get_oauth_statuses(settings: AppSettings) -> list[OAuthConnectionStatus]:
    stored = _read_tokens_file()
    statuses: list[OAuthConnectionStatus] = []
    for prov in SUPPORTED_PROVIDERS:
        entry = stored.get(prov) if isinstance(stored.get(prov), dict) else {}
        connected = bool(str(entry.get("access_token") or "").strip())
        statuses.append(
            OAuthConnectionStatus(
                provider=prov,
                connected=connected,
                account_name=str(entry.get("account_name") or "") if connected else "",
                expires_at=entry.get("expires_at") if connected else None,
                has_client_config=has_client_config(prov, settings),
                scopes=list(entry.get("scopes") or []) if connected else [],
            )
        )
    return statuses


def disconnect_provider(provider: str) -> bool:
    prov = _validate_provider(provider)
    stored = _read_tokens_file()
    if prov not in stored:
        return False
    stored.pop(prov, None)
    _write_tokens_file(stored)
    return True
