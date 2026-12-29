import { useState } from "react";
import { api } from "../api/client";

type Video = { video_id: string; title: string; youtube_url: string; thumbnail_url?: string; channel_title: string; view_count: number; momentum_score: number; is_bookmarked?: boolean };

export function ViralRadar() {
  const [keyword, setKeyword] = useState("podcast");
  const [count, setCount] = useState("50");
  const [published, setPublished] = useState("7d");
  const [minDuration, setMinDuration] = useState("300");
  const [maxDuration, setMaxDuration] = useState("");
  const [category, setCategory] = useState("");
  const [region, setRegion] = useState("ID");
  const [videos, setVideos] = useState<Video[]>([]);
  const [rid, setRid] = useState("");
  const [sort, setSort] = useState("momentum");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const search = async () => {
    if (!keyword.trim()) return;
    setBusy(true); setError("");
    try {
      const desktop = window.klipdeskDesktop;
      if (!desktop?.refreshViralRadar) throw new Error("Viral Radar tersedia di aplikasi desktop.");
      const result = await desktop.refreshViralRadar({ keywords: [keyword.trim()], region_code: region, language_code: "id", max_results: Number(count), published_within: published, min_duration_seconds: Number(minDuration), max_duration_seconds: maxDuration ? Number(maxDuration) : undefined, category_id: category || undefined });
      let id = rid;
      if (!id) {
        const created = await fetch(`${desktop.apiBaseUrl}/api/viral-radars`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: keyword.trim(), sources: { keywords: [keyword.trim()], region_code: region, language_code: "id" }, filters: { max_results: Number(count) } }) }).then((response) => response.json());
        id = created.id; setRid(id);
      }
      await fetch(`${desktop.apiBaseUrl}/api/viral-radars/${id}/candidates`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(result) });
      setVideos(result as Video[]);
    } catch (err) { setError(err instanceof Error ? err.message : "Pencarian gagal; coba lagi."); }
    finally { setBusy(false); }
  };

  return <section className="viral-radar" aria-label="Viral Radar">
    <header className="viral-radar__header"><div><div className="viral-radar__eyebrow">DISCOVERY / YOUTUBE</div><h2>Viral Radar</h2><p>Temukan video dengan momentum tinggi sebelum masuk daftar populer.</p></div><button className="btn btn-primary viral-radar__search" disabled={busy || !keyword.trim()} onClick={() => void search()}>{busy ? "Mencari…" : "Cari Video Viral"}</button></header>
    {error && <div className="banner-notice banner-error" role="alert">{error}</div>}
    <div className="viral-radar__controls">
      <label className="viral-radar__query"><span className="field-label">Topik atau keyword</span><input className="text-input" value={keyword} onChange={(event) => setKeyword(event.target.value)} placeholder="Contoh: podcast bisnis" /></label>
      <label><span className="field-label">Hasil</span><select className="text-input" value={count} onChange={(event) => setCount(event.target.value)}>{[10, 20, 30, 50].map((n) => <option key={n}>{n}</option>)}</select></label>
      <label><span className="field-label">Terbit dalam</span><select className="text-input" value={published} onChange={(event) => setPublished(event.target.value)}>{[["1h", "1 jam"], ["6h", "6 jam"], ["24h", "24 jam"], ["7d", "7 hari"], ["30d", "30 hari"], ["all", "Semua"]].map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
      <label><span className="field-label">Urutkan</span><select className="text-input" value={sort} onChange={(event) => setSort(event.target.value)}><option value="momentum">Momentum</option><option value="newest">Terbaru</option><option value="views">Views</option></select></label>
      <label><span className="field-label">Min. durasi</span><input className="text-input" type="number" min="0" value={minDuration} onChange={(event) => setMinDuration(event.target.value)} /></label>
      <label><span className="field-label">Max. durasi</span><input className="text-input" type="number" min="0" value={maxDuration} onChange={(event) => setMaxDuration(event.target.value)} placeholder="Opsional" /></label>
      <label><span className="field-label">Region</span><input className="text-input mono" value={region} maxLength={2} onChange={(event) => setRegion(event.target.value.toUpperCase())} /></label>
      <label><span className="field-label">Kategori</span><select className="text-input" value={category} onChange={(event) => setCategory(event.target.value)}><option value="">Semua</option><option value="10">Music</option><option value="20">Gaming</option><option value="22">People & Blogs</option></select></label>
    </div>
    <div className="viral-radar__result-head"><span>{videos.length ? `${videos.length} video ditemukan` : "Belum ada hasil"}</span><span className="field-hint">Score dihitung dari kecepatan views dan engagement.</span></div>
    {videos.length === 0 ? <div className="viral-radar__empty"><strong>Mulai dari satu topik.</strong><span>Masukkan keyword, pilih filter, lalu cari video yang sedang naik.</span></div> : <div className="viral-radar__results">{videos.map((video, index) => <article key={video.video_id} className="viral-radar__item"><a className="viral-radar__thumb" href={video.youtube_url} target="_blank" rel="noreferrer">{video.thumbnail_url ? <img src={video.thumbnail_url} alt={`Thumbnail ${video.title}`} loading="lazy" /> : <span>NO PREVIEW</span>}<b>{String(index + 1).padStart(2, "0")}</b></a><div className="viral-radar__item-main"><a href={video.youtube_url} target="_blank" rel="noreferrer"><strong>{video.title}</strong></a><span className="field-hint">{video.channel_title} · {video.view_count?.toLocaleString()} views</span><div className="viral-radar__item-actions"><button className="btn btn-sm" onClick={() => void api.flagViralVideo(rid, video.video_id, { bookmark: !video.is_bookmarked })}>{video.is_bookmarked ? "Hapus bookmark" : "Bookmark"}</button><button className="btn btn-ghost btn-sm" onClick={() => void api.flagViralVideo(rid, video.video_id, { dismiss: true })}>Dismiss</button></div></div><div className="viral-radar__score"><strong>{video.momentum_score}</strong><span>momentum</span></div></article>)}</div>}
  </section>;
}
