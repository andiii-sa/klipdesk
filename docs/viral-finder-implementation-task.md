Implement Viral Radar per docs/viral-finder-spec.md in the current KlipDesk repository.

Scope: end-to-end Viral Radar only. Use YouTube Data API v3 public metadata. Defaults: Podcast Indonesia, keyword podcast, region ID, language id, all categories, published within 7 days, minimum duration 300 seconds, no maximum, manual refresh only. Limits: 5 active radars, 10 keywords per radar, 50 results per keyword.

Implement metadata candidates, metric snapshots retained until user deletes history, Momentum Score default sorting plus newest/views alternatives, bookmark/dismiss, delete-history with confirmation, manual refresh, quota guard, bounded retries, and cached data when refresh fails.

Add Settings form for YouTube API key: masked input, save, test connection, configured status, delete key. Store securely via existing Electron safeStorage/macOS Keychain bridge. Never expose key in frontend bundle, logs, SQLite plaintext, repository, or data/settings.json plaintext.

Do not implement scheduler, CSV export, OAuth, transcript, download, rendering, LLM, or publishing. Reuse existing patterns, keep changes minimal, migrate callers. Update docs only if required.

Evidence required: relevant backend/frontend tests and builds; smoke behavior without real API key where possible; verify secure key path and errors; report files, checks, blockers.
Placement: this machine (local), because the user asked to implement in the current project.