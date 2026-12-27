from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, store
from app.models import AbHookRender, ClipItem, MultiRatioRender, Project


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


def _seed_clip_exports(
    projects_dir: Path,
    project: Project,
    clip_id: str,
) -> dict[str, Path]:
    exports_dir = projects_dir / project.id / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)

    main_file = exports_dir / f"clip_{clip_id}.mp4"
    pack_file = exports_dir / f"clip_{clip_id}_pack.zip"
    ab1_file = exports_dir / f"clip_{clip_id}_ab1.mp4"
    ab2_file = exports_dir / f"clip_{clip_id}_ab2.mp4"
    mr_9x16 = exports_dir / f"clip_{clip_id}_9x16.mp4"
    mr_1x1 = exports_dir / f"clip_{clip_id}_1x1.mp4"
    cover_file = exports_dir / f"cover_{clip_id}.jpg"

    main_file.write_bytes(b"MAIN" * 512)
    pack_file.write_bytes(b"PACK" * 256)
    ab1_file.write_bytes(b"AB01" * 300)
    ab2_file.write_bytes(b"AB02" * 300)
    mr_9x16.write_bytes(b"MR96" * 400)
    mr_1x1.write_bytes(b"MR11" * 400)
    cover_file.write_bytes(b"JPG!" * 128)

    def _attach(proj: Project) -> None:
        clip = next(c for c in proj.clips if c.id == clip_id)
        clip.render_status = "ready"
        clip.render_progress = 100
        clip.render_output = f"exports/{main_file.name}"
        clip.render_error = None
        clip.cover_filename = f"exports/{cover_file.name}"
        clip.ab_renders = [
            AbHookRender(variant_index=1, hook_text="Hook A", filename=f"exports/{ab1_file.name}"),
            AbHookRender(variant_index=2, hook_text="Hook B", filename=f"exports/{ab2_file.name}"),
        ]
        clip.multi_ratio_renders = [
            MultiRatioRender(aspect_ratio="9:16", filename=f"exports/{mr_9x16.name}", width=1080, height=1920),
            MultiRatioRender(aspect_ratio="1:1", filename=f"exports/{mr_1x1.name}", width=1080, height=1080),
        ]

    store.mutate_project(project.id, _attach)
    return {
        "main": main_file,
        "pack": pack_file,
        "ab1": ab1_file,
        "ab2": ab2_file,
        "mr_9x16": mr_9x16,
        "mr_1x1": mr_1x1,
        "cover": cover_file,
    }


def test_delete_clip_render_scopes_and_guards(
    client: TestClient,
    isolated_env: dict[str, Path],
    sample_project: Project,
) -> None:
    pid = sample_project.id
    cid = sample_project.clips[0].id
    files = _seed_clip_exports(isolated_env["projects_dir"], sample_project, cid)

    # 1. Delete single A/B variant only -> main render & other A/B remain intact
    r_ab = client.delete(
        f"/api/projects/{pid}/clips/{cid}/render",
        params={"scope": "ab", "filename": f"exports/{files['ab1'].name}"},
    )
    assert r_ab.status_code == 200
    ab_data = r_ab.json()
    assert ab_data["freed_bytes"] == len(b"AB01" * 300)
    assert ab_data["removed_files"] == 1
    assert not files["ab1"].exists()
    assert files["ab2"].exists()
    assert files["main"].exists()
    assert ab_data["clip"]["render_output"] == f"exports/{files['main'].name}"
    assert ab_data["clip"]["render_status"] == "ready"
    assert len(ab_data["clip"]["ab_renders"]) == 1
    assert ab_data["clip"]["ab_renders"][0]["filename"] == f"exports/{files['ab2'].name}"

    # 2. Delete single multi-ratio render only (passing bare filename without exports/ prefix)
    r_mr = client.delete(
        f"/api/projects/{pid}/clips/{cid}/render",
        params={"scope": "multi_ratio", "filename": files["mr_1x1"].name},
    )
    assert r_mr.status_code == 200
    mr_data = r_mr.json()
    assert mr_data["freed_bytes"] == len(b"MR11" * 400)
    assert mr_data["removed_files"] == 1
    assert not files["mr_1x1"].exists()
    assert files["mr_9x16"].exists()
    assert files["main"].exists()
    assert len(mr_data["clip"]["multi_ratio_renders"]) == 1
    assert mr_data["clip"]["multi_ratio_renders"][0]["aspect_ratio"] == "9:16"

    # 3. Path traversal rejected with 400
    r_trav = client.delete(
        f"/api/projects/{pid}/clips/{cid}/render",
        params={"scope": "ab", "filename": "../../source.mp4"},
    )
    assert r_trav.status_code == 400
    assert (isolated_env["projects_dir"] / pid / "source.mp4").exists()

    # 4. Rendering guard -> 409 Conflict
    def _mark_rendering(p: Project) -> None:
        p.clips[0].render_status = "rendering"

    store.mutate_project(pid, _mark_rendering)
    r_conflict = client.delete(f"/api/projects/{pid}/clips/{cid}/render", params={"scope": "all"})
    assert r_conflict.status_code == 409

    def _mark_ready(p: Project) -> None:
        p.clips[0].render_status = "ready"

    store.mutate_project(pid, _mark_ready)

    # 5. Delete scope=all -> removes all remaining exports & resets clip state to idle
    r_all = client.delete(f"/api/projects/{pid}/clips/{cid}/render", params={"scope": "all"})
    assert r_all.status_code == 200
    all_data = r_all.json()
    assert all_data["freed_bytes"] > 0
    assert all_data["removed_files"] == 5  # main, pack, ab2, mr_9x16, cover
    for fpath in files.values():
        assert not fpath.exists()
    clip_after = all_data["clip"]
    assert clip_after["render_status"] == "idle"
    assert clip_after["render_progress"] == 0
    assert clip_after["render_output"] is None
    assert clip_after["render_error"] is None
    assert clip_after["ab_renders"] == []
    assert clip_after["multi_ratio_renders"] == []
    assert clip_after["cover_filename"] is None
    # Source media untouched
    assert (isolated_env["projects_dir"] / pid / "source.mp4").exists()


def test_batch_delete_renders_endpoint(
    client: TestClient,
    isolated_env: dict[str, Path],
    sample_project: Project,
) -> None:
    pid = sample_project.id

    # Add a second clip (which will be rendering -> must be skipped) and a third clip (ready -> deleted)
    def _add_clips(p: Project) -> None:
        p.clips.append(
            ClipItem(id="clip0002", title="Klip Sedang Render", start_time=1.0, end_time=4.0)
        )
        p.clips.append(
            ClipItem(id="clip0003", title="Klip Siap Hapus", start_time=4.0, end_time=8.0)
        )

    store.mutate_project(pid, _add_clips)
    files1 = _seed_clip_exports(isolated_env["projects_dir"], sample_project, "clip0001")
    files2 = _seed_clip_exports(isolated_env["projects_dir"], sample_project, "clip0002")
    files3 = _seed_clip_exports(isolated_env["projects_dir"], sample_project, "clip0003")

    def _set_clip2_rendering(p: Project) -> None:
        c2 = next(c for c in p.clips if c.id == "clip0002")
        c2.render_status = "rendering"

    store.mutate_project(pid, _set_clip2_rendering)

    # Empty clip_ids applies to all non-rendering clips (clip0001 & clip0003, skips clip0002)
    r_batch = client.post(f"/api/projects/{pid}/batch/delete-renders", json={"clip_ids": []})
    assert r_batch.status_code == 200
    body = r_batch.json()
    assert body["freed_bytes"] > 0
    assert body["removed_files"] == 14  # 7 files each for clip0001 and clip0003

    for f in files1.values():
        assert not f.exists()
    for f in files3.values():
        assert not f.exists()
    # clip0002 was rendering -> its files and state must remain untouched
    for f in files2.values():
        assert f.exists()

    clips_by_id = {c["id"]: c for c in body["project"]["clips"]}
    assert clips_by_id["clip0001"]["render_status"] == "idle"
    assert clips_by_id["clip0001"]["render_output"] is None
    assert clips_by_id["clip0003"]["render_status"] == "idle"
    assert clips_by_id["clip0003"]["render_output"] is None
    assert clips_by_id["clip0002"]["render_status"] == "rendering"
    assert clips_by_id["clip0002"]["render_output"] == f"exports/{files2['main'].name}"


def test_storage_cleanup_delete_exports_flag_and_stats(
    client: TestClient,
    isolated_env: dict[str, Path],
    sample_project: Project,
) -> None:
    pid = sample_project.id
    cid = sample_project.clips[0].id
    files = _seed_clip_exports(isolated_env["projects_dir"], sample_project, cid)
    expected_export_bytes = sum(f.stat().st_size for f in files.values())

    # Stats must expose top-level exports_bytes matching seeded export files
    r_stats = client.get("/api/storage/stats")
    assert r_stats.status_code == 200
    stats = r_stats.json()
    assert stats["exports_bytes"] == expected_export_bytes

    # Default / delete_exports=False must keep all rendered exports safe
    r_safe = client.post(
        "/api/storage/cleanup",
        json={
            "delete_audio_wavs": False,
            "delete_unused_watermarks": False,
            "delete_temp_renders": False,
            "delete_exports": False,
        },
    )
    assert r_safe.status_code == 200
    assert r_safe.json()["freed_bytes"] == 0
    assert r_safe.json()["removed_files"] == 0
    for f in files.values():
        assert f.exists()

    # delete_exports=True removes exports, resets clip render states, preserves source.mp4 & transcript.json
    r_clean = client.post(
        "/api/storage/cleanup",
        json={
            "delete_audio_wavs": False,
            "delete_unused_watermarks": False,
            "delete_temp_renders": False,
            "delete_exports": True,
        },
    )
    assert r_clean.status_code == 200
    clean_data = r_clean.json()
    assert clean_data["freed_bytes"] == expected_export_bytes
    assert clean_data["removed_files"] == len(files)

    for f in files.values():
        assert not f.exists()
    pdir = isolated_env["projects_dir"] / pid
    assert (pdir / "source.mp4").exists()
    assert (pdir / "transcript.json").exists()

    reloaded = store.get_project(pid)
    assert reloaded is not None
    clip = reloaded.clips[0]
    assert clip.render_status == "idle"
    assert clip.render_progress == 0
    assert clip.render_output is None
    assert clip.render_error is None
    assert clip.ab_renders == []
    assert clip.multi_ratio_renders == []
    assert clip.cover_filename is None

    r_stats_after = client.get("/api/storage/stats")
    assert r_stats_after.status_code == 200
    assert r_stats_after.json()["exports_bytes"] == 0
