from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config
from app.models import Project


def test_health_and_settings_masking_and_secret_preservation(
    client: TestClient,
    isolated_env: dict[str, Path],
) -> None:
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    body = r_health.json()
    assert body["status"] == "ok"
    assert isinstance(body["ffmpeg"], bool)

    r_get = client.get("/api/settings")
    assert r_get.status_code == 200
    assert r_get.json()["has_gemini_key"] is False

    # Save secrets
    r_put = client.put(
        "/api/settings",
        json={
            "gemini_api_key": "test-dummy-gemini-key-1234",
            "openai_api_key": "test-dummy-openai-key-9876",
            "youtube_oauth_token": "test-dummy-yt-token-5555",
            "whisper_language": "id",
        },
    )
    assert r_put.status_code == 200
    masked = r_put.json()
    assert masked["has_gemini_key"] is True
    assert masked["has_openai_key"] is True
    assert masked["has_youtube_token"] is True
    assert masked["gemini_api_key"] == "test...1234"
    assert masked["openai_api_key"] == "test...9876"
    assert masked["youtube_oauth_token"] == "test...5555"

    # Re-sending masked values must preserve real secrets on disk
    r_put2 = client.put(
        "/api/settings",
        json={
            "gemini_api_key": masked["gemini_api_key"],
            "openai_api_key": "***",
            "youtube_oauth_token": masked["youtube_oauth_token"],
            "whisper_model": "base",
        },
    )
    assert r_put2.status_code == 200
    assert r_put2.json()["whisper_model"] == "base"

    persisted = config.load_settings()
    assert persisted.gemini_api_key == "test-dummy-gemini-key-1234"
    assert persisted.openai_api_key == "test-dummy-openai-key-9876"
    assert persisted.youtube_oauth_token == "test-dummy-yt-token-5555"


def test_projects_and_clip_workflows(
    client: TestClient,
    sample_project: Project,
) -> None:
    pid = sample_project.id
    cid = sample_project.clips[0].id

    # List & get project
    r_list = client.get("/api/projects")
    assert r_list.status_code == 200
    assert any(p["id"] == pid for p in r_list.json())

    r_proj = client.get(f"/api/projects/{pid}")
    assert r_proj.status_code == 200
    assert r_proj.json()["id"] == pid

    assert client.get("/api/projects/does_not_exist").status_code == 404

    # Manual clip creation (valid + invalid range)
    r_bad_clip = client.post(
        f"/api/projects/{pid}/clips",
        json={"title": "Invalid", "start_time": 5.0, "end_time": 2.0},
    )
    assert r_bad_clip.status_code == 400

    r_manual = client.post(
        f"/api/projects/{pid}/clips",
        json={
            "title": "Klip Manual Baru",
            "start_time": 1.0,
            "end_time": 6.0,
            "hook_text": "HOOK MANUAL",
        },
    )
    assert r_manual.status_code == 200
    manual_clip = r_manual.json()
    assert manual_clip["title"] == "Klip Manual Baru"
    assert manual_clip["hook_text"] == "HOOK MANUAL"

    # Patch clip metadata & style
    r_patch = client.patch(
        f"/api/projects/{pid}/clips/{cid}",
        json={
            "title": "Judul Klip Diperbarui",
            "style": {
                "aspect_ratio": "4:5",
                "caption_emojis": True,
                "progress_bar_enabled": True,
                "dub_mix_mode": "replace",
            },
        },
    )
    assert r_patch.status_code == 200
    patched = r_patch.json()
    assert patched["title"] == "Judul Klip Diperbarui"
    assert patched["style"]["aspect_ratio"] == "4:5"
    assert patched["style"]["progress_bar_enabled"] is True

    # Detect fillers (preview without persisting, then apply)
    r_fillers_preview = client.post(
        f"/api/projects/{pid}/clips/{cid}/detect-fillers",
        json={"apply": False},
    )
    assert r_fillers_preview.status_code == 200
    preview_data = r_fillers_preview.json()
    assert len(preview_data["filler_ranges"]) >= 3
    assert preview_data["excluded_word_ranges"] == []
    assert preview_data["clip"]["style"]["auto_remove_fillers"] is False

    r_fillers = client.post(
        f"/api/projects/{pid}/clips/{cid}/detect-fillers",
        json={"apply": True},
    )
    assert r_fillers.status_code == 200
    filler_data = r_fillers.json()
    assert len(filler_data["filler_ranges"]) >= 3
    assert len(filler_data["excluded_word_ranges"]) >= 3
    assert filler_data["trimmed_seconds"] > 0
    assert filler_data["clip"]["style"]["auto_remove_fillers"] is True

    # Update word cuts directly
    r_cuts = client.patch(
        f"/api/projects/{pid}/clips/{cid}/word-cuts",
        json={
            "excluded_word_ranges": [
                {"start": 0.1, "end": 0.4, "reason": "filler", "text": "Eh"},
                {"start": 2.0, "end": 2.5, "reason": "manual", "text": "bisnis"},
            ],
            "auto_remove_fillers": False,
        },
    )
    assert r_cuts.status_code == 200
    cuts_clip = r_cuts.json()
    assert len(cuts_clip["excluded_word_ranges"]) == 2
    assert cuts_clip["style"]["auto_remove_fillers"] is False

    # Suggest cold open
    r_cold = client.post(f"/api/projects/{pid}/clips/{cid}/suggest-cold-open")
    assert r_cold.status_code == 200
    cold_data = r_cold.json()
    assert cold_data["cold_open_duration"] >= 0.5
    assert cold_data["clip"]["style"]["cold_open_enabled"] is True
    assert cold_data["clip"]["style"]["cold_open_start"] == cold_data["cold_open_start"]

    # Stitch clips validation (<2 segments -> 400) & success (>=2 segments)
    r_stitch_bad = client.post(
        f"/api/projects/{pid}/clips/stitch",
        json={
            "title": "Stitch Invalid",
            "segments": [{"start_time": 0.0, "end_time": 1.0}],
        },
    )
    assert r_stitch_bad.status_code in (400, 422)

    r_stitch = client.post(
        f"/api/projects/{pid}/clips/stitch",
        json={
            "title": "Kompilasi Momen Terbaik",
            "segments": [
                {"start_time": 0.0, "end_time": 1.0, "label": "Intro"},
                {"start_time": 1.2, "end_time": 2.0, "label": "Klimaks"},
            ],
            "hook_text": "2 MOMEN TERBAIK",
        },
    )
    assert r_stitch.status_code == 200
    stitched = r_stitch.json()
    assert stitched["title"] == "Kompilasi Momen Terbaik"
    assert len(stitched["stitch_segments"]) == 2


def test_brand_kits_and_calendar_endpoints(
    client: TestClient,
    sample_project: Project,
) -> None:
    # Brand Kits CRUD with new fields
    r_create_kit = client.post(
        "/api/brand-kits",
        json={
            "name": "KlipDesk Pro 4:5",
            "aspect_ratio": "4:5",
            "caption_emojis": True,
            "progress_bar_enabled": True,
            "progress_bar_position": "top",
            "dub_mix_mode": "replace",
        },
    )
    assert r_create_kit.status_code == 200
    kit = r_create_kit.json()
    assert kit["aspect_ratio"] == "4:5"
    assert kit["caption_emojis"] is True
    assert kit["progress_bar_enabled"] is True
    assert kit["dub_mix_mode"] == "replace"

    r_kits = client.get("/api/brand-kits")
    assert r_kits.status_code == 200
    assert any(k["id"] == kit["id"] for k in r_kits.json())

    r_del_kit = client.delete(f"/api/brand-kits/{kit['id']}")
    assert r_del_kit.status_code == 200
    assert r_del_kit.json()["deleted"] is True

    # Calendar CRUD + CSV exports
    r_post = client.post(
        "/api/calendar",
        json={
            "project_id": sample_project.id,
            "clip_id": sample_project.clips[0].id,
            "platform": "instagram_reels",
            "scheduled_at": "2026-12-30T11:00:00Z",
            "title": "Jadwal Reels Demo",
            "caption": "Caption, dengan koma",
            "hashtags": ["#reels", "#klipdesk"],
        },
    )
    assert r_post.status_code == 200
    post_id = r_post.json()["id"]

    r_cal = client.get("/api/calendar")
    assert r_cal.status_code == 200
    assert any(p["id"] == post_id for p in r_cal.json())

    r_patch_cal = client.patch(
        f"/api/calendar/{post_id}",
        json={"title": "Jadwal Reels Updated", "status": "draft"},
    )
    assert r_patch_cal.status_code == 200
    assert r_patch_cal.json()["title"] == "Jadwal Reels Updated"
    assert r_patch_cal.json()["status"] == "draft"

    r_csv_buf = client.get("/api/calendar/export-csv?format=buffer")
    assert r_csv_buf.status_code == 200
    assert "Text,Image URL,Tags,Posting Time" in r_csv_buf.text
    assert '"Caption, dengan koma' in r_csv_buf.text

    r_csv_met = client.get("/api/calendar/export-csv?format=metricool")
    assert r_csv_met.status_code == 200
    assert "Text,Date,Time,Draft,Facebook,Twitter,LinkedIn,Instagram,TikTok,YouTube" in r_csv_met.text

    r_del_cal = client.delete(f"/api/calendar/{post_id}")
    assert r_del_cal.status_code == 200
    assert r_del_cal.json()["deleted"] is True


def test_archive_http_roundtrip_and_corrupt_rejection(
    client: TestClient,
    sample_project: Project,
) -> None:
    r_export = client.get(f"/api/projects/{sample_project.id}/export-archive")
    assert r_export.status_code == 200
    assert len(r_export.content) > 100

    r_import = client.post(
        "/api/projects/import-archive",
        files={"file": ("backup.klipdesk", r_export.content, "application/octet-stream")},
    )
    assert r_import.status_code == 200
    imported = r_import.json()
    assert imported["id"] != sample_project.id
    assert len(imported["clips"]) == len(sample_project.clips)
    assert len(imported["transcript"]) == len(sample_project.transcript)

    # Corrupt non-ZIP upload rejected with 400
    r_corrupt = client.post(
        "/api/projects/import-archive",
        files={"file": ("corrupt.klipdesk", b"not-a-valid-zip-archive", "application/octet-stream")},
    )
    assert r_corrupt.status_code == 400


def test_security_path_traversal_and_auth_token_middleware(
    client: TestClient,
    sample_project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pid = sample_project.id
    cid = sample_project.clips[0].id

    # Path traversal guards on /ab/ and /ratio/ (raw, URL-encoded dots, and backslash/slash)
    for prefix in ("ab", "ratio"):
        r_raw = client.get(f"/api/projects/{pid}/clips/{cid}/{prefix}/../../etc/passwd")
        assert r_raw.status_code in (400, 404)

        r_enc = client.get(f"/api/projects/{pid}/clips/{cid}/{prefix}/..%2F..%2Fetc%2Fpasswd")
        assert r_enc.status_code == 400

    # KLIPDESK_AUTH_TOKEN middleware guards mutating /api/ routes via X-KlipDesk-Token
    secret_token = "klipdesk-secret-test-token-999"
    monkeypatch.setenv("KLIPDESK_AUTH_TOKEN", secret_token)

    # Read-only GET remains accessible
    assert client.get("/api/health").status_code == 200

    # Mutating request without token -> 401
    r_no_auth = client.put("/api/settings", json={"whisper_model": "tiny"})
    assert r_no_auth.status_code == 401

    # Mutating request with wrong token -> 401
    r_bad_auth = client.put(
        "/api/settings",
        json={"whisper_model": "tiny"},
        headers={"X-KlipDesk-Token": "wrong-token"},
    )
    assert r_bad_auth.status_code == 401

    # Mutating request with valid token -> 200
    r_ok_auth = client.put(
        "/api/settings",
        json={"whisper_model": "tiny"},
        headers={"X-KlipDesk-Token": secret_token},
    )
    assert r_ok_auth.status_code == 200
    assert r_ok_auth.json()["whisper_model"] == "tiny"
