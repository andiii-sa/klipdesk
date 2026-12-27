from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import ImageFont

from app import config
from app.services import oauth
from conftest import write_synthetic_mp4


def _find_system_ttf() -> Path:
    """Locate a valid local TrueType (.ttf) font readable by Pillow."""
    candidates = [
        Path("/System/Library/Fonts/Supplemental/Andale Mono.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/System/Library/Fonts/Supplemental/Courier New.ttf"),
        Path("/Library/Fonts/Arial Unicode.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    ]
    for path in candidates:
        if path.is_file():
            try:
                ImageFont.truetype(str(path), 24)
                return path
            except Exception:
                continue

    for root in (Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path("/usr/share/fonts")):
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.ttf")):
            try:
                ImageFont.truetype(str(path), 24)
                return path
            except Exception:
                continue

    raise RuntimeError("No valid system .ttf font found for testing.")


def test_custom_fonts_upload_list_serve_delete_and_validation(
    client: TestClient,
    isolated_env: dict[str, Path],
) -> None:
    font_path = _find_system_ttf()
    font_bytes = font_path.read_bytes()

    # Upload valid .ttf font
    r_upload = client.post(
        "/api/fonts/upload",
        files={"file": ("BrandDisplay-Bold.ttf", font_bytes, "font/ttf")},
    )
    assert r_upload.status_code == 200
    uploaded = r_upload.json()
    filename = uploaded["filename"]
    assert filename.endswith(".ttf")
    assert uploaded["display_name"]
    assert uploaded["size_bytes"] == len(font_bytes)
    assert (isolated_env["fonts_dir"] / filename).is_file()

    # Appears in GET /api/fonts
    r_list = client.get("/api/fonts")
    assert r_list.status_code == 200
    listed = r_list.json()
    assert any(item["filename"] == filename and item["size_bytes"] == len(font_bytes) for item in listed)

    # Served cleanly via GET /api/fonts/{filename}
    r_serve = client.get(f"/api/fonts/{filename}")
    assert r_serve.status_code == 200
    assert r_serve.content == font_bytes

    # Delete font via DELETE /api/fonts/{filename}
    r_delete = client.delete(f"/api/fonts/{filename}")
    assert r_delete.status_code == 200
    assert r_delete.json()["deleted"] is True
    assert not (isolated_env["fonts_dir"] / filename).exists()
    assert client.get(f"/api/fonts/{filename}").status_code == 404

    # Reject corrupt .ttf file (random non-font bytes)
    r_corrupt = client.post(
        "/api/fonts/upload",
        files={"file": ("broken_font.ttf", b"\x00\xde\xad\xbe\xefnot-a-valid-ttf-font", "font/ttf")},
    )
    assert r_corrupt.status_code == 400
    assert list(isolated_env["fonts_dir"].iterdir()) == []

    # Reject forbidden extensions (.exe and .sh)
    for bad_name, bad_bytes in (
        ("payload.exe", b"MZ\x90\x00\x03\x00\x00\x00"),
        ("script.sh", b"#!/bin/sh\necho hi\n"),
    ):
        r_bad_ext = client.post(
            "/api/fonts/upload",
            files={"file": (bad_name, bad_bytes, "application/octet-stream")},
        )
        assert r_bad_ext.status_code == 400

    # Reject path traversal (raw and URL-encoded)
    r_trav_raw = client.get("/api/fonts/../../etc/passwd")
    assert r_trav_raw.status_code in (400, 404)
    r_trav_enc = client.get("/api/fonts/..%2F..%2Fetc%2Fpasswd")
    assert r_trav_enc.status_code in (400, 404)


def test_bumpers_upload_list_serve_delete_and_validation(
    client: TestClient,
    isolated_env: dict[str, Path],
    tmp_path: Path,
) -> None:
    bumper_src = write_synthetic_mp4(tmp_path / "intro_bumper_05s.mp4", duration_sec=0.5)
    bumper_bytes = bumper_src.read_bytes()

    # Upload synthetic 0.5s MP4 bumper
    r_upload = client.post(
        "/api/bumpers/upload",
        files={"file": ("Intro Brand 05s.mp4", bumper_bytes, "video/mp4")},
    )
    assert r_upload.status_code == 200
    uploaded = r_upload.json()
    filename = uploaded["filename"]
    assert filename.endswith(".mp4")
    assert uploaded["width"] == 160
    assert uploaded["height"] == 90
    assert 0.2 <= uploaded["duration"] <= 1.2
    assert uploaded["size_bytes"] == len(bumper_bytes)
    assert (isolated_env["bumpers_dir"] / filename).is_file()

    # Appears in GET /api/bumpers
    r_list = client.get("/api/bumpers")
    assert r_list.status_code == 200
    listed = r_list.json()
    matched = [item for item in listed if item["filename"] == filename]
    assert len(matched) == 1
    assert matched[0]["width"] == 160
    assert matched[0]["height"] == 90
    assert matched[0]["duration"] > 0

    # Served cleanly via GET /api/bumpers/{filename}
    r_serve = client.get(f"/api/bumpers/{filename}")
    assert r_serve.status_code == 200
    assert r_serve.content == bumper_bytes

    # Delete bumper via DELETE /api/bumpers/{filename}
    r_delete = client.delete(f"/api/bumpers/{filename}")
    assert r_delete.status_code == 200
    assert r_delete.json()["deleted"] is True
    assert not (isolated_env["bumpers_dir"] / filename).exists()
    assert client.get(f"/api/bumpers/{filename}").status_code == 404

    # Reject non-video bytes with .mp4 extension
    r_fake_mp4 = client.post(
        "/api/bumpers/upload",
        files={"file": ("fake_video.mp4", b"this is plain text not an mp4 container", "video/mp4")},
    )
    assert r_fake_mp4.status_code == 400
    assert list(isolated_env["bumpers_dir"].iterdir()) == []

    # Reject path traversal (raw and URL-encoded)
    r_trav_raw = client.get("/api/bumpers/../../etc/passwd")
    assert r_trav_raw.status_code in (400, 404)
    r_trav_enc = client.get("/api/bumpers/..%2F..%2Fetc%2Fpasswd")
    assert r_trav_enc.status_code in (400, 404)


def test_brand_kit_persists_custom_font_and_bumpers(client: TestClient) -> None:
    payload = {
        "name": "KlipDesk Studio Brand",
        "aspect_ratio": "9:16",
        "custom_font_filename": "BrandDisplay-Bold.ttf",
        "intro_bumper_filename": "intro_brand.mp4",
        "outro_bumper_filename": "outro_cta.mp4",
    }
    r_create = client.post("/api/brand-kits", json=payload)
    assert r_create.status_code == 200
    created = r_create.json()
    assert created["custom_font_filename"] == "BrandDisplay-Bold.ttf"
    assert created["intro_bumper_filename"] == "intro_brand.mp4"
    assert created["outro_bumper_filename"] == "outro_cta.mp4"

    r_list = client.get("/api/brand-kits")
    assert r_list.status_code == 200
    kits = r_list.json()
    matched = [kit for kit in kits if kit["id"] == created["id"]]
    assert len(matched) == 1
    assert matched[0]["custom_font_filename"] == "BrandDisplay-Bold.ttf"
    assert matched[0]["intro_bumper_filename"] == "intro_brand.mp4"
    assert matched[0]["outro_bumper_filename"] == "outro_cta.mp4"


def test_oauth_one_click_pkce_flow_masking_xss_and_disconnect(
    client: TestClient,
    isolated_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Initial status: 3 providers all disconnected
    r_status0 = client.get("/api/oauth/status")
    assert r_status0.status_code == 200
    statuses0 = r_status0.json()
    assert [s["provider"] for s in statuses0] == ["youtube", "tiktok", "instagram"]
    for item in statuses0:
        assert item["connected"] is False
        assert item["has_client_config"] is False

    # Starting YouTube OAuth before configuring Client ID/Secret -> 400 in Indonesian
    r_start_unconfigured = client.post("/api/oauth/youtube/start")
    assert r_start_unconfigured.status_code == 400
    err_detail = r_start_unconfigured.json()["detail"]
    assert "Client ID" in err_detail
    assert "Settings" in err_detail

    # Configure YouTube OAuth client credentials via PUT /api/settings
    r_put = client.put(
        "/api/settings",
        json={
            "youtube_client_id": "yt-client-id-12345.apps.googleusercontent.com",
            "youtube_client_secret": "GOCSPX-super-secret-value-999",
        },
    )
    assert r_put.status_code == 200
    put_body = r_put.json()
    assert put_body["youtube_client_id"] == "yt-client-id-12345.apps.googleusercontent.com"
    assert put_body["youtube_client_secret"] == ""
    assert put_body["has_youtube_client_secret"] is True

    # GET /api/settings masks secret to empty string while keeping has_youtube_client_secret True
    r_get = client.get("/api/settings")
    assert r_get.status_code == 200
    get_body = r_get.json()
    assert get_body["youtube_client_secret"] == ""
    assert get_body["has_youtube_client_secret"] is True

    # Sending empty secret back from UI preserves stored secret on disk
    r_put_keep = client.put(
        "/api/settings",
        json={"youtube_client_secret": "", "whisper_model": "base"},
    )
    assert r_put_keep.status_code == 200
    assert r_put_keep.json()["has_youtube_client_secret"] is True
    assert config.load_settings().youtube_client_secret == "GOCSPX-super-secret-value-999"

    # Start YouTube OAuth -> 200 with S256 PKCE & state
    r_start = client.post("/api/oauth/youtube/start")
    assert r_start.status_code == 200
    start_body = r_start.json()
    state = start_body["state"]
    auth_url = start_body["auth_url"]
    assert state
    assert "+" not in auth_url
    assert "%20" in auth_url
    parsed = urlparse(auth_url)
    query = parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert query["client_id"] == ["yt-client-id-12345.apps.googleusercontent.com"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["state"] == [state]
    assert query["code_challenge"] and len(query["code_challenge"][0]) >= 32

    # Verify stored PKCE verifier hashes to code_challenge
    with oauth._STATE_LOCK:
        pending_entry = dict(oauth._PENDING_STATES[state])
    expected_challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(pending_entry["code_verifier"].encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    assert query["code_challenge"][0] == expected_challenge

    # Invalid state on callback -> 400 safe HTML
    r_bad_state = client.get("/api/oauth/youtube/callback", params={"state": "invalid", "code": "abc"})
    assert r_bad_state.status_code == 400
    assert "text/html" in r_bad_state.headers.get("content-type", "")
    assert "tidak valid" in r_bad_state.text.lower()

    # XSS attempt via OAuth error_description must be HTML-escaped
    xss_payload = '<script>alert("xss")</script>'
    r_xss = client.get(
        "/api/oauth/youtube/callback",
        params={"error": "access_denied", "error_description": xss_payload},
    )
    assert r_xss.status_code == 400
    assert "<script>" not in r_xss.text
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in r_xss.text

    # Mock httpx.AsyncClient for token exchange + channel info fetch
    recorded_posts: list[dict[str, Any]] = []

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> dict[str, Any]:
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeAsyncClient:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def post(self, url: str, data: dict[str, Any] | None = None, headers: dict[str, Any] | None = None) -> _FakeResponse:
            recorded_posts.append({"url": url, "data": data or {}, "headers": headers or {}})
            return _FakeResponse(
                200,
                {
                    "access_token": "ya29.mock-access-token-123",
                    "refresh_token": "1//mock-refresh-token-456",
                    "expires_in": 3600,
                    "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
                },
            )

        async def get(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, Any] | None = None) -> _FakeResponse:
            assert "youtube/v3/channels" in url
            assert (headers or {}).get("Authorization") == "Bearer ya29.mock-access-token-123"
            return _FakeResponse(
                200,
                {
                    "items": [
                        {
                            "snippet": {
                                "title": "KlipDesk Creator Channel",
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    r_cb = client.get("/api/oauth/youtube/callback", params={"state": state, "code": "testcode"})
    assert r_cb.status_code == 200
    assert "text/html" in r_cb.headers.get("content-type", "")
    assert "YouTube Terhubung" in r_cb.text
    assert "KlipDesk Creator Channel" in r_cb.text

    # Token exchange posted PKCE code_verifier & credentials
    assert len(recorded_posts) == 1
    post_data = recorded_posts[0]["data"]
    assert post_data["code"] == "testcode"
    assert post_data["code_verifier"] == pending_entry["code_verifier"]
    assert post_data["client_id"] == "yt-client-id-12345.apps.googleusercontent.com"
    assert post_data["client_secret"] == "GOCSPX-super-secret-value-999"
    assert post_data["grant_type"] == "authorization_code"

    # Tokens saved strictly in isolated tmp_path
    assert isolated_env["oauth_tokens_path"].is_file()

    # Status now shows youtube connected=True
    r_status1 = client.get("/api/oauth/status")
    assert r_status1.status_code == 200
    by_provider1 = {s["provider"]: s for s in r_status1.json()}
    assert by_provider1["youtube"]["connected"] is True
    assert by_provider1["youtube"]["account_name"] == "KlipDesk Creator Channel"
    assert by_provider1["youtube"]["has_client_config"] is True
    assert by_provider1["tiktok"]["connected"] is False
    assert by_provider1["instagram"]["connected"] is False

    # Disconnect YouTube -> connected=False
    r_disc = client.post("/api/oauth/youtube/disconnect")
    assert r_disc.status_code == 200
    assert r_disc.json() == {"disconnected": True, "provider": "youtube"}

    r_status2 = client.get("/api/oauth/status")
    assert r_status2.status_code == 200
    by_provider2 = {s["provider"]: s for s in r_status2.json()}
    assert by_provider2["youtube"]["connected"] is False
    assert by_provider2["youtube"]["account_name"] == ""
