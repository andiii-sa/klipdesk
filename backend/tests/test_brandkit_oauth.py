from __future__ import annotations

import asyncio
import base64
import hashlib
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import ImageFont

from app import config, store
from app.models import AppSettings, Project
from app.services import oauth, publisher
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
    # Initial status: 4 providers all disconnected
    r_status0 = client.get("/api/oauth/status")
    assert r_status0.status_code == 200
    statuses0 = r_status0.json()
    assert [s["provider"] for s in statuses0] == ["youtube", "tiktok", "instagram", "facebook"]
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
    assert by_provider1["facebook"]["connected"] is False

    # Disconnect YouTube -> connected=False
    r_disc = client.post("/api/oauth/youtube/disconnect")
    assert r_disc.status_code == 200
    assert r_disc.json() == {"disconnected": True, "provider": "youtube"}

    r_status2 = client.get("/api/oauth/status")
    assert r_status2.status_code == 200
    by_provider2 = {s["provider"]: s for s in r_status2.json()}
    assert by_provider2["youtube"]["connected"] is False
    assert by_provider2["youtube"]["account_name"] == ""


def test_tiktok_creator_info_disconnected_connected_and_error_fallback(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Disconnected TikTok account
    r_disc = client.get("/api/oauth/tiktok/creator-info")
    assert r_disc.status_code == 200
    body_disc = r_disc.json()
    assert body_disc["connected"] is False
    assert body_disc["error"] == "Akun TikTok belum terhubung."
    assert body_disc["privacy_level_options"] == []

    # Persist a mock TikTok OAuth token in isolated oauth_tokens.json
    oauth._write_tokens_file(
        {
            "tiktok": {
                "access_token": "tt-mock-access-token-xyz",
                "refresh_token": "tt-mock-refresh",
                "expires_at": None,
                "account_name": "KlipDesk Studio ID",
                "scopes": ["user.info.basic", "video.upload", "video.publish"],
            }
        }
    )

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> dict[str, Any]:
            return self._payload

    # 2. Connected & TikTok creator_info/query succeeds
    captured: list[dict[str, Any]] = []

    class _FakeSuccessClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeSuccessClient:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def post(self, url: str, headers: dict[str, Any] | None = None, **kwargs: Any) -> _FakeResponse:
            captured.append({"url": url, "headers": headers or {}})
            return _FakeResponse(
                200,
                {
                    "data": {
                        "creator_username": "klipdesk_official",
                        "creator_nickname": "KlipDesk Official",
                        "creator_avatar_url": "https://cdn.example.com/avatar.jpg",
                        "privacy_level_options": [
                            "PUBLIC_TO_EVERYONE",
                            "MUTUAL_FOLLOW_FRIENDS",
                            "SELF_ONLY",
                        ],
                        "comment_disabled": False,
                        "duet_disabled": True,
                        "stitch_disabled": False,
                        "max_video_post_duration_sec": 300,
                    },
                    "error": {"code": "ok", "message": ""},
                },
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeSuccessClient)
    r_ok = client.get("/api/oauth/tiktok/creator-info")
    assert r_ok.status_code == 200
    body_ok = r_ok.json()
    assert body_ok["connected"] is True
    assert body_ok["creator_username"] == "klipdesk_official"
    assert body_ok["creator_nickname"] == "KlipDesk Official"
    assert body_ok["creator_avatar_url"] == "https://cdn.example.com/avatar.jpg"
    assert body_ok["privacy_level_options"] == [
        "PUBLIC_TO_EVERYONE",
        "MUTUAL_FOLLOW_FRIENDS",
        "SELF_ONLY",
    ]
    assert body_ok["comment_disabled"] is False
    assert body_ok["duet_disabled"] is True
    assert body_ok["stitch_disabled"] is False
    assert body_ok["max_video_post_duration_sec"] == 300
    assert body_ok["error"] is None
    assert len(captured) == 1
    assert captured[0]["url"] == "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
    assert captured[0]["headers"].get("Authorization") == "Bearer tt-mock-access-token-xyz"

    # 3. Connected but TikTok API returns non-fatal error -> fallback options & nickname
    class _FakeErrorClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeErrorClient:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def post(self, url: str, headers: dict[str, Any] | None = None, **kwargs: Any) -> _FakeResponse:
            return _FakeResponse(
                403,
                {"error": {"code": "scope_not_authorized", "message": "Missing video.publish scope"}},
            )

    monkeypatch.setattr(httpx, "AsyncClient", _FakeErrorClient)
    r_err = client.get("/api/oauth/tiktok/creator-info")
    assert r_err.status_code == 200
    body_err = r_err.json()
    assert body_err["connected"] is True
    assert body_err["creator_nickname"] == "KlipDesk Studio ID"
    assert body_err["privacy_level_options"] == ["SELF_ONLY", "INBOX_DRAFT"]
    assert body_err["error"]


def test_calendar_tiktok_privacy_controls_and_live_status_fetch(
    client: TestClient,
    sample_project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clip_id = sample_project.clips[0].id

    # 1. Create post with omitted TikTok fields -> safe TikTok Sharing Guidelines defaults (all False, SELF_ONLY)
    r_default = client.post(
        "/api/calendar",
        json={
            "project_id": sample_project.id,
            "clip_id": clip_id,
            "platform": "tiktok",
            "scheduled_at": "2027-01-10T10:00:00Z",
        },
    )
    assert r_default.status_code == 200
    default_post = r_default.json()
    assert default_post["tiktok_privacy_level"] == "SELF_ONLY"
    assert default_post["tiktok_allow_comment"] is False
    assert default_post["tiktok_allow_duet"] is False
    assert default_post["tiktok_allow_stitch"] is False
    assert default_post["tiktok_music_consent"] is False
    assert default_post["tiktok_publish_id"] is None
    assert default_post["tiktok_publish_status"] is None

    # 2. Create post with explicit TikTok Direct Post controls
    r_create = client.post(
        "/api/calendar",
        json={
            "project_id": sample_project.id,
            "clip_id": clip_id,
            "platform": "tiktok",
            "scheduled_at": "2027-01-12T14:30:00Z",
            "title": "Demo Audit TikTok Direct Post",
            "caption": "Konten bisnis harian",
            "hashtags": ["#bisnis", "#klipdesk"],
            "tiktok_privacy_level": "PUBLIC_TO_EVERYONE",
            "tiktok_allow_comment": True,
            "tiktok_allow_duet": False,
            "tiktok_allow_stitch": True,
            "tiktok_music_consent": True,
        },
    )
    assert r_create.status_code == 200
    created = r_create.json()
    post_id = created["id"]
    assert created["tiktok_privacy_level"] == "PUBLIC_TO_EVERYONE"
    assert created["tiktok_allow_comment"] is True
    assert created["tiktok_allow_duet"] is False
    assert created["tiktok_allow_stitch"] is True
    assert created["tiktok_music_consent"] is True

    # 3. PATCH TikTok privacy & interaction toggles (both True->False and False->True)
    r_patch = client.patch(
        f"/api/calendar/{post_id}",
        json={
            "tiktok_privacy_level": "INBOX_DRAFT",
            "tiktok_allow_comment": False,
            "tiktok_allow_duet": True,
            "tiktok_allow_stitch": False,
            "tiktok_music_consent": True,
        },
    )
    assert r_patch.status_code == 200
    patched = r_patch.json()
    assert patched["tiktok_privacy_level"] == "INBOX_DRAFT"
    assert patched["tiktok_allow_comment"] is False
    assert patched["tiktok_allow_duet"] is True
    assert patched["tiktok_allow_stitch"] is False
    assert patched["tiktok_music_consent"] is True

    # Persisted on GET /api/calendar
    r_list = client.get("/api/calendar")
    assert r_list.status_code == 200
    matched = [p for p in r_list.json() if p["id"] == post_id]
    assert len(matched) == 1
    assert matched[0]["tiktok_privacy_level"] == "INBOX_DRAFT"
    assert matched[0]["tiktok_allow_duet"] is True
    assert matched[0]["tiktok_allow_comment"] is False

    # 4. POST /api/calendar/{id}/tiktok-status -> 404 for unknown ID, 400 when not yet published
    assert client.post("/api/calendar/nonexistent999/tiktok-status").status_code == 404
    r_no_pub = client.post(f"/api/calendar/{post_id}/tiktok-status")
    assert r_no_pub.status_code == 400

    # Assign tiktok_publish_id directly in store and mock fetch_tiktok_publish_status
    stored_post = store.get_scheduled_post(post_id)
    assert stored_post is not None
    stored_post.tiktok_publish_id = "v_pub_file~v2-123456789"
    stored_post.tiktok_publish_status = "PROCESSING_UPLOAD"
    store.save_scheduled_post(stored_post)

    async def _mock_fetch_status(publish_id: str, settings: AppSettings) -> dict[str, Any]:
        assert publish_id == "v_pub_file~v2-123456789"
        return {
            "publish_id": publish_id,
            "status": "PUBLISH_COMPLETE",
            "fail_reason": None,
            "publicly_available_post_id": ["7412345678901234567"],
        }

    monkeypatch.setattr(publisher, "fetch_tiktok_publish_status", _mock_fetch_status)

    r_status = client.post(f"/api/calendar/{post_id}/tiktok-status")
    assert r_status.status_code == 200
    status_body = r_status.json()
    assert status_body["tiktok_status"]["publish_id"] == "v_pub_file~v2-123456789"
    assert status_body["tiktok_status"]["status"] == "PUBLISH_COMPLETE"
    assert status_body["tiktok_status"]["publicly_available_post_id"] == ["7412345678901234567"]
    assert status_body["post"]["id"] == post_id
    assert status_body["post"]["tiktok_publish_status"] == "PUBLISH_COMPLETE"

    # Verify DB persisted the refreshed status
    refreshed = store.get_scheduled_post(post_id)
    assert refreshed is not None
    assert refreshed.tiktok_publish_status == "PUBLISH_COMPLETE"


def test_tiktok_publish_respects_privacy_interaction_and_inbox_draft(
    isolated_env: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    oauth._write_tokens_file(
        {
            "tiktok": {
                "access_token": "tt-publish-token-abc",
                "refresh_token": "",
                "expires_at": None,
                "account_name": "KlipDesk Creator",
                "scopes": ["video.upload", "video.publish"],
            }
        }
    )
    video_path = write_synthetic_mp4(tmp_path / "tiktok_clip.mp4", duration_sec=0.5)

    recorded_posts: list[dict[str, Any]] = []

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> dict[str, Any]:
            return self._payload

    class _FakePublishClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakePublishClient:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def post(self, url: str, headers: dict[str, Any] | None = None, json: dict[str, Any] | None = None, **kwargs: Any) -> _FakeResponse:
            recorded_posts.append({"url": url, "headers": headers or {}, "json": json or {}})
            if url.endswith("/status/fetch/"):
                return _FakeResponse(
                    200,
                    {
                        "data": {
                            "status": "PUBLISH_COMPLETE",
                            "publicaly_available_post_id": ["79999999999"],
                        },
                        "error": {"code": "ok"},
                    },
                )
            return _FakeResponse(
                200,
                {
                    "data": {
                        "publish_id": "v_pub_file~direct_001",
                        "upload_url": "https://open-upload.tiktokapis.com/upload/mock",
                    },
                    "error": {"code": "ok"},
                },
            )

        async def put(self, url: str, headers: dict[str, Any] | None = None, content: bytes = b"") -> _FakeResponse:
            assert url == "https://open-upload.tiktokapis.com/upload/mock"
            assert len(content) > 0
            return _FakeResponse(201, {})

    monkeypatch.setattr(httpx, "AsyncClient", _FakePublishClient)

    # Case A: Direct Post with privacy & interaction controls
    direct_post = store.ScheduledPost(
        id="ttdirect01",
        project_id="proj1",
        clip_id="clip1",
        platform="tiktok",
        scheduled_at="2027-01-15T12:00:00Z",
        title="Direct Post Test",
        tiktok_privacy_level="FOLLOWER_OF_CREATOR",
        tiktok_allow_comment=True,
        tiktok_allow_duet=False,
        tiktok_allow_stitch=True,
        tiktok_music_consent=True,
    )
    res_direct = asyncio.run(
        publisher.publish_scheduled_post(direct_post, video_path, None, AppSettings())
    )
    assert res_direct.status == "published"
    assert res_direct.tiktok_publish_id == "v_pub_file~direct_001"
    assert res_direct.tiktok_publish_status == "PUBLISH_COMPLETE"
    assert "mode=direct" in (res_direct.publish_url or "")
    init_call = recorded_posts[0]
    assert init_call["url"] == "https://open.tiktokapis.com/v2/post/publish/video/init/"
    assert init_call["json"]["post_info"]["privacy_level"] == "FOLLOWER_OF_CREATOR"
    assert init_call["json"]["post_info"]["disable_comment"] is False
    assert init_call["json"]["post_info"]["disable_duet"] is True
    assert init_call["json"]["post_info"]["disable_stitch"] is False

    # Case B: INBOX_DRAFT bypasses direct init and calls inbox/video/init directly
    recorded_posts.clear()
    inbox_post = store.ScheduledPost(
        id="ttinbox01",
        project_id="proj1",
        clip_id="clip1",
        platform="tiktok",
        scheduled_at="2027-01-16T12:00:00Z",
        title="Inbox Draft Test",
        tiktok_privacy_level="INBOX_DRAFT",
    )
    res_inbox = asyncio.run(
        publisher.publish_scheduled_post(inbox_post, video_path, None, AppSettings())
    )
    assert res_inbox.status == "published"
    assert res_inbox.tiktok_publish_id == "v_pub_file~direct_001"
    assert res_inbox.tiktok_publish_status == "PUBLISH_COMPLETE"
    assert "mode=inbox" in (res_inbox.publish_url or "")
    assert recorded_posts[0]["url"] == "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
    assert "post_info" not in recorded_posts[0]["json"]


def test_facebook_oauth_start_state_prefix_and_callback_page_name(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Configure shared Meta App ID & Secret
    r_put = client.put(
        "/api/settings",
        json={
            "meta_app_id": "meta-app-id-888999",
            "meta_app_secret": "meta-app-secret-xyz",
        },
    )
    assert r_put.status_code == 200
    assert r_put.json()["has_meta_app_secret"] is True

    # Ensure both instagram and facebook reflect has_client_config=True
    statuses = {s["provider"]: s for s in client.get("/api/oauth/status").json()}
    assert statuses["instagram"]["has_client_config"] is True
    assert statuses["facebook"]["has_client_config"] is True

    # POST /api/oauth/facebook/start -> state prefixed with fb_ & HTTPS oauth-callback.html redirect_uri
    monkeypatch.delenv("KLIPDESK_META_REDIRECT_URI", raising=False)
    monkeypatch.delenv("KLIPDESK_INSTAGRAM_REDIRECT_URI", raising=False)
    r_start = client.post("/api/oauth/facebook/start")
    assert r_start.status_code == 200
    start_body = r_start.json()
    state = start_body["state"]
    redirect_uri = start_body["redirect_uri"]
    auth_url = start_body["auth_url"]

    assert state.startswith("fb_")
    assert redirect_uri.startswith("https://")
    assert redirect_uri.endswith("/oauth-callback.html")

    parsed = urlparse(auth_url)
    query = parse_qs(parsed.query)
    assert parsed.netloc == "www.facebook.com"
    assert "/v21.0/dialog/oauth" in parsed.path
    assert query["client_id"] == ["meta-app-id-888999"]
    assert query["redirect_uri"] == [redirect_uri]
    assert query["state"] == [state]
    assert query["auth_type"] == ["rerequest"]
    assert "code_challenge" not in query
    scopes_returned = set(query["scope"][0].split(","))
    assert {
        "pages_show_list",
        "pages_read_engagement",
        "pages_manage_posts",
        "business_management",
    }.issubset(scopes_returned)

    # Mock token exchange + /me/accounts Page name resolution
    recorded_posts: list[dict[str, Any]] = []

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> dict[str, Any]:
            return self._payload

    class _FakeMetaClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeMetaClient:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def post(self, url: str, data: dict[str, Any] | None = None, headers: dict[str, Any] | None = None) -> _FakeResponse:
            recorded_posts.append({"url": url, "data": data or {}})
            return _FakeResponse(
                200,
                {
                    "access_token": "EAA-mock-fb-user-token",
                    "expires_in": 5184000,
                },
            )

        async def get(self, url: str, params: dict[str, Any] | None = None, headers: dict[str, Any] | None = None) -> _FakeResponse:
            if url.endswith("/me/accounts"):
                return _FakeResponse(
                    200,
                    {"data": [{"id": "page_12345", "name": "KlipDesk Official Page"}]},
                )
            return _FakeResponse(200, {"id": "user_1", "name": "Fallback User"})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeMetaClient)
    r_cb = client.get("/api/oauth/facebook/callback", params={"state": state, "code": "fbcode123"})
    assert r_cb.status_code == 200
    assert "Facebook Terhubung" in r_cb.text
    assert "KlipDesk Official Page" in r_cb.text
    assert len(recorded_posts) == 1
    assert "code_verifier" not in recorded_posts[0]["data"]
    assert recorded_posts[0]["data"]["redirect_uri"] == redirect_uri

    statuses_after = {s["provider"]: s for s in client.get("/api/oauth/status").json()}
    assert statuses_after["facebook"]["connected"] is True
    assert statuses_after["facebook"]["account_name"] == "KlipDesk Official Page"


def test_facebook_reels_publish_three_step_resumable_upload(
    isolated_env: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    oauth._write_tokens_file(
        {
            "facebook": {
                "access_token": "EAA-fb-user-token-001",
                "refresh_token": "",
                "expires_at": None,
                "account_name": "KlipDesk Page",
                "scopes": ["pages_show_list", "pages_read_engagement", "pages_manage_posts", "business_management"],
            }
        }
    )
    video_path = write_synthetic_mp4(tmp_path / "fb_reel.mp4", duration_sec=0.5)
    video_size = video_path.stat().st_size

    recorded_calls: list[dict[str, Any]] = []

    class _FakeResponse:
        def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
            self.status_code = status_code
            self._payload = payload
            self.text = str(payload)

        def json(self) -> dict[str, Any]:
            return self._payload

    class _FakeFbClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> _FakeFbClient:
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            return None

        async def get(self, url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> _FakeResponse:
            recorded_calls.append({"method": "GET", "url": url, "params": params or {}})
            assert url == "https://graph.facebook.com/v21.0/me/accounts"
            return _FakeResponse(
                200,
                {
                    "data": [
                        {
                            "id": "9988776655",
                            "name": "KlipDesk Official Page",
                            "access_token": "EAA-page-access-token-777",
                        }
                    ]
                },
            )

        async def post(
            self,
            url: str,
            json: dict[str, Any] | None = None,
            headers: dict[str, Any] | None = None,
            content: bytes | None = None,
            **kwargs: Any,
        ) -> _FakeResponse:
            recorded_calls.append(
                {
                    "method": "POST",
                    "url": url,
                    "json": json,
                    "headers": headers or {},
                    "content_len": len(content) if content is not None else 0,
                }
            )
            if url == "https://graph.facebook.com/v21.0/9988776655/video_reels":
                phase = (json or {}).get("upload_phase")
                if phase == "start":
                    return _FakeResponse(
                        200,
                        {
                            "video_id": "123456789012345",
                            "upload_url": "https://rupload.facebook.com/video-upload/v21.0/123456789012345",
                        },
                    )
                if phase == "finish":
                    return _FakeResponse(200, {"success": True})
            if url == "https://rupload.facebook.com/video-upload/v21.0/123456789012345":
                return _FakeResponse(200, {"success": True})
            return _FakeResponse(404, {"error": "unexpected url"})

    monkeypatch.setattr(httpx, "AsyncClient", _FakeFbClient)

    fb_post = store.ScheduledPost(
        id="fbreel01",
        project_id="proj1",
        clip_id="clip1",
        platform="facebook_reels",
        scheduled_at="2027-01-20T09:00:00Z",
        title="Facebook Reel Demo",
        caption="Tips editing video cepat",
        hashtags=["#reels", "#klipdesk"],
    )
    res = asyncio.run(
        publisher.publish_scheduled_post(fb_post, video_path, None, AppSettings())
    )

    assert res.status == "published"
    assert res.publish_url == "https://www.facebook.com/reel/123456789012345"
    assert res.error is None

    # Verify all 4 HTTP calls: GET /me/accounts -> POST start -> POST rupload -> POST finish
    assert len(recorded_calls) == 4
    assert recorded_calls[0]["method"] == "GET"
    assert recorded_calls[0]["params"]["access_token"] == "EAA-fb-user-token-001"

    assert recorded_calls[1]["url"] == "https://graph.facebook.com/v21.0/9988776655/video_reels"
    assert recorded_calls[1]["json"] == {
        "upload_phase": "start",
        "access_token": "EAA-page-access-token-777",
    }

    assert recorded_calls[2]["url"] == "https://rupload.facebook.com/video-upload/v21.0/123456789012345"
    assert recorded_calls[2]["headers"]["Authorization"] == "OAuth EAA-page-access-token-777"
    assert recorded_calls[2]["headers"]["offset"] == "0"
    assert recorded_calls[2]["headers"]["file_size"] == str(video_size)
    assert recorded_calls[2]["content_len"] == video_size

    assert recorded_calls[3]["url"] == "https://graph.facebook.com/v21.0/9988776655/video_reels"
    assert recorded_calls[3]["json"]["upload_phase"] == "finish"
    assert recorded_calls[3]["json"]["video_id"] == "123456789012345"
    assert recorded_calls[3]["json"]["video_state"] == "PUBLISHED"
    assert recorded_calls[3]["json"]["access_token"] == "EAA-page-access-token-777"
    assert "Tips editing video cepat" in recorded_calls[3]["json"]["description"]


def test_metricool_csv_marks_facebook_reels_column() -> None:
    import csv
    import io

    fb_post = store.ScheduledPost(
        id="fbcsv01",
        project_id="proj1",
        clip_id="clip1",
        platform="facebook_reels",
        scheduled_at="2027-02-01T15:30:00Z",
        title="FB Reel CSV",
        caption="Halo Facebook Reels",
        hashtags=["#fb", "#reels"],
        status="scheduled",
    )
    csv_text = publisher.export_calendar_csv([fb_post], format_type="metricool")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    assert len(rows) == 1
    assert rows[0]["Facebook"] == "true"
    assert rows[0]["Instagram"] == "false"
    assert rows[0]["TikTok"] == "false"
    assert rows[0]["YouTube"] == "false"
    assert rows[0]["Draft"] == "false"
    assert "Halo Facebook Reels" in rows[0]["Text"]


