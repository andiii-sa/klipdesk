import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ALL_PUBLISH_PLATFORMS,
  getPostSortKey,
  resolveCaptionForBatch,
  sortPostsNewestFirst,
  splitPostsByTab,
} from "../components/CalendarModal";
import type { ClipItem, ScheduledPost } from "../types";
import {
  createScheduledPost,
  deleteBumper,
  deleteFont,
  disconnectOAuth,
  getBumperUrl,
  getFontUrl,
  getOAuthStatus,
  getTikTokCreatorInfo,
  listBumpers,
  listFonts,
  refreshTikTokPublishStatus,
  startOAuth,
  uploadBumper,
  uploadFont,
} from "../api/client";

function realJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Brand Kit Font and Bumper URL builders", () => {
  beforeEach(() => {
    vi.stubGlobal("window", {});
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("handles null, undefined, empty string, and URL encoding for getFontUrl", () => {
    expect(getFontUrl(null)).toBe("");
    expect(getFontUrl(undefined)).toBe("");
    expect(getFontUrl("")).toBe("");
    expect(getFontUrl("Montserrat-ExtraBold.ttf")).toBe(
      "/api/fonts/Montserrat-ExtraBold.ttf",
    );
    expect(getFontUrl("Brand Font #1 + Bold.otf")).toBe(
      "/api/fonts/Brand%20Font%20%231%20%2B%20Bold.otf",
    );
  });

  it("handles null, undefined, empty string, and URL encoding for getBumperUrl", () => {
    expect(getBumperUrl(null)).toBe("");
    expect(getBumperUrl(undefined)).toBe("");
    expect(getBumperUrl("")).toBe("");
    expect(getBumperUrl("intro_brand.mp4")).toBe("/api/bumpers/intro_brand.mp4");
    expect(getBumperUrl("Intro Clip #2 (9:16).mp4")).toBe(
      "/api/bumpers/Intro%20Clip%20%232%20(9%3A16).mp4",
    );
  });

  it("prefixes getFontUrl and getBumperUrl with desktop apiBaseUrl when present", () => {
    vi.stubGlobal("window", {
      klipdeskDesktop: {
        apiBaseUrl: "http://127.0.0.1:8765",
      },
    });

    expect(getFontUrl("Custom Font.ttf")).toBe(
      "http://127.0.0.1:8765/api/fonts/Custom%20Font.ttf",
    );
    expect(getBumperUrl("Outro Bumper.mp4")).toBe(
      "http://127.0.0.1:8765/api/bumpers/Outro%20Bumper.mp4",
    );
  });
});

describe("Brand Kit Fonts, Bumpers, and 1-Click OAuth HTTP contracts", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("window", {});
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("listFonts fetches /api/fonts and returns array items", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse([
        {
          filename: "Montserrat_Bold.ttf",
          display_name: "Montserrat Bold",
          size_bytes: 124800,
        },
      ]),
    );

    const fonts = await listFonts();
    expect(fonts).toHaveLength(1);
    expect(fonts[0].filename).toBe("Montserrat_Bold.ttf");
    expect(fonts[0].display_name).toBe("Montserrat Bold");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/fonts");
    expect(init).toBeUndefined();
  });

  it("uploadFont posts FormData with file key to /api/fonts/upload", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        filename: "StudioDisplay.ttf",
        display_name: "StudioDisplay",
        size_bytes: 51200,
      }),
    );

    const fontFile = new File(["fake-ttf-bytes"], "StudioDisplay.ttf", {
      type: "font/ttf",
    });
    const uploaded = await uploadFont(fontFile);

    expect(uploaded.filename).toBe("StudioDisplay.ttf");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/fonts/upload");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeInstanceOf(FormData);
    const fd = init?.body as FormData;
    const entry = fd.get("file");
    expect(entry).toBeInstanceOf(File);
    expect((entry as File).name).toBe("StudioDisplay.ttf");
  });

  it("deleteFont sends DELETE to encoded /api/fonts/{filename}", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse({ deleted: true, filename: "Brand Font #1.ttf" }),
    );

    const res = await deleteFont("Brand Font #1.ttf");
    expect(res.deleted).toBe(true);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/fonts/Brand%20Font%20%231.ttf");
    expect(init?.method).toBe("DELETE");
  });

  it("listBumpers fetches /api/bumpers and returns metadata items", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse([
        {
          filename: "intro_logo.mp4",
          size_bytes: 409600,
          duration: 1.5,
          width: 1080,
          height: 1920,
        },
      ]),
    );

    const bumpers = await listBumpers();
    expect(bumpers).toHaveLength(1);
    expect(bumpers[0].filename).toBe("intro_logo.mp4");
    expect(bumpers[0].duration).toBe(1.5);
    expect(bumpers[0].width).toBe(1080);
    expect(bumpers[0].height).toBe(1920);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/bumpers");
    expect(init).toBeUndefined();
  });

  it("uploadBumper posts FormData with file key to /api/bumpers/upload", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        filename: "outro_cta.mp4",
        size_bytes: 204800,
        duration: 0.5,
        width: 160,
        height: 90,
      }),
    );

    const bumperFile = new File(["fake-mp4-bytes"], "outro_cta.mp4", {
      type: "video/mp4",
    });
    const uploaded = await uploadBumper(bumperFile);

    expect(uploaded.filename).toBe("outro_cta.mp4");
    expect(uploaded.duration).toBe(0.5);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/bumpers/upload");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeInstanceOf(FormData);
    const fd = init?.body as FormData;
    const entry = fd.get("file");
    expect(entry).toBeInstanceOf(File);
    expect((entry as File).name).toBe("outro_cta.mp4");
  });

  it("deleteBumper sends DELETE to encoded /api/bumpers/{filename}", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse({ deleted: true, filename: "outro #2.mp4" }),
    );

    const res = await deleteBumper("outro #2.mp4");
    expect(res.deleted).toBe(true);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/bumpers/outro%20%232.mp4");
    expect(init?.method).toBe("DELETE");
  });

  it("getOAuthStatus, startOAuth, and disconnectOAuth use expected HTTP endpoints including facebook", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse([
        {
          provider: "youtube",
          connected: true,
          account_name: "KlipDesk Studio",
          expires_at: "2026-12-27T12:00:00Z",
          has_client_config: true,
          scopes: ["https://www.googleapis.com/auth/youtube.upload"],
        },
        {
          provider: "tiktok",
          connected: false,
          account_name: "",
          expires_at: null,
          has_client_config: false,
          scopes: [],
        },
        {
          provider: "instagram",
          connected: false,
          account_name: "",
          expires_at: null,
          has_client_config: true,
          scopes: [],
        },
        {
          provider: "facebook",
          connected: true,
          account_name: "KlipDesk Official Page",
          expires_at: "2027-02-25T12:00:00Z",
          has_client_config: true,
          scopes: ["pages_show_list", "pages_manage_posts"],
        },
      ]),
    );

    const statuses = await getOAuthStatus();
    expect(statuses).toHaveLength(4);
    expect(statuses[0].provider).toBe("youtube");
    expect(statuses[0].connected).toBe(true);
    expect(statuses[3].provider).toBe("facebook");
    expect(statuses[3].connected).toBe(true);
    expect(statuses[3].account_name).toBe("KlipDesk Official Page");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/oauth/status");

    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        auth_url:
          "https://accounts.google.com/o/oauth2/v2/auth?code_challenge_method=S256&state=abc123",
        state: "abc123",
        redirect_uri: "http://127.0.0.1:8000/api/oauth/youtube/callback",
      }),
    );

    const started = await startOAuth("youtube");
    expect(started.state).toBe("abc123");
    expect(started.auth_url).toContain("code_challenge_method=S256");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/oauth/youtube/start");
    expect(fetchMock.mock.calls[1][1]?.method).toBe("POST");

    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        disconnected: true,
        provider: "tiktok",
      }),
    );

    const disconnected = await disconnectOAuth("tiktok");
    expect(disconnected).toEqual({ disconnected: true, provider: "tiktok" });
    expect(fetchMock.mock.calls[2][0]).toBe("/api/oauth/tiktok/disconnect");
    expect(fetchMock.mock.calls[2][1]?.method).toBe("POST");

    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        auth_url:
          "https://www.facebook.com/v21.0/dialog/oauth?client_id=meta123&state=fbstate",
        state: "fbstate",
        redirect_uri: "https://andiii-sa.github.io/klipdesk/oauth-callback.html",
      }),
    );

    const fbStarted = await startOAuth("facebook");
    expect(fbStarted.state).toBe("fbstate");
    expect(fbStarted.auth_url).toContain("facebook.com/v21.0/dialog/oauth");
    expect(fetchMock.mock.calls[3][0]).toBe("/api/oauth/facebook/start");
    expect(fetchMock.mock.calls[3][1]?.method).toBe("POST");

    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        disconnected: true,
        provider: "facebook",
      }),
    );

    const fbDisconnected = await disconnectOAuth("facebook");
    expect(fbDisconnected).toEqual({ disconnected: true, provider: "facebook" });
    expect(fetchMock.mock.calls[4][0]).toBe("/api/oauth/facebook/disconnect");
    expect(fetchMock.mock.calls[4][1]?.method).toBe("POST");
  });

  it("handles HTTP 400 with real Response objects without Body has already been read errors", async () => {
    // 1. Real Response with JSON detail
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail:
            "Isi Client ID dan Client Secret YouTube di Settings terlebih dahulu sebelum login 1-klik.",
        }),
        {
          status: 400,
          headers: { "Content-Type": "application/json" },
        },
      ),
    );
    await expect(startOAuth("youtube")).rejects.toThrow(
      "Isi Client ID dan Client Secret YouTube di Settings terlebih dahulu sebelum login 1-klik.",
    );

    // 2. Real Response with plain-text non-JSON body (triggers fallback without re-reading body stream)
    fetchMock.mockResolvedValueOnce(
      new Response("File font tidak valid atau korup.", {
        status: 400,
        headers: { "Content-Type": "text/plain" },
      }),
    );
    const badFont = new File(["corrupt"], "bad.ttf", { type: "font/ttf" });
    await expect(uploadFont(badFont)).rejects.toThrow(
      "File font tidak valid atau korup.",
    );

    // 3. Real Response with empty body falls back cleanly to HTTP 400
    fetchMock.mockResolvedValueOnce(new Response("", { status: 400 }));
    await expect(disconnectOAuth("tiktok")).rejects.toThrow("HTTP 400");
  });

  it("getTikTokCreatorInfo fetches GET /api/oauth/tiktok/creator-info", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        connected: true,
        creator_username: "klipdesk_sandbox",
        creator_nickname: "KlipDesk Creator",
        creator_avatar_url: "https://example.com/avatar.jpg",
        privacy_level_options: ["SELF_ONLY", "MUTUAL_FOLLOW_FRIENDS"],
        comment_disabled: false,
        duet_disabled: true,
        stitch_disabled: false,
        max_video_post_duration_sec: 600,
        error: null,
      }),
    );

    const info = await getTikTokCreatorInfo();
    expect(info.connected).toBe(true);
    expect(info.creator_username).toBe("klipdesk_sandbox");
    expect(info.creator_nickname).toBe("KlipDesk Creator");
    expect(info.privacy_level_options).toEqual(["SELF_ONLY", "MUTUAL_FOLLOW_FRIENDS"]);
    expect(info.duet_disabled).toBe(true);
    expect(info.max_video_post_duration_sec).toBe(600);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/oauth/tiktok/creator-info");
    expect(init).toBeUndefined();
  });

  it("refreshTikTokPublishStatus posts to /api/calendar/{postId}/tiktok-status", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        post: {
          id: "post #1",
          project_id: "proj_1",
          clip_id: "clip_1",
          platform: "tiktok",
          scheduled_at: "2026-12-28T10:00:00Z",
          title: "Clip TikTok Audit",
          caption: "Caption audit",
          hashtags: ["#klipdesk"],
          status: "published",
          tiktok_privacy_level: "SELF_ONLY",
          tiktok_allow_comment: true,
          tiktok_allow_duet: false,
          tiktok_allow_stitch: false,
          tiktok_music_consent: true,
          tiktok_publish_id: "v_pub_file~v2-12345",
          tiktok_publish_status: "PUBLISH_COMPLETE",
        },
        tiktok_status: {
          publish_id: "v_pub_file~v2-12345",
          status: "PUBLISH_COMPLETE",
          fail_reason: null,
        },
      }),
    );

    const result = await refreshTikTokPublishStatus("post #1");
    expect(result.post.id).toBe("post #1");
    expect(result.post.tiktok_publish_status).toBe("PUBLISH_COMPLETE");
    expect(result.tiktok_status.publish_id).toBe("v_pub_file~v2-12345");
    expect(result.tiktok_status.status).toBe("PUBLISH_COMPLETE");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/calendar/post%20%231/tiktok-status");
    expect(init?.method).toBe("POST");
  });

  it("createScheduledPost forwards TikTok Direct Post compliance fields", async () => {
    fetchMock.mockResolvedValueOnce(
      realJsonResponse({
        id: "post_tt_1",
        project_id: "proj_1",
        clip_id: "clip_1",
        platform: "tiktok",
        scheduled_at: "2026-12-28T10:00:00Z",
        title: "TikTok Compliance Test",
        caption: "Demo Direct Post",
        hashtags: ["#tiktok"],
        status: "scheduled",
        tiktok_privacy_level: "INBOX_DRAFT",
        tiktok_allow_comment: true,
        tiktok_allow_duet: false,
        tiktok_allow_stitch: true,
        tiktok_music_consent: true,
      }),
    );

    const created = await createScheduledPost({
      project_id: "proj_1",
      clip_id: "clip_1",
      platform: "tiktok",
      scheduled_at: "2026-12-28T10:00:00Z",
      title: "TikTok Compliance Test",
      caption: "Demo Direct Post",
      hashtags: ["#tiktok"],
      tiktok_privacy_level: "INBOX_DRAFT",
      tiktok_allow_comment: true,
      tiktok_allow_duet: false,
      tiktok_allow_stitch: true,
      tiktok_music_consent: true,
    });

    expect(created.tiktok_privacy_level).toBe("INBOX_DRAFT");
    expect(created.tiktok_music_consent).toBe(true);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/calendar");
    expect(init?.method).toBe("POST");
    const parsedBody = JSON.parse(String(init?.body));
    expect(parsedBody.tiktok_privacy_level).toBe("INBOX_DRAFT");
    expect(parsedBody.tiktok_allow_comment).toBe(true);
    expect(parsedBody.tiktok_allow_duet).toBe(false);
    expect(parsedBody.tiktok_allow_stitch).toBe(true);
    expect(parsedBody.tiktok_music_consent).toBe(true);
  });
});

describe("CalendarModal multi-platform, tab splitting, and newest-first sorting", () => {
  const makePost = (overrides: Partial<ScheduledPost>): ScheduledPost => ({
    id: overrides.id ?? "post_1",
    project_id: "proj_1",
    clip_id: "clip_1",
    platform: overrides.platform ?? "tiktok",
    scheduled_at: overrides.scheduled_at ?? "2026-12-28T10:00:00Z",
    title: overrides.title ?? "Sample Clip",
    caption: overrides.caption ?? "Caption",
    hashtags: overrides.hashtags ?? ["#klipdesk"],
    status: overrides.status ?? "scheduled",
    created_at: overrides.created_at,
    updated_at: overrides.updated_at,
    error: overrides.error ?? null,
    publish_url: overrides.publish_url ?? null,
  });

  it("defaults multi-platform list to all 4 platforms including facebook_reels", () => {
    expect(ALL_PUBLISH_PLATFORMS).toEqual([
      "tiktok",
      "instagram_reels",
      "facebook_reels",
      "youtube_shorts",
    ]);
  });

  it("computes sort key from updated_at, then created_at, then scheduled_at and sorts newest first", () => {
    const oldest = makePost({
      id: "old",
      scheduled_at: "2026-12-27T08:00:00Z",
      created_at: "2026-12-27T08:00:00Z",
    });
    const middle = makePost({
      id: "mid",
      scheduled_at: "2026-12-26T08:00:00Z",
      created_at: "2026-12-27T09:00:00Z",
    });
    const newestUpdated = makePost({
      id: "newest",
      scheduled_at: "2026-12-25T08:00:00Z",
      created_at: "2026-12-27T07:00:00Z",
      updated_at: "2026-12-27T12:30:00Z",
    });

    expect(getPostSortKey(newestUpdated)).toBe("2026-12-27T12:30:00Z");
    expect(getPostSortKey(middle)).toBe("2026-12-27T09:00:00Z");
    expect(getPostSortKey(makePost({ id: "fallback", scheduled_at: "2026-12-29T01:00:00Z" }))).toBe(
      "2026-12-29T01:00:00Z",
    );

    const sorted = sortPostsNewestFirst([oldest, middle, newestUpdated]);
    expect(sorted.map((p) => p.id)).toEqual(["newest", "mid", "old"]);
  });

  it("splits pending/error posts from published posts with newest-first ordering in both tabs", () => {
    const items: ScheduledPost[] = [
      makePost({ id: "pub_old", status: "published", updated_at: "2026-12-27T09:00:00Z" }),
      makePost({ id: "sched_1", status: "scheduled", created_at: "2026-12-27T10:00:00Z" }),
      makePost({ id: "failed_new", status: "failed", updated_at: "2026-12-27T14:00:00Z", error: "OAuth expired" }),
      makePost({ id: "draft_old", status: "draft", created_at: "2026-12-27T07:00:00Z" }),
      makePost({ id: "pub_new", status: "published", updated_at: "2026-12-27T15:00:00Z" }),
    ];

    const { pending, published } = splitPostsByTab(items);
    expect(pending.map((p) => p.id)).toEqual(["failed_new", "sched_1", "draft_old"]);
    expect(published.map((p) => p.id)).toEqual(["pub_new", "pub_old"]);
  });

  it("resolves per-platform clip copy automatically including facebook_reels fallbacks unless user manually edited caption", () => {
    const clip = {
      id: "clip_1",
      title: "Fallback Title",
      hook_text: "Fallback Hook",
      social_caption: "Generic Social Caption",
      platform_copy: {
        tiktok: "TikTok Native Copy",
        reels: "Instagram Reels Copy",
        facebook: "Facebook Reels Native Copy",
        instagram: "Instagram Copy",
        shorts: "YouTube Shorts Copy",
      },
    } as unknown as ClipItem;

    expect(resolveCaptionForBatch(clip, "tiktok", "Manual Caption", false)).toBe("TikTok Native Copy");
    expect(resolveCaptionForBatch(clip, "instagram_reels", "Manual Caption", false)).toBe("Instagram Reels Copy");
    expect(resolveCaptionForBatch(clip, "facebook_reels", "Manual Caption", false)).toBe("Facebook Reels Native Copy");
    expect(resolveCaptionForBatch(clip, "youtube_shorts", "Manual Caption", false)).toBe("YouTube Shorts Copy");
    expect(resolveCaptionForBatch(clip, "instagram_reels", "  Manual Caption  ", true)).toBe("Manual Caption");
    expect(resolveCaptionForBatch(clip, "facebook_reels", "  Manual FB Caption  ", true)).toBe("Manual FB Caption");

    const clipWithInstagramOnly = {
      id: "clip_2",
      title: "Fallback Title",
      hook_text: "Fallback Hook",
      social_caption: "Generic Social Caption",
      platform_copy: {
        instagram: "Instagram Fallback Copy",
      },
    } as unknown as ClipItem;
    expect(resolveCaptionForBatch(clipWithInstagramOnly, "facebook_reels", "", false)).toBe(
      "Instagram Fallback Copy",
    );

    const clipWithSocialCaptionOnly = {
      id: "clip_3",
      title: "Fallback Title",
      hook_text: "Fallback Hook",
      social_caption: "Generic Social Caption",
      platform_copy: {},
    } as unknown as ClipItem;
    expect(resolveCaptionForBatch(clipWithSocialCaptionOnly, "facebook_reels", "", false)).toBe(
      "Generic Social Caption",
    );
  });
});
