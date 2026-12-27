from __future__ import annotations

import asyncio
import csv
import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

import httpx

from app.models import AppSettings, ScheduledPost, TikTokCreatorInfo
from app.services import oauth

PLATFORM_TO_OAUTH_PROVIDER: dict[str, str] = {
    "youtube_shorts": "youtube",
    "tiktok": "tiktok",
    "instagram_reels": "instagram",
    "facebook_reels": "facebook",
}

_NO_CREDS_ERROR = (
    "Belum ada akun OAuth terhubung untuk platform ini. "
    "Login OAuth 1-Klik di Settings/Kalender, isi Publish Webhook URL di Settings, "
    "atau gunakan Export CSV untuk Buffer/Metricool."
)

_INSTAGRAM_HOSTING_ERROR = (
    "Akun Instagram OAuth sudah terhubung, tetapi Meta Graph API membutuhkan URL video publik "
    "(video_url) untuk publish Reels. Isi Publish Webhook URL di Settings (token Meta OAuth "
    "akan diteruskan otomatis sebagai meta_access_token) atau gunakan Export CSV untuk Buffer/Metricool."
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_schedule_dt(scheduled_at: str) -> tuple[str, str, str]:
    """Parse an ISO datetime string into (date_yyyy_mm_dd, time_hh_mm, buffer_posting_time)."""
    raw = (scheduled_at or "").strip()
    if not raw:
        return "", "", ""
    try:
        normalized = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        return (
            dt.strftime("%Y-%m-%d"),
            dt.strftime("%H:%M"),
            dt.strftime("%Y-%m-%d %H:%M"),
        )
    except ValueError:
        parts = raw.replace("T", " ").split(" ")
        date_part = parts[0] if parts else raw
        time_part = parts[1][:5] if len(parts) > 1 else "09:00"
        return date_part, time_part, f"{date_part} {time_part}".strip()


def _format_post_body(post: ScheduledPost) -> str:
    caption = (post.caption or "").strip()
    title = (post.title or "").strip()
    tags_clean = [
        t if t.startswith("#") else f"#{t}"
        for t in (post.hashtags or [])
        if str(t).strip()
    ]
    parts: list[str] = []
    if caption:
        parts.append(caption)
    elif title:
        parts.append(title)
    if tags_clean:
        tag_str = " ".join(tags_clean)
        if tag_str not in (parts[0] if parts else ""):
            parts.append(tag_str)
    return "\n\n".join(parts).strip()


def export_calendar_csv(
    posts: list[ScheduledPost],
    format_type: Literal["buffer", "metricool"] = "buffer",
) -> str:
    """Export scheduled posts to UTF-8 CSV compatible with Buffer or Metricool import."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")

    if format_type == "metricool":
        writer.writerow(
            [
                "Text",
                "Date",
                "Time",
                "Draft",
                "Facebook",
                "Twitter",
                "LinkedIn",
                "Instagram",
                "TikTok",
                "YouTube",
            ]
        )
        for post in posts:
            date_str, time_str, _ = _parse_schedule_dt(post.scheduled_at)
            is_draft = "true" if post.status == "draft" else "false"
            is_fb = "true" if post.platform == "facebook_reels" else "false"
            is_ig = "true" if post.platform == "instagram_reels" else "false"
            is_tt = "true" if post.platform == "tiktok" else "false"
            is_yt = "true" if post.platform == "youtube_shorts" else "false"
            writer.writerow(
                [
                    _format_post_body(post),
                    date_str,
                    time_str,
                    is_draft,
                    is_fb,
                    "false",
                    "false",
                    is_ig,
                    is_tt,
                    is_yt,
                ]
            )
    else:
        # Standard Buffer CSV import format
        writer.writerow(["Text", "Image URL", "Tags", "Posting Time"])
        for post in posts:
            _, _, posting_time = _parse_schedule_dt(post.scheduled_at)
            tags_csv = ", ".join(
                str(t).strip().lstrip("#") for t in (post.hashtags or []) if str(t).strip()
            )
            writer.writerow(
                [
                    _format_post_body(post),
                    post.publish_url or "",
                    tags_csv,
                    posting_time,
                ]
            )

    return buf.getvalue()


async def _publish_via_webhook(
    post: ScheduledPost,
    video_path: Path,
    cover_path: Optional[Path],
    webhook_url: str,
    extra_payload: Optional[dict[str, object]] = None,
) -> ScheduledPost:
    payload: dict[str, object] = {
        "post_id": post.id,
        "project_id": post.project_id,
        "clip_id": post.clip_id,
        "platform": post.platform,
        "scheduled_at": post.scheduled_at,
        "title": post.title,
        "caption": post.caption,
        "hashtags": post.hashtags,
        "formatted_text": _format_post_body(post),
        "video_path": str(video_path) if video_path else None,
        "cover_path": str(cover_path) if cover_path else None,
    }
    if extra_payload:
        payload.update(extra_payload)
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(webhook_url, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(
                    f"Webhook publish gagal ({resp.status_code}): {resp.text[:300]}"
                )
            pub_url: Optional[str] = None
            try:
                body = resp.json()
                if isinstance(body, dict):
                    pub_url = str(body.get("publish_url") or body.get("url") or "").strip() or None
            except Exception:
                pub_url = None

        post.status = "published"
        if pub_url:
            post.publish_url = pub_url
        post.error = None
        post.updated_at = _utc_now_iso()
        return post
    except Exception as exc:
        post.status = "failed"
        post.error = str(exc)
        post.updated_at = _utc_now_iso()
        return post


def _fallback_tiktok_nickname(settings: AppSettings) -> str:
    try:
        for st in oauth.get_oauth_statuses(settings):
            if st.provider == "tiktok" and st.account_name:
                return st.account_name
    except Exception:
        pass
    return ""


async def fetch_tiktok_creator_info(settings: AppSettings) -> TikTokCreatorInfo:
    """Query TikTok Creator Info API for allowed privacy levels and interaction limits."""
    token = await oauth.get_valid_access_token("tiktok", settings)
    if not token:
        return TikTokCreatorInfo(
            connected=False,
            error="Akun TikTok belum terhubung.",
        )

    url = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
    }
    fallback_nickname = _fallback_tiktok_nickname(settings)

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(url, headers=headers)
        if resp.status_code >= 400:
            return TikTokCreatorInfo(
                connected=True,
                creator_nickname=fallback_nickname,
                privacy_level_options=["SELF_ONLY", "INBOX_DRAFT"],
                error=f"TikTok creator_info gagal ({resp.status_code}): {resp.text[:300]}",
            )

        body = resp.json()
        err_obj = body.get("error") if isinstance(body, dict) else None
        if isinstance(err_obj, dict) and err_obj.get("code") not in (None, "", "ok"):
            return TikTokCreatorInfo(
                connected=True,
                creator_nickname=fallback_nickname,
                privacy_level_options=["SELF_ONLY", "INBOX_DRAFT"],
                error=f"TikTok API error ({err_obj.get('code')}): {err_obj.get('message') or resp.text[:300]}",
            )

        data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else {}
        raw_options = data.get("privacy_level_options") or []
        privacy_options = [str(opt).strip() for opt in raw_options if str(opt).strip()]
        raw_max_dur = data.get("max_video_post_duration_sec")
        try:
            max_duration = int(raw_max_dur) if raw_max_dur is not None else 600
        except (TypeError, ValueError):
            max_duration = 600

        return TikTokCreatorInfo(
            connected=True,
            creator_username=str(data.get("creator_username") or "").strip(),
            creator_nickname=str(data.get("creator_nickname") or "").strip() or fallback_nickname,
            creator_avatar_url=str(data.get("creator_avatar_url") or "").strip(),
            privacy_level_options=privacy_options,
            comment_disabled=bool(data.get("comment_disabled", False)),
            duet_disabled=bool(data.get("duet_disabled", False)),
            stitch_disabled=bool(data.get("stitch_disabled", False)),
            max_video_post_duration_sec=max_duration,
            error=None,
        )
    except Exception as exc:
        return TikTokCreatorInfo(
            connected=True,
            creator_nickname=fallback_nickname,
            privacy_level_options=["SELF_ONLY", "INBOX_DRAFT"],
            error=str(exc),
        )


async def fetch_tiktok_publish_status(publish_id: str, settings: AppSettings) -> dict:
    """Fetch live TikTok video publish status via Content Posting API v2."""
    token = await oauth.get_valid_access_token("tiktok", settings)
    if not token:
        raise RuntimeError("Akun TikTok belum terhubung.")

    url = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(url, headers=headers, json={"publish_id": publish_id})

    if resp.status_code >= 400:
        raise RuntimeError(
            f"TikTok status fetch gagal ({resp.status_code}): {resp.text[:300]}"
        )

    body = resp.json()
    err_obj = body.get("error") if isinstance(body, dict) else None
    if isinstance(err_obj, dict) and err_obj.get("code") not in (None, "", "ok"):
        raise RuntimeError(
            f"TikTok API error ({err_obj.get('code')}): {err_obj.get('message') or resp.text[:300]}"
        )

    data = body.get("data") if isinstance(body, dict) and isinstance(body.get("data"), dict) else {}
    return {
        "publish_id": publish_id,
        "status": data.get("status", "UNKNOWN"),
        "fail_reason": data.get("fail_reason"),
        "publicly_available_post_id": (
            data.get("publicaly_available_post_id")
            or data.get("publicly_available_post_id")
        ),
    }


async def publish_scheduled_post(
    post: ScheduledPost,
    video_path: Path,
    cover_path: Optional[Path],
    settings: AppSettings,
) -> ScheduledPost:
    """Publish a scheduled post via OAuth 1-Klik (YouTube/TikTok/Instagram/Facebook) or Webhook URL.

    Updates and returns `post` with `status`, `publish_url`, `error`, and `updated_at`.
    """
    provider = PLATFORM_TO_OAUTH_PROVIDER.get(post.platform, "")
    oauth_token = await oauth.get_valid_access_token(provider, settings) if provider else None
    webhook_url = (settings.publish_webhook_url or "").strip()

    # 1. Direct YouTube Shorts resumable upload via YouTube Data API v3
    if post.platform == "youtube_shorts":
        yt_token = (oauth_token or settings.youtube_oauth_token or "").strip()
        if yt_token:
            if not video_path or not Path(video_path).is_file():
                post.status = "failed"
                post.error = f"File video render tidak ditemukan: {video_path}"
                post.updated_at = _utc_now_iso()
                return post

            vpath = Path(video_path)
            file_bytes = vpath.read_bytes()
            clean_tags = [
                str(t).strip().lstrip("#") for t in (post.hashtags or []) if str(t).strip()
            ]
            if "Shorts" not in clean_tags and "shorts" not in clean_tags:
                clean_tags.append("Shorts")

            desc_body = _format_post_body(post)
            if "#Shorts" not in desc_body and "#shorts" not in desc_body:
                desc_body = f"{desc_body}\n\n#Shorts".strip()

            status_meta: dict[str, object] = {
                "privacyStatus": "public",
                "selfDeclaredMadeForKids": False,
            }
            # Schedule future publishAt if scheduled_at is strictly in the future
            if post.scheduled_at:
                try:
                    sched_dt = datetime.fromisoformat(post.scheduled_at.replace("Z", "+00:00"))
                    if sched_dt.tzinfo is None:
                        sched_dt = sched_dt.replace(tzinfo=timezone.utc)
                    if sched_dt > datetime.now(timezone.utc):
                        status_meta["privacyStatus"] = "private"
                        status_meta["publishAt"] = sched_dt.isoformat()
                except ValueError:
                    pass

            metadata = {
                "snippet": {
                    "title": (post.title or "KlipDesk Short")[:100],
                    "description": desc_body[:5000],
                    "tags": clean_tags[:30],
                    "categoryId": "22",
                },
                "status": status_meta,
            }

            init_url = (
                "https://www.googleapis.com/upload/youtube/v3/videos"
                "?uploadType=resumable&part=snippet,status"
            )
            init_headers = {
                "Authorization": f"Bearer {yt_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(len(file_bytes)),
                "X-Upload-Content-Type": "video/mp4",
            }

            try:
                async with httpx.AsyncClient(timeout=300.0) as client:
                    init_resp = await client.post(init_url, headers=init_headers, json=metadata)
                    if init_resp.status_code >= 400:
                        raise RuntimeError(
                            f"YouTube init upload gagal ({init_resp.status_code}): {init_resp.text[:300]}"
                        )
                    upload_url = init_resp.headers.get("Location") or init_resp.headers.get("location")
                    if not upload_url:
                        raise RuntimeError("YouTube API tidak mengembalikan header Location resumable upload.")

                    up_resp = await client.put(
                        upload_url,
                        headers={
                            "Authorization": f"Bearer {yt_token}",
                            "Content-Type": "video/mp4",
                            "Content-Length": str(len(file_bytes)),
                        },
                        content=file_bytes,
                    )
                    if up_resp.status_code >= 400:
                        raise RuntimeError(
                            f"YouTube upload video gagal ({up_resp.status_code}): {up_resp.text[:300]}"
                        )
                    data = up_resp.json()
                    video_id = str(data.get("id") or "").strip()
                    if not video_id:
                        raise RuntimeError("YouTube API tidak mengembalikan ID video setelah upload.")

                post.status = "published"
                post.publish_url = f"https://youtube.com/shorts/{video_id}"
                post.error = None
                post.updated_at = _utc_now_iso()
                return post
            except Exception as exc:
                post.status = "failed"
                post.error = str(exc)
                post.updated_at = _utc_now_iso()
                return post

    # 2. Direct TikTok Content Posting API v2 FILE_UPLOAD
    if post.platform == "tiktok" and oauth_token:
        if not video_path or not Path(video_path).is_file():
            post.status = "failed"
            post.error = f"File video render tidak ditemukan: {video_path}"
            post.updated_at = _utc_now_iso()
            return post

        vpath = Path(video_path)
        file_bytes = vpath.read_bytes()
        video_size = len(file_bytes)
        if video_size <= 0:
            post.status = "failed"
            post.error = f"File video render kosong: {video_path}"
            post.updated_at = _utc_now_iso()
            return post

        tt_init_url = "https://open.tiktokapis.com/v2/post/publish/video/init/"
        tt_inbox_url = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
        source_info = {
            "source": "FILE_UPLOAD",
            "video_size": video_size,
            "chunk_size": video_size,
            "total_chunk_count": 1,
        }
        tt_payload = {
            "post_info": {
                "title": (_format_post_body(post) or post.title or "KlipDesk Video")[:2200],
                "privacy_level": post.tiktok_privacy_level or "SELF_ONLY",
                "disable_comment": not bool(post.tiktok_allow_comment),
                "disable_duet": not bool(post.tiktok_allow_duet),
                "disable_stitch": not bool(post.tiktok_allow_stitch),
            },
            "source_info": source_info,
        }
        tt_headers = {
            "Authorization": f"Bearer {oauth_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }
        try:
            async with httpx.AsyncClient(timeout=300.0) as client:
                used_inbox_fallback = False
                if post.tiktok_privacy_level == "INBOX_DRAFT":
                    used_inbox_fallback = True
                    init_resp = await client.post(
                        tt_inbox_url,
                        headers=tt_headers,
                        json={"source_info": source_info},
                    )
                    if (
                        init_resp.status_code >= 400
                        and "unaudited_client_can_only_post_to_private_accounts" in init_resp.text
                    ):
                        raise RuntimeError(
                            "Aplikasi TikTok Sandbox/belum diaudit hanya diizinkan upload ke akun TikTok berstatus Private. "
                            "Aktifkan 'Akun Privat' sementara di pengaturan privasi akun TikTok tes Anda (atau ajukan Audit Direct Post di TikTok Developer Portal), lalu coba Publish lagi."
                        )
                else:
                    init_resp = await client.post(
                        tt_init_url,
                        headers=tt_headers,
                        json=tt_payload,
                    )
                    if (
                        init_resp.status_code == 403
                        and "unaudited_client_can_only_post_to_private_accounts" in init_resp.text
                    ):
                        # Try TikTok Inbox/Draft endpoint (video.upload scope) for unaudited/sandbox clients
                        inbox_resp = await client.post(
                            tt_inbox_url,
                            headers=tt_headers,
                            json={"source_info": source_info},
                        )
                        if inbox_resp.status_code < 400:
                            init_resp = inbox_resp
                            used_inbox_fallback = True
                        elif "unaudited_client_can_only_post_to_private_accounts" in inbox_resp.text:
                            raise RuntimeError(
                                "Aplikasi TikTok Sandbox/belum diaudit hanya diizinkan upload ke akun TikTok berstatus Private. "
                                "Aktifkan 'Akun Privat' sementara di pengaturan privasi akun TikTok tes Anda (atau ajukan Audit Direct Post di TikTok Developer Portal), lalu coba Publish lagi."
                            )
                        else:
                            init_resp = inbox_resp
                if init_resp.status_code >= 400:
                    raise RuntimeError(
                        f"TikTok init upload gagal ({init_resp.status_code}): {init_resp.text[:300]}"
                    )
                init_body = init_resp.json()
                err_obj = init_body.get("error") if isinstance(init_body, dict) else None
                if isinstance(err_obj, dict) and err_obj.get("code") not in (None, "", "ok"):
                    raise RuntimeError(
                        f"TikTok API error ({err_obj.get('code')}): {err_obj.get('message') or init_resp.text[:300]}"
                    )
                data_obj = init_body.get("data") if isinstance(init_body, dict) else {}
                upload_url = str((data_obj or {}).get("upload_url") or "").strip()
                publish_id = str((data_obj or {}).get("publish_id") or "").strip()
                if not upload_url:
                    raise RuntimeError("TikTok API tidak mengembalikan upload_url.")

                up_resp = await client.put(
                    upload_url,
                    headers={
                        "Content-Type": "video/mp4",
                        "Content-Length": str(video_size),
                        "Content-Range": f"bytes 0-{video_size - 1}/{video_size}",
                    },
                    content=file_bytes,
                )
                if up_resp.status_code >= 400:
                    raise RuntimeError(
                        f"TikTok upload video gagal ({up_resp.status_code}): {up_resp.text[:300]}"
                    )

            post.tiktok_publish_id = publish_id or None
            fallback_status = "SEND_TO_USER_INBOX" if used_inbox_fallback else "PROCESSING_UPLOAD"
            if publish_id:
                try:
                    status_info = await fetch_tiktok_publish_status(publish_id, settings)
                    fetched_status = str(status_info.get("status") or "").strip()
                    post.tiktok_publish_status = fetched_status or fallback_status
                except Exception:
                    post.tiktok_publish_status = fallback_status
            else:
                post.tiktok_publish_status = fallback_status

            post.status = "published"
            post.publish_url = (
                f"https://www.tiktok.com/creator-center/content?publish_id={publish_id}&mode={'inbox' if used_inbox_fallback else 'direct'}"
                if publish_id
                else "https://www.tiktok.com/"
            )
            post.error = None
            post.updated_at = _utc_now_iso()
            return post
        except Exception as exc:
            post.status = "failed"
            post.error = str(exc)
            post.updated_at = _utc_now_iso()
            return post

    # 3. Direct Instagram Reels Resumable Upload via Meta Graph API v21 (rupload.facebook.com)
    if post.platform == "instagram_reels" and oauth_token:
        if not video_path or not Path(video_path).is_file():
            post.status = "failed"
            post.error = f"File video render tidak ditemukan: {video_path}"
            post.updated_at = _utc_now_iso()
            return post

        vpath = Path(video_path)
        file_bytes = vpath.read_bytes()
        video_size = len(file_bytes)
        if video_size <= 0:
            post.status = "failed"
            post.error = f"File video render kosong: {video_path}"
            post.updated_at = _utc_now_iso()
            return post

        graph_base = "https://graph.facebook.com/v21.0"
        try:
            async with httpx.AsyncClient(timeout=300.0) as client:
                # Step 0: Resolve linked Instagram Business / Creator account ID from Facebook Pages
                pages_resp = await client.get(
                    f"{graph_base}/me/accounts",
                    params={
                        "fields": "id,name,instagram_business_account{id,username},connected_instagram_account{id,username}",
                        "access_token": oauth_token,
                    },
                )
                ig_user_id = ""
                if pages_resp.status_code < 400:
                    pages_data = pages_resp.json().get("data") or []
                    for page in pages_data:
                        if not isinstance(page, dict):
                            continue
                        ig_obj = page.get("instagram_business_account") or page.get("connected_instagram_account")
                        if isinstance(ig_obj, dict) and ig_obj.get("id"):
                            ig_user_id = str(ig_obj["id"]).strip()
                            break

                if not ig_user_id:
                    # Fallback: check pages owned/managed inside Meta Business Portfolios
                    biz_resp = await client.get(
                        f"{graph_base}/me/businesses",
                        params={
                            "fields": "id,name,owned_pages{id,name,instagram_business_account{id,username},connected_instagram_account{id,username}},client_pages{id,name,instagram_business_account{id,username},connected_instagram_account{id,username}}",
                            "access_token": oauth_token,
                        },
                    )
                    if biz_resp.status_code < 400:
                        for biz in biz_resp.json().get("data") or []:
                            if not isinstance(biz, dict):
                                continue
                            for key in ("owned_pages", "client_pages"):
                                pages_list = (biz.get(key) or {}).get("data") or []
                                for page in pages_list:
                                    if not isinstance(page, dict):
                                        continue
                                    ig_obj = page.get("instagram_business_account") or page.get("connected_instagram_account")
                                    if isinstance(ig_obj, dict) and ig_obj.get("id"):
                                        ig_user_id = str(ig_obj["id"]).strip()
                                        break
                                if ig_user_id:
                                    break
                            if ig_user_id:
                                break

                if not ig_user_id:
                    if webhook_url:
                        return await _publish_via_webhook(
                            post=post,
                            video_path=video_path,
                            cover_path=cover_path,
                            webhook_url=webhook_url,
                            extra_payload={
                                "meta_access_token": oauth_token,
                                "oauth_provider": "instagram",
                            },
                        )
                    raise RuntimeError(
                        "Belum ada Facebook Page yang terhubung ke akun Instagram Professional (Creator/Business) pada izin login Meta Anda. "
                        "Hubungkan akun Instagram ke Facebook Page di pengaturan Instagram, lalu Putuskan & Hubungkan 1-Klik ulang dan centang Facebook Page + akun Instagram saat dialog izin muncul."
                    )

                # Step 1: Create Resumable REELS container
                caption_text = (_format_post_body(post) or post.title or "KlipDesk Reel")[:2200]
                init_resp = await client.post(
                    f"{graph_base}/{ig_user_id}/media",
                    data={
                        "access_token": oauth_token,
                        "upload_type": "resumable",
                        "media_type": "REELS",
                        "caption": caption_text,
                    },
                )
                if init_resp.status_code >= 400:
                    raise RuntimeError(
                        f"Instagram init container gagal ({init_resp.status_code}): {init_resp.text[:300]}"
                    )
                init_body = init_resp.json()
                container_id = str(init_body.get("id") or "").strip()
                rupload_uri = str(init_body.get("uri") or "").strip()
                if not container_id or not rupload_uri:
                    raise RuntimeError(
                        f"Meta Graph API tidak mengembalikan container id / rupload uri: {init_resp.text[:250]}"
                    )

                # Step 2: Upload raw MP4 bytes directly to rupload.facebook.com (requires 'OAuth' header!)
                up_resp = await client.post(
                    rupload_uri,
                    headers={
                        "Authorization": f"OAuth {oauth_token}",
                        "offset": "0",
                        "file_size": str(video_size),
                    },
                    content=file_bytes,
                )
                if up_resp.status_code >= 400:
                    raise RuntimeError(
                        f"Instagram rupload video gagal ({up_resp.status_code}): {up_resp.text[:300]}"
                    )

                # Step 3: Poll container status until FINISHED
                status_code_ig = "IN_PROGRESS"
                for _ in range(30):
                    st_resp = await client.get(
                        f"{graph_base}/{container_id}",
                        params={
                            "fields": "status_code,status",
                            "access_token": oauth_token,
                        },
                    )
                    if st_resp.status_code < 400:
                        st_body = st_resp.json()
                        status_code_ig = str(st_body.get("status_code") or "").upper()
                        if status_code_ig in ("FINISHED", "PUBLISHED"):
                            break
                        if status_code_ig in ("ERROR", "EXPIRED"):
                            raise RuntimeError(
                                f"Pemrosesan video Instagram gagal ({status_code_ig}): {st_body.get('status') or st_resp.text[:240]}"
                            )
                    await asyncio.sleep(3)
                else:
                    raise RuntimeError(
                        f"Pemrosesan video Instagram melebihi batas tunggu (status terakhir: {status_code_ig})."
                    )

                # Step 4: Publish processed Reels container
                pub_resp = await client.post(
                    f"{graph_base}/{ig_user_id}/media_publish",
                    data={
                        "creation_id": container_id,
                        "access_token": oauth_token,
                    },
                )
                if pub_resp.status_code >= 400:
                    raise RuntimeError(
                        f"Instagram media_publish gagal ({pub_resp.status_code}): {pub_resp.text[:300]}"
                    )
                media_id = str(pub_resp.json().get("id") or "").strip()

                permalink = "https://www.instagram.com/"
                if media_id:
                    try:
                        perm_resp = await client.get(
                            f"{graph_base}/{media_id}",
                            params={"fields": "permalink", "access_token": oauth_token},
                        )
                        if perm_resp.status_code < 400:
                            found_link = str(perm_resp.json().get("permalink") or "").strip()
                            if found_link:
                                permalink = found_link
                    except Exception:
                        pass

            post.status = "published"
            post.publish_url = permalink
            post.error = None
            post.updated_at = _utc_now_iso()
            return post
        except Exception as exc:
            post.status = "failed"
            post.error = str(exc)
            post.updated_at = _utc_now_iso()
            return post

    # 4. Direct Facebook Page Reels Resumable Upload API v21 (rupload.facebook.com)
    if post.platform == "facebook_reels":
        fb_user_token = oauth_token or await oauth.get_valid_access_token("instagram", settings)
        if fb_user_token:
            if not video_path or not Path(video_path).is_file():
                post.status = "failed"
                post.error = f"File video render tidak ditemukan: {video_path}"
                post.updated_at = _utc_now_iso()
                return post

            vpath = Path(video_path)
            file_bytes = vpath.read_bytes()
            video_size = len(file_bytes)
            if video_size <= 0:
                post.status = "failed"
                post.error = f"File video render kosong: {video_path}"
                post.updated_at = _utc_now_iso()
                return post

            graph_base = "https://graph.facebook.com/v21.0"
            try:
                async with httpx.AsyncClient(timeout=300.0) as client:
                    # Step 0: Resolve (page_id, page_access_token) from Facebook Pages
                    page_id = ""
                    page_access_token = ""

                    pages_resp = await client.get(
                        f"{graph_base}/me/accounts",
                        params={
                            "fields": "id,name,access_token",
                            "access_token": fb_user_token,
                        },
                    )
                    if pages_resp.status_code < 400:
                        pages_data = pages_resp.json().get("data") or []
                        for page in pages_data:
                            if not isinstance(page, dict):
                                continue
                            pid = str(page.get("id") or "").strip()
                            ptoken = str(page.get("access_token") or "").strip()
                            if pid and ptoken:
                                page_id = pid
                                page_access_token = ptoken
                                break

                    if not page_id or not page_access_token:
                        # Fallback: check pages owned/managed inside Meta Business Portfolios
                        biz_resp = await client.get(
                            f"{graph_base}/me/businesses",
                            params={
                                "fields": "id,name,owned_pages{id,name,access_token},client_pages{id,name,access_token}",
                                "access_token": fb_user_token,
                            },
                        )
                        if biz_resp.status_code < 400:
                            for biz in biz_resp.json().get("data") or []:
                                if not isinstance(biz, dict):
                                    continue
                                for key in ("owned_pages", "client_pages"):
                                    pages_list = (biz.get(key) or {}).get("data") or []
                                    for page in pages_list:
                                        if not isinstance(page, dict):
                                            continue
                                        pid = str(page.get("id") or "").strip()
                                        ptoken = str(page.get("access_token") or "").strip()
                                        if pid and ptoken:
                                            page_id = pid
                                            page_access_token = ptoken
                                            break
                                    if page_id and page_access_token:
                                        break
                                if page_id and page_access_token:
                                    break

                    if not page_id or not page_access_token:
                        if webhook_url:
                            return await _publish_via_webhook(
                                post=post,
                                video_path=video_path,
                                cover_path=cover_path,
                                webhook_url=webhook_url,
                                extra_payload={
                                    "meta_access_token": fb_user_token,
                                    "oauth_provider": "facebook",
                                },
                            )
                        raise RuntimeError(
                            "Belum ada Facebook Page yang terpilih pada izin login Facebook Anda. "
                            "Hubungkan ulang Facebook dan pastikan minimal 1 Facebook Page dicentang dengan izin pages_manage_posts."
                        )

                    # Step 1: Initialize Facebook Reels upload session (upload_phase=start)
                    start_resp = await client.post(
                        f"{graph_base}/{page_id}/video_reels",
                        json={
                            "upload_phase": "start",
                            "access_token": page_access_token,
                        },
                    )
                    if start_resp.status_code >= 400:
                        raise RuntimeError(
                            f"Facebook Reels start upload gagal ({start_resp.status_code}): {start_resp.text[:300]}"
                        )
                    start_body = start_resp.json()
                    video_id = str(start_body.get("video_id") or "").strip()
                    if not video_id:
                        raise RuntimeError(
                            f"Facebook Graph API tidak mengembalikan video_id: {start_resp.text[:250]}"
                        )
                    upload_url = (
                        str(start_body.get("upload_url") or "").strip()
                        or f"https://rupload.facebook.com/video-upload/v21.0/{video_id}"
                    )

                    # Step 2: Upload raw MP4 bytes to rupload.facebook.com
                    up_resp = await client.post(
                        upload_url,
                        headers={
                            "Authorization": f"OAuth {page_access_token}",
                            "offset": "0",
                            "file_size": str(video_size),
                        },
                        content=file_bytes,
                    )
                    if up_resp.status_code >= 400:
                        raise RuntimeError(
                            f"Facebook Reels rupload video gagal ({up_resp.status_code}): {up_resp.text[:300]}"
                        )

                    # Step 3: Finish & publish Facebook Reel (upload_phase=finish)
                    description_text = (_format_post_body(post) or post.title or "KlipDesk Reel")[:2200]
                    finish_resp = await client.post(
                        f"{graph_base}/{page_id}/video_reels",
                        json={
                            "upload_phase": "finish",
                            "video_id": video_id,
                            "video_state": "PUBLISHED",
                            "description": description_text,
                            "access_token": page_access_token,
                        },
                    )
                    if finish_resp.status_code >= 400:
                        raise RuntimeError(
                            f"Facebook Reels finish publish gagal ({finish_resp.status_code}): {finish_resp.text[:300]}"
                        )
                    finish_body = finish_resp.json()
                    if isinstance(finish_body, dict) and finish_body.get("success") is False:
                        raise RuntimeError(
                            f"Facebook Reels finish mengembalikan success=false: {finish_resp.text[:300]}"
                        )

                post.status = "published"
                post.publish_url = f"https://www.facebook.com/reel/{video_id}"
                post.error = None
                post.updated_at = _utc_now_iso()
                return post
            except Exception as exc:
                post.status = "failed"
                post.error = str(exc)
                post.updated_at = _utc_now_iso()
                return post

    # 5. Generic Webhook integration (Zapier / Make / n8n / custom publisher)
    if webhook_url:
        return await _publish_via_webhook(
            post=post,
            video_path=video_path,
            cover_path=cover_path,
            webhook_url=webhook_url,
        )

    # 6. Neither OAuth token nor Webhook URL configured
    post.status = "failed"
    post.error = _NO_CREDS_ERROR
    post.updated_at = _utc_now_iso()
    return post
