import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  api,
  batchDeleteClipRenders,
  bgmUrl,
  cleanupStorage,
  createScheduledPost,
  createStitchedClip,
  deleteClipRender,
  detectFillers,
  enqueueAutopilotJobs,
  generateClipDub,
  getAbHookVideoUrl,
  getCalendarCsvExportUrl,
  getMediaUrl,
  getMultiRatioVideoUrl,
  getProjectArchiveExportUrl,
  importProjectArchive,
  renderMultiRatio,
  resolveApiUrl,
  searchClipsByPrompt,
  translateClipSubtitles,
  watermarkUrl,
} from "../api/client";

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("API URL builders", () => {
  beforeEach(() => {
    vi.stubGlobal("window", {});
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("builds getAbHookVideoUrl with encoded path segments", () => {
    const url = getAbHookVideoUrl("proj 1/a", "clip#2", "hook variant A+1.mp4");
    expect(url).toBe(
      "/api/projects/proj%201%2Fa/clips/clip%232/ab/hook%20variant%20A%2B1.mp4",
    );
  });

  it("builds getMultiRatioVideoUrl with encoded filename", () => {
    const url = getMultiRatioVideoUrl("proj_9", "clip_4", "clip 9:16 #final.mp4");
    expect(url).toBe(
      "/api/projects/proj_9/clips/clip_4/ratio/clip%209%3A16%20%23final.mp4",
    );
  });

  it("builds getCalendarCsvExportUrl for buffer and metricool formats", () => {
    expect(getCalendarCsvExportUrl("buffer")).toBe(
      "/api/calendar/export-csv?format=buffer",
    );
    expect(getCalendarCsvExportUrl("metricool")).toBe(
      "/api/calendar/export-csv?format=metricool",
    );
  });

  it("builds getProjectArchiveExportUrl with encoded project id", () => {
    expect(getProjectArchiveExportUrl("proj/2026 #1")).toBe(
      "/api/projects/proj%2F2026%20%231/export-archive",
    );
  });

  it("builds getMediaUrl, watermarkUrl, bgmUrl, and handles empty filenames", () => {
    expect(getMediaUrl("proj-1", null)).toBe("");
    expect(getMediaUrl("proj-1", undefined)).toBe("");
    expect(getMediaUrl("proj-1", "")).toBe("");
    expect(getMediaUrl("proj 1/alpha", "exports/clip_01.mp4")).toBe(
      "/api/media/proj%201%2Falpha/exports/clip_01.mp4",
    );
    expect(watermarkUrl("brand logo #1.png")).toBe(
      "/api/watermarks/brand%20logo%20%231.png",
    );
    expect(bgmUrl("lofi beat (mix).mp3")).toBe(
      "/api/bgm/lofi%20beat%20(mix).mp3",
    );
  });

  it("prefixes URLs with desktop apiBaseUrl when running in Electron bridge", () => {
    vi.stubGlobal("window", {
      klipdeskDesktop: {
        apiBaseUrl: "http://127.0.0.1:8765",
      },
    });

    expect(getProjectArchiveExportUrl("p1")).toBe(
      "http://127.0.0.1:8765/api/projects/p1/export-archive",
    );
    expect(getCalendarCsvExportUrl("buffer")).toBe(
      "http://127.0.0.1:8765/api/calendar/export-csv?format=buffer",
    );
    expect(resolveApiUrl("/api/health")).toBe("http://127.0.0.1:8765/api/health");
    expect(resolveApiUrl("https://cdn.example.com/a.mp4")).toBe(
      "https://cdn.example.com/a.mp4",
    );
    expect(api.eventsUrl()).toBe("http://127.0.0.1:8765/api/events");
  });
});

describe("API HTTP request contracts", () => {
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

  it("renderMultiRatio posts ratios payload to render-multi-ratio endpoint", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        status: "started",
        started: true,
        ratios: ["9:16", "4:5", "1:1", "16:9"],
      }),
    );

    const res = await renderMultiRatio("proj-1", "clip-2", [
      "9:16",
      "4:5",
      "1:1",
      "16:9",
    ]);

    expect(res.started).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/proj-1/clips/clip-2/render-multi-ratio");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
    expect(JSON.parse(String(init?.body))).toEqual({
      ratios: ["9:16", "4:5", "1:1", "16:9"],
    });
  });

  it("generateClipDub posts target_lang, voice, and mix_mode to generate-dub endpoint", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        dub_audio_filename: "dub_en.wav",
        engine: "edge-tts",
        duration: 32.4,
      }),
    );

    const res = await generateClipDub("proj-1", "clip-2", {
      target_lang: "en",
      voice: "en-US-AndrewNeural",
      mix_mode: "duck_original",
    });

    expect(res.dub_audio_filename).toBe("dub_en.wav");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/proj-1/clips/clip-2/generate-dub");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
    expect(JSON.parse(String(init?.body))).toEqual({
      target_lang: "en",
      voice: "en-US-AndrewNeural",
      mix_mode: "duck_original",
    });
  });

  it("detectFillers posts apply flag (default false and explicit true)", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        filler_ranges: [],
        excluded_word_ranges: [],
        trimmed_seconds: 0,
        clip: { id: "clip-2" },
      }),
    );
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        filler_ranges: [{ start: 1.0, end: 1.4, reason: "filler", text: "umm" }],
        excluded_word_ranges: [
          { start: 1.0, end: 1.4, reason: "filler", text: "umm" },
        ],
        trimmed_seconds: 0.4,
        clip: { id: "clip-2" },
        applied: true,
      }),
    );

    await detectFillers("proj-1", "clip-2");
    const resApplied = await detectFillers("proj-1", "clip-2", true);

    expect(resApplied.trimmed_seconds).toBe(0.4);
    expect(fetchMock).toHaveBeenCalledTimes(2);

    const [url1, init1] = fetchMock.mock.calls[0];
    expect(url1).toBe("/api/projects/proj-1/clips/clip-2/detect-fillers");
    expect(init1?.method).toBe("POST");
    expect(JSON.parse(String(init1?.body))).toEqual({ apply: false });

    const [url2, init2] = fetchMock.mock.calls[1];
    expect(url2).toBe("/api/projects/proj-1/clips/clip-2/detect-fillers");
    expect(JSON.parse(String(init2?.body))).toEqual({ apply: true });
  });

  it("importProjectArchive posts FormData with file key to /api/projects/import-archive", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({ id: "imported-proj", title: "Restored Podcast" }),
    );

    const archiveFile = new File(["zip-bytes"], "podcast.klipdesk", {
      type: "application/zip",
    });
    const project = await importProjectArchive(archiveFile);

    expect(project.id).toBe("imported-proj");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/import-archive");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBeInstanceOf(FormData);
    const formData = init?.body as FormData;
    const uploaded = formData.get("file");
    expect(uploaded).toBeInstanceOf(File);
    expect((uploaded as File).name).toBe("podcast.klipdesk");
  });

  it("searchClipsByPrompt posts query params and normalizes array or object responses", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        query: "pricing strategy",
        moments: [
          {
            title: "Pricing Anchor",
            start_time: 12,
            end_time: 48,
            viral_score: 91,
            viral_reason: "Strong contrarian hook",
            hook_text: "Stop underpricing",
            hook_subtext: "Here is why",
          },
        ],
        added_clips: [{ id: "clip-new" }],
      }),
    );

    const result = await searchClipsByPrompt("proj-1", "pricing strategy", 3, true);
    expect(result.query).toBe("pricing strategy");
    expect(result.results).toHaveLength(1);
    expect(result.results[0].title).toBe("Pricing Anchor");
    expect(result.added_clips).toHaveLength(1);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/proj-1/search-clips");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      query: "pricing strategy",
      max_results: 3,
      auto_add: true,
    });
  });

  it("translateClipSubtitles posts target_lang and bilingual flags", async () => {
    fetchMock.mockResolvedValueOnce(mockJsonResponse({ id: "clip-9" }));

    await translateClipSubtitles("proj-1", "clip-9", "ja", false);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/proj-1/clips/clip-9/translate");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({
      target_lang: "ja",
      bilingual: false,
    });
  });

  it("createStitchedClip posts segments payload to /clips/stitch", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({ id: "stitched-1", title: "Best Highlights" }),
    );

    const payload = {
      title: "Best Highlights",
      segments: [
        { start_time: 10, end_time: 22, label: "Opening" },
        { start_time: 120, end_time: 145, label: "Payoff" },
      ],
      hook_text: "2 lessons in 35 seconds",
      hook_subtext: "Podcast digest",
    };

    const clip = await createStitchedClip("proj-1", payload);
    expect(clip.id).toBe("stitched-1");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/proj-1/clips/stitch");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual(payload);
  });

  it("enqueueAutopilotJobs posts items array and unwraps created jobs", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        jobs: [
          {
            id: "job-1",
            source_type: "youtube",
            source: "https://youtube.com/watch?v=abc123",
            target_clips: 5,
            auto_render_top_n: 2,
            status: "queued",
            message: "Queued",
          },
        ],
      }),
    );

    const items = [
      {
        source_type: "youtube" as const,
        source: "https://youtube.com/watch?v=abc123",
        target_clips: 5,
        brand_kit_id: "kit-1",
        auto_render_top_n: 2,
      },
    ];
    const jobs = await enqueueAutopilotJobs(items);

    expect(jobs).toHaveLength(1);
    expect(jobs[0].id).toBe("job-1");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/autopilot/queue");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ items });
  });

  it("createScheduledPost posts payload to /api/calendar", async () => {
    const payload = {
      project_id: "proj-1",
      clip_id: "clip-2",
      platform: "youtube_shorts" as const,
      scheduled_at: "2026-12-30T10:00:00Z",
      title: "Launch Short",
      caption: "Check out this insight",
      hashtags: ["#podcast", "#growth"],
    };

    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        id: "post-1",
        status: "scheduled",
        ...payload,
      }),
    );

    const post = await createScheduledPost(payload);
    expect(post.id).toBe("post-1");
    expect(post.status).toBe("scheduled");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/calendar");
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual(payload);
  });

  it("deleteClipRender sends DELETE with scope and optional encoded filename", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        freed_bytes: 5242880,
        removed_files: 3,
        clip: { id: "clip#2", render_output: null, render_status: "idle" },
      }),
    );
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        freed_bytes: 1048576,
        removed_files: 1,
        clip: { id: "clip#2", ab_renders: [] },
      }),
    );

    const resAll = await deleteClipRender("proj 1/a", "clip#2");
    expect(resAll.removed_files).toBe(3);
    expect(resAll.freed_bytes).toBe(5242880);
    expect(resAll.clip.id).toBe("clip#2");

    const [url1, init1] = fetchMock.mock.calls[0];
    expect(url1).toBe("/api/projects/proj%201%2Fa/clips/clip%232/render?scope=all");
    expect(init1?.method).toBe("DELETE");

    const resAb = await deleteClipRender("proj 1/a", "clip#2", "ab", "hook variant A+1.mp4");
    expect(resAb.removed_files).toBe(1);
    expect(resAb.freed_bytes).toBe(1048576);

    const [url2, init2] = fetchMock.mock.calls[1];
    expect(url2).toBe(
      "/api/projects/proj%201%2Fa/clips/clip%232/render?scope=ab&filename=hook%20variant%20A%2B1.mp4",
    );
    expect(init2?.method).toBe("DELETE");
  });

  it("batchDeleteClipRenders posts clip_ids to /batch/delete-renders", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        freed_bytes: 12582912,
        removed_files: 4,
        project: { id: "proj-1", clips: [] },
      }),
    );

    const res = await batchDeleteClipRenders("proj-1", ["clip-1", "clip-2"]);
    expect(res.removed_files).toBe(4);
    expect(res.freed_bytes).toBe(12582912);
    expect(res.project.id).toBe("proj-1");

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/projects/proj-1/batch/delete-renders");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
    expect(JSON.parse(String(init?.body))).toEqual({ clip_ids: ["clip-1", "clip-2"] });
  });

  it("cleanupStorage posts delete_exports option to /api/storage/cleanup", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({
        freed_bytes: 20971520,
        removed_files: 7,
      }),
    );

    const res = await cleanupStorage({ delete_exports: true });
    expect(res.freed_bytes).toBe(20971520);
    expect(res.removed_files).toBe(7);

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/storage/cleanup");
    expect(init?.method).toBe("POST");
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
    expect(JSON.parse(String(init?.body))).toEqual({ delete_exports: true });
  });

  it("throws Error with JSON detail when server responds with 400 or 500", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({ detail: "Invalid aspect ratio requested" }, 400),
    );
    await expect(renderMultiRatio("proj-1", "clip-1", ["9:16"])).rejects.toThrow(
      "Invalid aspect ratio requested",
    );

    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({ detail: "FFmpeg render pipeline crashed" }, 500),
    );
    await expect(
      generateClipDub("proj-1", "clip-1", {
        target_lang: "id",
        mix_mode: "replace",
      }),
    ).rejects.toThrow("FFmpeg render pipeline crashed");
  });

  it("falls back to JSON message, HTTP status, or text when detail is absent", async () => {
    fetchMock.mockResolvedValueOnce(
      mockJsonResponse({ message: "Queue worker busy" }, 503),
    );
    await expect(detectFillers("proj-1", "clip-1", false)).rejects.toThrow(
      "Queue worker busy",
    );

    fetchMock.mockResolvedValueOnce(mockJsonResponse({}, 500));
    await expect(detectFillers("proj-1", "clip-1", false)).rejects.toThrow(
      "HTTP 500",
    );

    fetchMock.mockResolvedValueOnce({
      ok: false,
      status: 502,
      json: async () => {
        throw new SyntaxError("Unexpected token");
      },
      text: async () => "Upstream gateway timeout",
    } as unknown as Response);
    await expect(detectFillers("proj-1", "clip-1", false)).rejects.toThrow(
      "Upstream gateway timeout",
    );
  });
});
