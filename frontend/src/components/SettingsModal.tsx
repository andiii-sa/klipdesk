import { useCallback, useEffect, useRef, useState } from "react";
import { api, formatBytes } from "../api/client";
import type {
  AppSettings,
  AsrEngine,
  DesktopRuntimeInfo,
  ImageProvider,
  LlmProvider,
  OAuthConnectionStatus,
  OAuthProvider,
  StorageStats,
  WhisperLanguage,
  WhisperModel,
} from "../types";

interface SettingsModalProps {
  open: boolean;
  settings: AppSettings | null;
  oauthRefreshNonce?: number;
  onClose: () => void;
  onSaved: (updated: AppSettings) => void;
}

const OAUTH_PLATFORM_META: Array<{
  provider: OAuthProvider;
  label: string;
  subtitle: string;
}> = [
  { provider: "youtube", label: "YouTube Shorts", subtitle: "Google OAuth 2.0" },
  { provider: "tiktok", label: "TikTok", subtitle: "Content Posting API" },
  { provider: "instagram", label: "Instagram Reels", subtitle: "Meta Graph API" },
  {
    provider: "facebook",
    label: "Facebook Reels",
    subtitle: "Facebook Page Reels API v21 (pakai Meta App ID & Secret)",
  },
];

const DEFAULT_LLM_MODELS: Record<LlmProvider, string> = {
  antigravity_cli: "gemini-4-neon-medium",
  gemini: "gemini-2.5-flash",
  openai: "gpt-4.1-mini",
  anthropic: "claude-sonnet-4-5",
};

const AGY_MODEL_PRESETS = [
  { id: "gemini-4-neon-medium", label: "Gemini 4 Neon (Medium, seimbang)" },
  { id: "gemini-4-neon-high", label: "Gemini 4 Neon (High, paling tajam)" },
  { id: "gemini-4-carbon-medium", label: "Gemini 4 Carbon (Medium)" },
  { id: "gemini-4-hydrogen-medium", label: "Gemini 4 Hydrogen (Medium, cepat)" },
  { id: "claude-sonnet-5-5-medium", label: "Claude Sonnet 5.5 (Medium)" },
];

const DEFAULT_IMAGE_MODELS: Record<ImageProvider, string> = {
  antigravity_cli: "nano-banana",
  gemini: "gemini-2.5-flash-image",
  openai: "gpt-image-1",
};

export function SettingsModal({ open, settings, oauthRefreshNonce = 0, onClose, onSaved }: SettingsModalProps) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [llmProvider, setLlmProvider] = useState<LlmProvider>("antigravity_cli");
  const [llmModel, setLlmModel] = useState("gemini-4-neon-medium");
  const [agyCliPath, setAgyCliPath] = useState("");
  const [imageProvider, setImageProvider] = useState<ImageProvider>("antigravity_cli");
  const [imageModel, setImageModel] = useState("nano-banana");
  const [geminiKey, setGeminiKey] = useState("");
  const [openaiKey, setOpenaiKey] = useState("");
  const [openaiBaseUrl, setOpenaiBaseUrl] = useState("https://api.openai.com/v1");
  const [anthropicKey, setAnthropicKey] = useState("");
  const [pexelsKey, setPexelsKey] = useState("");
  const [pixabayKey, setPixabayKey] = useState("");
  const [whisperModel, setWhisperModel] = useState<WhisperModel>("small");
  const [whisperLanguage, setWhisperLanguage] = useState<WhisperLanguage>("auto");
  const [asrEngine, setAsrEngine] = useState<AsrEngine>("auto");

  // Direct Publish & Watch Folder Auto-Pilot settings
  const [youtubeOauthToken, setYoutubeOauthToken] = useState("");
  const [publishWebhookUrl, setPublishWebhookUrl] = useState("");
  const [youtubeClientId, setYoutubeClientId] = useState("");
  const [youtubeClientSecret, setYoutubeClientSecret] = useState("");
  const [tiktokClientKey, setTiktokClientKey] = useState("");
  const [tiktokClientSecret, setTiktokClientSecret] = useState("");
  const [metaAppId, setMetaAppId] = useState("");
  const [metaAppSecret, setMetaAppSecret] = useState("");
  const [youtubeDataKey, setYoutubeDataKey] = useState("");
  const [oauthStatuses, setOauthStatuses] = useState<OAuthConnectionStatus[]>([]);
  const [loadingOauth, setLoadingOauth] = useState(false);
  const [busyOauthProvider, setBusyOauthProvider] = useState<OAuthProvider | null>(null);
  const [oauthFeedback, setOauthFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [watchFolderEnabled, setWatchFolderEnabled] = useState(false);
  const [watchFolderPath, setWatchFolderPath] = useState("");
  const [watchFolderAutoRenderTopN, setWatchFolderAutoRenderTopN] = useState(3);

  // Desktop runtime & update state
  const [runtimeInfo, setRuntimeInfo] = useState<DesktopRuntimeInfo | null>(null);
  const [loadingRuntime, setLoadingRuntime] = useState(false);
  const [checkingUpdates, setCheckingUpdates] = useState(false);
  const [updateStatusMsg, setUpdateStatusMsg] = useState<string | null>(null);

  const [storageStats, setStorageStats] = useState<StorageStats | null>(null);
  const [loadingStorage, setLoadingStorage] = useState(false);
  const [storageError, setStorageError] = useState<string | null>(null);
  const [cleaningStorage, setCleaningStorage] = useState(false);
  const [deleteExports, setDeleteExports] = useState(false);

  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const loadStorageStats = useCallback(async () => {
    setLoadingStorage(true);
    setStorageError(null);
    try {
      const stats = await api.getStorageStats();
      setStorageStats(stats);
    } catch (err) {
      setStorageError(err instanceof Error ? err.message : "Gagal membaca statistik penyimpanan.");
    } finally {
      setLoadingStorage(false);
    }
  }, []);

  const loadOauthStatus = useCallback(async () => {
    setLoadingOauth(true);
    try {
      const list = await api.getOAuthStatus();
      setOauthStatuses(list);
    } catch {
      // Keep fallback status cards if OAuth status endpoint is temporarily unreachable
    } finally {
      setLoadingOauth(false);
    }
  }, []);

  useEffect(() => {
    if (!settings) return;
    setLlmProvider(settings.llm_provider);
    setLlmModel(settings.llm_model);
    setAgyCliPath(settings.agy_cli_path || "");
    setImageProvider(settings.image_provider);
    setImageModel(settings.image_model);
    setGeminiKey(settings.gemini_api_key || "");
    setOpenaiKey(settings.openai_api_key || "");
    setOpenaiBaseUrl(settings.openai_base_url || "https://api.openai.com/v1");
    setAnthropicKey(settings.anthropic_api_key || "");
    setPexelsKey(settings.pexels_api_key || "");
    setPixabayKey(settings.pixabay_api_key || "");
    setWhisperModel(settings.whisper_model);
    setWhisperLanguage(settings.whisper_language);
    setAsrEngine(settings.asr_engine || "auto");
    setYoutubeOauthToken(settings.youtube_oauth_token || "");
    setPublishWebhookUrl(settings.publish_webhook_url || "");
    setYoutubeClientId(settings.youtube_client_id || "");
    setYoutubeClientSecret(settings.youtube_client_secret || "");
    setTiktokClientKey(settings.tiktok_client_key || "");
    setTiktokClientSecret(settings.tiktok_client_secret || "");
    setMetaAppId(settings.meta_app_id || "");
    setYoutubeDataKey("");
    setWatchFolderEnabled(Boolean(settings.watch_folder_enabled));
    setWatchFolderPath(settings.watch_folder_path || "");
    setWatchFolderAutoRenderTopN(
      typeof settings.watch_folder_auto_render_top_n === "number"
        ? settings.watch_folder_auto_render_top_n
        : 3,
    );
  }, [settings, open]);

  useEffect(() => {
    if (!open) return;
    setDeleteExports(false);
    void loadStorageStats();
    void loadOauthStatus();
    setOauthFeedback(null);
    setUpdateStatusMsg(null);
    if (window.klipdeskDesktop?.getRuntimeInfo) {
      let cancelled = false;
      setLoadingRuntime(true);
      window.klipdeskDesktop
        .getRuntimeInfo()
        .then((info) => {
          if (!cancelled) setRuntimeInfo(info);
        })
        .catch(() => {
          if (!cancelled) setRuntimeInfo(null);
        })
        .finally(() => {
          if (!cancelled) setLoadingRuntime(false);
        });
      return () => {
        cancelled = true;
      };
    }
    setRuntimeInfo(null);
  }, [open, loadStorageStats, loadOauthStatus]);

  useEffect(() => {
    if (!open || oauthRefreshNonce === 0) return;
    void loadOauthStatus();
  }, [open, oauthRefreshNonce, loadOauthStatus]);

  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg) return;
    if (open && !dlg.open) {
      setFeedback(null);
      dlg.showModal();
    } else if (!open && dlg.open) {
      dlg.close();
    }
  }, [open]);

  // Light-dismiss fallback where <dialog closedby="any"> is unsupported
  useEffect(() => {
    const dlg = dialogRef.current;
    if (!dlg || "closedBy" in HTMLDialogElement.prototype) return;
    let pressedOutside = false;
    const isOutside = (e: PointerEvent) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    const onDown = (e: PointerEvent) => {
      pressedOutside = isOutside(e);
    };
    const onUp = (e: PointerEvent) => {
      if (pressedOutside && isOutside(e)) dlg.close();
    };
    dlg.addEventListener("pointerdown", onDown);
    dlg.addEventListener("pointerup", onUp);
    return () => {
      dlg.removeEventListener("pointerdown", onDown);
      dlg.removeEventListener("pointerup", onUp);
    };
  }, []);

  const handleLlmProviderChange = (next: LlmProvider) => {
    setLlmProvider(next);
    setLlmModel(DEFAULT_LLM_MODELS[next]);
  };

  const handleImageProviderChange = (next: ImageProvider) => {
    setImageProvider(next);
    setImageModel(DEFAULT_IMAGE_MODELS[next]);
  };

  const buildSettingsPayload = (): Partial<AppSettings> => ({
    llm_provider: llmProvider,
    llm_model: llmModel.trim() || DEFAULT_LLM_MODELS[llmProvider],
    agy_cli_path: agyCliPath.trim(),
    image_provider: imageProvider,
    image_model: imageModel.trim() || DEFAULT_IMAGE_MODELS[imageProvider],
    gemini_api_key: geminiKey.trim(),
    openai_api_key: openaiKey.trim(),
    openai_base_url: openaiBaseUrl.trim() || "https://api.openai.com/v1",
    anthropic_api_key: anthropicKey.trim(),
    pexels_api_key: pexelsKey.trim(),
    pixabay_api_key: pixabayKey.trim(),
    whisper_model: whisperModel,
    whisper_language: whisperLanguage,
    asr_engine: asrEngine,
    youtube_oauth_token: youtubeOauthToken.trim(),
    publish_webhook_url: publishWebhookUrl.trim(),
    youtube_client_id: youtubeClientId.trim(),
    youtube_client_secret: youtubeClientSecret.trim(),
    tiktok_client_key: tiktokClientKey.trim(),
    tiktok_client_secret: tiktokClientSecret.trim(),
    // key stays in Electron safeStorage, never backend settings
    meta_app_secret: metaAppSecret.trim(),
    watch_folder_enabled: watchFolderEnabled,
    watch_folder_path: watchFolderPath.trim(),
    watch_folder_auto_render_top_n: watchFolderAutoRenderTopN,
  });

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault(); setSaving(true); setFeedback(null);
    try {
      if (youtubeDataKey && window.klipdeskDesktop?.setYouTubeApiKey) { await window.klipdeskDesktop.setYouTubeApiKey(youtubeDataKey); setYoutubeDataKey(""); }
      const payload = buildSettingsPayload(); delete payload.youtube_data_api_key_encrypted;
      const updated = await api.updateSettings(payload); onSaved(updated); void loadOauthStatus(); setFeedback({kind:"ok",text:"Pengaturan disimpan."});
    } catch (err) { setFeedback({kind:"error",text:err instanceof Error?err.message:"Gagal menyimpan pengaturan."}); } finally { setSaving(false); }
  };

  const handleTest = async () => {
    setTesting(true);
    setFeedback(null);
    try {
      // Save current form values first before testing
      const updated = await api.updateSettings(buildSettingsPayload());
      onSaved(updated);
      const res = await api.testSettings();
      setFeedback({
        kind: "ok",
        text: `Koneksi berhasil: ${res.provider} (${res.model}) siap dipakai.`,
      });
    } catch (err) {
      setFeedback({ kind: "error", text: err instanceof Error ? err.message : "Uji koneksi gagal." });
    } finally {
      setTesting(false);
    }
  };

  const hasFormClientConfigForProvider = (provider: OAuthProvider): boolean => {
    if (provider === "youtube") {
      return Boolean(
        youtubeClientId.trim() && (youtubeClientSecret.trim() || settings?.has_youtube_client_secret),
      );
    }
    if (provider === "tiktok") {
      return Boolean(
        tiktokClientKey.trim() && (tiktokClientSecret.trim() || settings?.has_tiktok_client_secret),
      );
    }
    if (provider === "instagram" || provider === "facebook") {
      return Boolean(metaAppId.trim() && (metaAppSecret.trim() || settings?.has_meta_app_secret));
    }
    return false;
  };

  const [lastCopiedOauthUrl, setLastCopiedOauthUrl] = useState<{ label: string; url: string } | null>(null);

  const handleConnectOAuth = async (provider: OAuthProvider, copyOnly = false) => {
    const meta = OAUTH_PLATFORM_META.find((m) => m.provider === provider);
    const label = meta?.label || provider;
    const status = oauthStatuses.find((s) => s.provider === provider);

    if (!status?.has_client_config && !hasFormClientConfigForProvider(provider)) {
      setOauthFeedback({
        kind: "error",
        text: `Client ID dan Secret untuk ${label} belum diisi. Buka panel Konfigurasi OAuth App di bawah, isi kredensial, lalu klik Simpan Pengaturan terlebih dahulu.`,
      });
      return;
    }

    setBusyOauthProvider(provider);
    setOauthFeedback(null);
    setLastCopiedOauthUrl(null);
    try {
      if (!status?.has_client_config && hasFormClientConfigForProvider(provider)) {
        const updated = await api.updateSettings(buildSettingsPayload());
        onSaved(updated);
      }
      const res = await api.startOAuth(provider);
      if (copyOnly) {
        let copied = false;
        try {
          if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(res.auth_url);
            copied = true;
          }
        } catch {
          copied = false;
        }
        setLastCopiedOauthUrl({ label, url: res.auth_url });
        setOauthFeedback({
          kind: "ok",
          text: copied
            ? `Link login ${label} disalin ke clipboard. Tempel di browser atau jendela Incognito yang sesuai akun Anda.`
            : `Link login ${label} siap disalin di kotak bawah. Tempel di browser atau jendela Incognito yang sesuai akun Anda.`,
        });
      } else {
        if (window.klipdeskDesktop?.openExternal) {
          await window.klipdeskDesktop.openExternal(res.auth_url);
        } else {
          window.open(res.auth_url, "_blank", "noopener,noreferrer");
        }
        setOauthFeedback({
          kind: "ok",
          text: `Halaman otorisasi ${label} dibuka di browser. Selesaikan izin akun dan status akan terbarui otomatis.`,
        });
      }
    } catch (err) {
      setOauthFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : `Gagal memulai koneksi OAuth ${label}.`,
      });
    } finally {
      setBusyOauthProvider(null);
    }
  };

  const handleDisconnectOAuth = async (provider: OAuthProvider) => {
    const meta = OAUTH_PLATFORM_META.find((m) => m.provider === provider);
    const label = meta?.label || provider;
    setBusyOauthProvider(provider);
    setOauthFeedback(null);
    try {
      await api.disconnectOAuth(provider);
      await loadOauthStatus();
      setOauthFeedback({
        kind: "ok",
        text: `Koneksi akun ${label} diputuskan.`,
      });
    } catch (err) {
      setOauthFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : `Gagal memutuskan koneksi ${label}.`,
      });
    } finally {
      setBusyOauthProvider(null);
    }
  };

  const handlePickWatchFolder = async () => {
    if (!window.klipdeskDesktop?.pickFolder) {
      setFeedback({
        kind: "error",
        text: "Pemilih folder otomatis tersedia di aplikasi desktop. Ketik path folder secara manual.",
      });
      return;
    }
    const picked = await window.klipdeskDesktop.pickFolder();
    if (picked) {
      setWatchFolderPath(picked);
    }
  };

  const handleCheckUpdates = async () => {
    if (!window.klipdeskDesktop?.checkUpdates) {
      setUpdateStatusMsg("Pemeriksaan pembaruan otomatis tersedia pada aplikasi desktop KlipDesk.");
      return;
    }
    setCheckingUpdates(true);
    setUpdateStatusMsg(null);
    try {
      const res = await window.klipdeskDesktop.checkUpdates();
      setUpdateStatusMsg(`${res.message} (v${res.version} - ${res.status})`);
    } catch (err) {
      setUpdateStatusMsg(err instanceof Error ? err.message : "Gagal memeriksa pembaruan aplikasi.");
    } finally {
      setCheckingUpdates(false);
    }
  };

  const handleCleanupStorage = async () => {
    if (deleteExports) {
      const confirmed = window.confirm(
        "Hapus juga seluruh file MP4 hasil render dari semua proyek? Video sumber dan transkrip tetap aman.",
      );
      if (!confirmed) return;
    }
    setCleaningStorage(true);
    setFeedback(null);
    try {
      const res = await api.cleanupStorage({
        delete_audio_wavs: true,
        delete_unused_watermarks: true,
        delete_temp_renders: true,
        delete_exports: deleteExports,
      });
      await loadStorageStats();
      setDeleteExports(false);
      const freedText = formatBytes(res.freed_bytes);
      setFeedback({
        kind: "ok",
        text:
          res.removed_files > 0
            ? `Pembersihan selesai: ${freedText} dibebaskan (${res.removed_files} file dihapus).`
            : "Penyimpanan sudah bersih. Tidak ada cache audio atau file temp berlebih.",
      });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof Error ? err.message : "Gagal membersihkan cache penyimpanan.",
      });
    } finally {
      setCleaningStorage(false);
    }
  };

  const totalExportsBytes = storageStats
    ? (storageStats.exports_bytes ?? storageStats.projects.reduce((s, p) => s + p.exports_bytes, 0))
    : 0;

  return (
    <dialog
      ref={dialogRef}
      className="app-dialog"
      aria-labelledby="settings-dialog-title"
      {...({ closedby: "any" } as Record<string, string>)}
      onClose={() => {
        if (dialogRef.current) dialogRef.current.returnValue = "";
        onClose();
      }}
    >
      <div className="dialog-head">
        <h2 id="settings-dialog-title">Pengaturan AI & Whisper Lokal</h2>
        <button type="button" className="btn btn-ghost btn-sm" onClick={() => dialogRef.current?.close()}>
          Tutup
        </button>
      </div>

      <form onSubmit={handleSave}>
        <div className="dialog-body">
          {feedback && (
            <div className={feedback.kind === "error" ? "banner-notice banner-error" : "export-ready-box"} role="status">
              <span>{feedback.text}</span>
            </div>
          )}
          <section className="dialog-section"><h3>YouTube Data API</h3><label className="field-label" htmlFor="youtube-data-key">API key</label><input id="youtube-data-key" type="password" className="text-input mono" value={youtubeDataKey} onChange={e=>setYoutubeDataKey(e.target.value)} placeholder="AIza..." autoComplete="new-password"/><div className="field-row"><button type="button" className="btn btn-sm" onClick={()=>void window.klipdeskDesktop?.testYouTubeApiKey?.().then(()=>setFeedback({kind:"ok",text:"YouTube API key terkonfigurasi."})).catch(e=>setFeedback({kind:"error",text:e.message}))}>Test koneksi</button><button type="button" className="btn btn-sm" onClick={()=>void window.klipdeskDesktop?.clearYouTubeApiKey?.().then(()=>setFeedback({kind:"ok",text:"API key dihapus."}))}>Hapus key</button></div></section>

          <section className="dialog-section">
            <h3>1. Analisis Konteks & Penilaian Klip (LLM)</h3>
            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="set-llm-provider">
                  Provider LLM
                </label>
                <select
                  id="set-llm-provider"
                  className="select-input"
                  value={llmProvider}
                  onChange={(e) => handleLlmProviderChange(e.target.value as LlmProvider)}
                  autoFocus
                >
                  <option value="antigravity_cli">Antigravity CLI Lokal (agy, tanpa API key)</option>
                  <option value="gemini">Google Gemini API</option>
                  <option value="openai">OpenAI / Compatible API</option>
                  <option value="anthropic">Anthropic Claude API</option>
                </select>
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="set-llm-model">
                  Model ID
                </label>
                {llmProvider === "antigravity_cli" ? (
                  <select
                    id="set-llm-model"
                    className="select-input mono"
                    value={llmModel}
                    onChange={(e) => setLlmModel(e.target.value)}
                  >
                    {AGY_MODEL_PRESETS.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.label}
                      </option>
                    ))}
                    {!AGY_MODEL_PRESETS.some((m) => m.id === llmModel) && (
                      <option value={llmModel}>{llmModel}</option>
                    )}
                  </select>
                ) : (
                  <input
                    id="set-llm-model"
                    type="text"
                    className="text-input mono"
                    value={llmModel}
                    onChange={(e) => setLlmModel(e.target.value)}
                    placeholder="gemini-2.5-flash"
                  />
                )}
              </div>
            </div>
            {llmProvider === "antigravity_cli" && (
              <div className="field-group">
                <label className="field-label" htmlFor="set-agy-path">
                  Path Binary agy (opsional, terdeteksi:{" "}
                  <span className="mono">{settings?.agy_cli_resolved || "tidak ditemukan"}</span>)
                </label>
                <input
                  id="set-agy-path"
                  type="text"
                  className="text-input mono"
                  value={agyCliPath}
                  onChange={(e) => setAgyCliPath(e.target.value)}
                  placeholder="/Users/andi/.local/bin/agy"
                />
                <span className="field-hint">
                  Memanggil terminal agy lokal (--print) langsung memakai akun Antigravity Anda tanpa perlu API key.
                </span>
              </div>
            )}
          </section>

          <section className="dialog-section">
            <h3>2. Generator Visual B-Roll AI</h3>
            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="set-img-provider">
                  Provider Gambar B-Roll
                </label>
                <select
                  id="set-img-provider"
                  className="select-input"
                  value={imageProvider}
                  onChange={(e) => handleImageProviderChange(e.target.value as ImageProvider)}
                >
                  <option value="antigravity_cli">Antigravity CLI Lokal (agy / Nano Banana, tanpa API key)</option>
                  <option value="gemini">Google Gemini / Imagen API</option>
                  <option value="openai">OpenAI Image API (gpt-image-1 / dall-e-3)</option>
                </select>
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="set-img-model">
                  Model Gambar
                </label>
                <input
                  id="set-img-model"
                  type="text"
                  className="text-input mono"
                  value={imageModel}
                  onChange={(e) => setImageModel(e.target.value)}
                  disabled={imageProvider === "antigravity_cli"}
                  placeholder="nano-banana"
                />
              </div>
            </div>
            <span className="field-hint">
              {imageProvider === "antigravity_cli"
                ? "Menggunakan subagent image-generator (Nano Banana) bawaan Antigravity CLI lokal Anda tanpa perlu API key."
                : "Gemini API mendukung gemini-2.5-flash-image atau imagen-3.0-generate-002. OpenAI mendukung gpt-image-1 atau dall-e-3."}
            </span>
          </section>

          <section className="dialog-section">
            <h3>3. API Keys (Tersimpan Lokal di Mesin Ini)</h3>
            <div className="field-group">
              <label className="field-label" htmlFor="set-gemini-key">
                Gemini API Key {settings?.has_gemini_key ? "(tersimpan)" : ""}
              </label>
              <input
                id="set-gemini-key"
                type="password"
                className="text-input mono"
                value={geminiKey}
                onChange={(e) => setGeminiKey(e.target.value)}
                placeholder="AIza..."
                autoComplete="off"
              />
            </div>

            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="set-openai-key">
                  OpenAI API Key {settings?.has_openai_key ? "(tersimpan)" : ""}
                </label>
                <input
                  id="set-openai-key"
                  type="password"
                  className="text-input mono"
                  value={openaiKey}
                  onChange={(e) => setOpenaiKey(e.target.value)}
                  placeholder="sk-..."
                  autoComplete="off"
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="set-openai-url">
                  OpenAI Base URL (opsional)
                </label>
                <input
                  id="set-openai-url"
                  type="url"
                  className="text-input mono"
                  value={openaiBaseUrl}
                  onChange={(e) => setOpenaiBaseUrl(e.target.value)}
                  placeholder="https://api.openai.com/v1"
                />
              </div>
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="set-anthropic-key">
                Anthropic Claude API Key {settings?.has_anthropic_key ? "(tersimpan)" : ""}
              </label>
              <input
                id="set-anthropic-key"
                type="password"
                className="text-input mono"
                value={anthropicKey}
                onChange={(e) => setAnthropicKey(e.target.value)}
                placeholder="sk-ant-..."
                autoComplete="off"
              />
            </div>

            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="set-pexels-key">
                  Pexels API Key (opsional) {settings?.has_pexels_key ? "(tersimpan)" : ""}
                </label>
                <input
                  id="set-pexels-key"
                  type="password"
                  className="text-input mono"
                  value={pexelsKey}
                  onChange={(e) => setPexelsKey(e.target.value)}
                  placeholder="Kunci API Pexels gratis..."
                  autoComplete="off"
                />
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="set-pixabay-key">
                  Pixabay API Key (opsional) {settings?.has_pixabay_key ? "(tersimpan)" : ""}
                </label>
                <input
                  id="set-pixabay-key"
                  type="password"
                  className="text-input mono"
                  value={pixabayKey}
                  onChange={(e) => setPixabayKey(e.target.value)}
                  placeholder="Kunci API Pixabay gratis..."
                  autoComplete="off"
                />
              </div>
            </div>
            <span className="field-hint">
              Pexels atau Pixabay API key bersifat opsional, digunakan untuk mengunduh Stock Video HD gratis saat B-Roll
              menggunakan sumber Stock Video.
            </span>
          </section>

          <section className="dialog-section">
            <h3>4. Transkripsi Whisper Lokal (Gratis di Mesin Ini)</h3>
            <div className="field-group">
              <label className="field-label" htmlFor="set-asr-engine">
                ASR Engine (Akselerasi Transkripsi)
              </label>
              <select
                id="set-asr-engine"
                className="select-input"
                value={asrEngine}
                onChange={(e) => setAsrEngine(e.target.value as AsrEngine)}
              >
                <option value="auto">Otomatis (pilih MLX di Apple Silicon atau faster-whisper CPU)</option>
                <option value="mlx-whisper">mlx-whisper (Apple Silicon GPU/Metal, tercepat di Mac M-Series)</option>
                <option value="faster-whisper">faster-whisper (CPU universal, stabil untuk semua mesin)</option>
              </select>
            </div>
            <div className="two-col">
              <div className="field-group">
                <label className="field-label" htmlFor="set-whisper-model">
                  Ukuran Model Whisper
                </label>
                <select
                  id="set-whisper-model"
                  className="select-input"
                  value={whisperModel}
                  onChange={(e) => setWhisperModel(e.target.value as WhisperModel)}
                >
                  <option value="tiny">tiny (tercepat, akurasi dasar)</option>
                  <option value="base">base (cepat)</option>
                  <option value="small">small (seimbang untuk ID & EN)</option>
                  <option value="medium">medium (akurasi tinggi)</option>
                  <option value="large-v3">large-v3 (akurasi maksimal, lebih lambat)</option>
                </select>
              </div>
              <div className="field-group">
                <label className="field-label" htmlFor="set-whisper-lang">
                  Bahasa Video
                </label>
                <select
                  id="set-whisper-lang"
                  className="select-input"
                  value={whisperLanguage}
                  onChange={(e) => setWhisperLanguage(e.target.value as WhisperLanguage)}
                >
                  <option value="auto">Deteksi otomatis</option>
                  <option value="id">Bahasa Indonesia</option>
                  <option value="en">English</option>
                </select>
              </div>
            </div>
          </section>

          <section className="dialog-section">
            <div className="panel-header-row">
              <h3>5. Penyimpanan Lokal (Storage Manager)</h3>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => void loadStorageStats()}
                disabled={loadingStorage || cleaningStorage}
              >
                {loadingStorage ? "Memuat..." : "Muat Ulang"}
              </button>
            </div>

            {storageError ? (
              <div className="banner-notice banner-error" role="alert">
                <span>{storageError}</span>
              </div>
            ) : loadingStorage && !storageStats ? (
              <span className="field-hint">Menghitung pemakaian disk lokal...</span>
            ) : storageStats ? (
              <>
                <div
                  className="storage-stats-grid"
                  style={{ gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))" }}
                >
                  <div className="storage-stat-tile">
                    <span className="field-hint">Total Disk Terpakai</span>
                    <strong className="mono">{formatBytes(storageStats.total_bytes)}</strong>
                  </div>
                  <div className="storage-stat-tile">
                    <span className="field-hint">Hasil Render (Exports)</span>
                    <strong className="mono">{formatBytes(totalExportsBytes)}</strong>
                  </div>
                  <div className="storage-stat-tile">
                    <span className="field-hint">Cache Audio WAV</span>
                    <strong className="mono">{formatBytes(storageStats.audio_wav_bytes)}</strong>
                  </div>
                  <div className="storage-stat-tile">
                    <span className="field-hint">Temp Render</span>
                    <strong className="mono">{formatBytes(storageStats.temp_render_bytes)}</strong>
                  </div>
                </div>
                <span className="field-hint">
                  Proyek ({storageStats.projects.length}): {formatBytes(storageStats.projects_bytes)} | BGM:{" "}
                  {formatBytes(storageStats.bgm_bytes)} | Watermark: {formatBytes(storageStats.watermarks_bytes)}
                </span>
              </>
            ) : (
              <span className="field-hint">Statistik penyimpanan belum tersedia.</span>
            )}

            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={deleteExports}
                onChange={(e) => setDeleteExports(e.target.checked)}
                disabled={cleaningStorage || loadingStorage}
              />
              <span>Ikut hapus semua file hasil render MP4 (exports)</span>
            </label>

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <button
                type="button"
                className={`btn btn-sm ${deleteExports ? "btn-danger" : ""}`}
                onClick={() => void handleCleanupStorage()}
                disabled={cleaningStorage || loadingStorage}
              >
                {cleaningStorage
                  ? "Membersihkan..."
                  : deleteExports
                    ? "Bersihkan Cache & Hasil Render MP4"
                    : "Bersihkan Cache Audio & Temp"}
              </button>
              {window.klipdeskDesktop?.openLogsFolder && (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => void window.klipdeskDesktop?.openLogsFolder?.()}
                >
                  Buka Folder Log
                </button>
              )}
            </div>
            <span className="field-hint">
              Menghapus file audio.wav proyek yang transkripnya sudah selesai, logo watermark tak terpakai, serta folder
              render sementara. Video sumber dan transkrip selalu aman; hasil export MP4 hanya dihapus jika kotak di atas
              dicentang.
            </span>
          </section>

          <section className="dialog-section">
            <div className="panel-header-row">
              <h3>6. Direct Publish & Koneksi OAuth 1-Klik</h3>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => void loadOauthStatus()}
                disabled={loadingOauth || busyOauthProvider !== null}
              >
                {loadingOauth ? "Memuat..." : "Muat Ulang"}
              </button>
            </div>

            {oauthFeedback && (
              <div
                className={oauthFeedback.kind === "error" ? "banner-notice banner-error" : "export-ready-box"}
                role="status"
                style={{ display: "flex", flexDirection: "column", gap: 6 }}
              >
                <span style={{ fontSize: 12.5 }}>{oauthFeedback.text}</span>
                {lastCopiedOauthUrl && (
                  <input
                    type="text"
                    readOnly
                    className="text-input mono"
                    value={lastCopiedOauthUrl.url}
                    aria-label={`Link otorisasi ${lastCopiedOauthUrl.label}`}
                    onFocus={(e) => e.currentTarget.select()}
                    onClick={(e) => e.currentTarget.select()}
                    style={{ fontSize: 11.5 }}
                  />
                )}
              </div>
            )}

            <div className="oauth-cards-grid">
              {OAUTH_PLATFORM_META.map((item) => {
                const st = oauthStatuses.find((s) => s.provider === item.provider);
                const connected = Boolean(st?.connected);
                const isBusy = busyOauthProvider === item.provider;
                return (
                  <div key={item.provider} className="oauth-card">
                    <div className="oauth-card-head">
                      <strong>{item.label}</strong>
                      <span className={`oauth-status-badge mono ${connected ? "connected" : ""}`}>
                        {connected ? "Terhubung" : "Belum Terhubung"}
                      </span>
                    </div>
                    <span className="field-hint">
                      {connected
                        ? st?.account_name
                          ? `Akun: ${st.account_name}`
                          : "Siap untuk Direct Publish"
                        : st?.has_client_config
                          ? `${item.subtitle} (siap dihubungkan)`
                          : `${item.subtitle} (perlu Client ID/Secret)`}
                    </span>
                    <div className="oauth-card-actions">
                      {connected ? (
                        <button
                          type="button"
                          className="btn btn-danger btn-xs"
                          disabled={isBusy}
                          onClick={() => void handleDisconnectOAuth(item.provider)}
                        >
                          {isBusy ? "Memutuskan..." : "Putuskan"}
                        </button>
                      ) : (
                        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                          <button
                            type="button"
                            className="btn btn-primary btn-xs"
                            disabled={isBusy}
                            onClick={() => void handleConnectOAuth(item.provider, false)}
                          >
                            {isBusy ? "Membuka..." : "Hubungkan 1-Klik"}
                          </button>
                          <button
                            type="button"
                            className="btn btn-xs"
                            disabled={isBusy}
                            onClick={() => void handleConnectOAuth(item.provider, true)}
                            title="Buat dan salin link login OAuth untuk ditempel di browser atau jendela Incognito"
                          >
                            Salin Link
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>

            <details className="oauth-config-details">
              <summary>Konfigurasi OAuth App (Client ID & Secret)</summary>
              <div className="oauth-config-body">
                <div className="two-col">
                  <div className="field-group">
                    <label className="field-label" htmlFor="set-yt-client-id">
                      YouTube Client ID
                    </label>
                    <input
                      id="set-yt-client-id"
                      type="text"
                      className="text-input mono"
                      value={youtubeClientId}
                      onChange={(e) => setYoutubeClientId(e.target.value)}
                      placeholder="xxxx.apps.googleusercontent.com"
                      autoComplete="off"
                    />
                  </div>
                  <div className="field-group">
                    <div className="panel-header-row">
                      <label className="field-label" htmlFor="set-yt-client-secret">
                        YouTube Client Secret
                      </label>
                      {settings?.has_youtube_client_secret && (
                        <span className="status-badge-pill is-ready mono">Tersimpan</span>
                      )}
                    </div>
                    <input
                      id="set-yt-client-secret"
                      type="password"
                      className="text-input mono"
                      value={youtubeClientSecret}
                      onChange={(e) => setYoutubeClientSecret(e.target.value)}
                      placeholder="GOCSPX-..."
                      autoComplete="off"
                    />
                  </div>
                </div>

                <div className="two-col">
                  <div className="field-group">
                    <label className="field-label" htmlFor="set-tt-client-key">
                      TikTok Client Key
                    </label>
                    <input
                      id="set-tt-client-key"
                      type="text"
                      className="text-input mono"
                      value={tiktokClientKey}
                      onChange={(e) => setTiktokClientKey(e.target.value)}
                      placeholder="aw..."
                      autoComplete="off"
                    />
                  </div>
                  <div className="field-group">
                    <div className="panel-header-row">
                      <label className="field-label" htmlFor="set-tt-client-secret">
                        TikTok Client Secret
                      </label>
                      {settings?.has_tiktok_client_secret && (
                        <span className="status-badge-pill is-ready mono">Tersimpan</span>
                      )}
                    </div>
                    <input
                      id="set-tt-client-secret"
                      type="password"
                      className="text-input mono"
                      value={tiktokClientSecret}
                      onChange={(e) => setTiktokClientSecret(e.target.value)}
                      placeholder="Client secret TikTok..."
                      autoComplete="off"
                    />
                  </div>
                </div>

                <div className="two-col">
                  <div className="field-group">
                    <label className="field-label" htmlFor="set-meta-app-id">
                      Meta App ID (Instagram & Facebook)
                    </label>
                    <input
                      id="set-meta-app-id"
                      type="text"
                      className="text-input mono"
                      value={metaAppId}
                      onChange={(e) => setMetaAppId(e.target.value)}
                      placeholder="123456789012345"
                      autoComplete="off"
                    />
                  </div>
                  <div className="field-group">
                    <div className="panel-header-row">
                      <label className="field-label" htmlFor="set-meta-app-secret">
                        Meta App Secret (Instagram & Facebook)
                      </label>
                      {settings?.has_meta_app_secret && (
                        <span className="status-badge-pill is-ready mono">Tersimpan</span>
                      )}
                    </div>
                    <input
                      id="set-meta-app-secret"
                      type="password"
                      className="text-input mono"
                      value={metaAppSecret}
                      onChange={(e) => setMetaAppSecret(e.target.value)}
                      placeholder="App secret Meta..."
                      autoComplete="off"
                    />
                  </div>
                </div>

                <span className="field-hint mono">
                  Redirect URI: YouTube/TikTok = http://127.0.0.1:8000/api/oauth/&lt;provider&gt;/callback | Instagram & Facebook = https://andiii-sa.github.io/klipdesk/oauth-callback.html
                </span>
              </div>
            </details>

            <div className="field-group">
              <label className="field-label" htmlFor="set-publish-webhook">
                Publish Webhook URL (Zapier / Make / n8n)
              </label>
              <input
                id="set-publish-webhook"
                type="url"
                className="text-input mono"
                value={publishWebhookUrl}
                onChange={(e) => setPublishWebhookUrl(e.target.value)}
                placeholder="https://hooks.zapier.com/hooks/catch/..."
              />
              <span className="field-hint">
                Mengirim metadata klip, caption, hashtag, dan lokasi MP4 untuk otomatisasi publish ke TikTok,
                Instagram Reels, dan Facebook Reels.
              </span>
            </div>

            <div className="field-group">
              <div className="panel-header-row">
                <label className="field-label" htmlFor="set-yt-oauth-token">
                  YouTube OAuth Access Token (Fallback Manual)
                </label>
                {settings?.has_youtube_token && (
                  <span className="status-badge-pill is-ready mono">Tersimpan</span>
                )}
              </div>
              <input
                id="set-yt-oauth-token"
                type="password"
                className="text-input mono"
                value={youtubeOauthToken}
                onChange={(e) => setYoutubeOauthToken(e.target.value)}
                placeholder="ya29...."
                autoComplete="off"
              />
              <span className="field-hint">
                Opsional sebagai cadangan jika tidak memakai koneksi OAuth 1-Klik YouTube di atas.
              </span>
            </div>
          </section>

          <section className="dialog-section">
            <h3>7. Watch Folder Auto-Pilot</h3>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={watchFolderEnabled}
                onChange={(e) => setWatchFolderEnabled(e.target.checked)}
              />
              <span>Aktifkan Watch Folder (proses otomatis saat ada file video baru)</span>
            </label>

            <div className="field-group">
              <label className="field-label" htmlFor="set-watch-folder-path">
                Path Folder Pantauan
              </label>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <input
                  id="set-watch-folder-path"
                  type="text"
                  className="text-input mono"
                  style={{ flex: "1 1 260px" }}
                  value={watchFolderPath}
                  onChange={(e) => setWatchFolderPath(e.target.value)}
                  placeholder="/Users/nama/Movies/Podcast-Masuk"
                />
                <button type="button" className="btn btn-sm" onClick={() => void handlePickWatchFolder()}>
                  Pilih Folder...
                </button>
              </div>
            </div>

            <div className="field-group">
              <label className="field-label" htmlFor="set-watch-top-n">
                Auto-Render Top N Klip
              </label>
              <select
                id="set-watch-top-n"
                className="select-input"
                value={watchFolderAutoRenderTopN}
                onChange={(e) => setWatchFolderAutoRenderTopN(Number(e.target.value))}
              >
                <option value={0}>0 (hanya analisis, tanpa render otomatis)</option>
                <option value={1}>Top 1 klip terbaik</option>
                <option value={3}>Top 3 klip terbaik</option>
                <option value={5}>Top 5 klip terbaik</option>
              </select>
            </div>
          </section>

          <section className="dialog-section">
            <div className="panel-header-row">
              <h3>8. Runtime Desktop & Pembaruan</h3>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void handleCheckUpdates()}
                disabled={checkingUpdates}
              >
                {checkingUpdates ? "Memeriksa..." : "Cek Pembaruan"}
              </button>
            </div>

            {loadingRuntime ? (
              <span className="field-hint">Membaca informasi runtime desktop...</span>
            ) : runtimeInfo ? (
              <div className="runtime-info-grid">
                <div className="runtime-info-tile">
                  <span className="field-hint">Versi Aplikasi</span>
                  <strong className="mono">v{runtimeInfo.version}</strong>
                </div>
                <div className="runtime-info-tile">
                  <span className="field-hint">Mode Runtime</span>
                  <strong>{runtimeInfo.isPackaged ? "Standalone" : "Development"}</strong>
                </div>
                <div className="runtime-info-tile">
                  <span className="field-hint">Bundled FFmpeg</span>
                  <span className={`status-badge-pill ${runtimeInfo.bundledFfmpeg ? "is-ready" : ""}`}>
                    {runtimeInfo.bundledFfmpeg ? "Terbundel" : "Sistem Lokal"}
                  </span>
                </div>
                <div className="runtime-info-tile">
                  <span className="field-hint">Bundled Python</span>
                  <span className={`status-badge-pill ${runtimeInfo.bundledPython ? "is-ready" : ""}`}>
                    {runtimeInfo.bundledPython ? "Terbundel" : "Sistem Lokal"}
                  </span>
                </div>
              </div>
            ) : (
              <div className="runtime-info-grid">
                <div className="runtime-info-tile">
                  <span className="field-hint">Mode Runtime</span>
                  <strong>Browser / Development</strong>
                </div>
                <div className="runtime-info-tile">
                  <span className="field-hint">Versi Desktop</span>
                  <strong className="mono">{window.klipdeskDesktop?.version ? `v${window.klipdeskDesktop.version}` : "Web UI"}</strong>
                </div>
              </div>
            )}

            {updateStatusMsg && (
              <div className="export-ready-box" role="status">
                <span style={{ fontSize: 12.5 }}>{updateStatusMsg}</span>
              </div>
            )}
          </section>
        </div>

        <div className="dialog-foot">
          <button type="button" className="btn" onClick={handleTest} disabled={testing || saving}>
            {testing ? "Menguji koneksi..." : "Uji Koneksi LLM"}
          </button>
          <div style={{ display: "flex", gap: 8 }}>
            <button type="button" className="btn btn-ghost" onClick={() => dialogRef.current?.close()}>
              Batal
            </button>
            <button type="submit" className="btn btn-primary" disabled={saving || testing}>
              {saving ? "Menyimpan..." : "Simpan Pengaturan"}
            </button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
