from __future__ import annotations

import json
import os
import shutil
import stat
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from app import store
from app.config import PROJECTS_DIR
from app.models import Project

ARCHIVE_FORMAT = "klipdesk-archive"
ARCHIVE_VERSION = 1

# Media formats are already compressed; ZIP_STORED avoids wasting CPU during export.
_STORED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp4",
        ".mov",
        ".mkv",
        ".webm",
        ".m4v",
        ".avi",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".gif",
        ".mp3",
        ".aac",
        ".m4a",
        ".ogg",
        ".opus",
        ".zip",
        ".gz",
    }
)

_SKIP_FILENAMES: frozenset[str] = frozenset(
    {
        ".DS_Store",
        "Thumbs.db",
        "desktop.ini",
    }
)

_SKIP_DIRNAMES: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".cache",
        "tmp",
    }
)

# Safety bounds against archive bombs / malformed zips
MAX_ARCHIVE_ENTRIES = 5000
MAX_METADATA_BYTES = 256 * 1024 * 1024  # 256 MB for manifest.json / project.json
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 20 * 1024 * 1024 * 1024  # 20 GB total extracted size
_COPY_CHUNK_BYTES = 1024 * 1024  # 1 MB streaming chunks


def _should_skip_file(path: Path, rel_path: Path) -> bool:
    name = path.name
    if name in _SKIP_FILENAMES:
        return True
    lower = name.lower()
    if lower.endswith((".tmp", ".part", ".ytdl", ".crdownload")) or lower.startswith("._"):
        return True
    # Avoid duplicating legacy root project.json under files/; canonical copy is archive root project.json
    if rel_path.as_posix() == "project.json":
        return True
    for part in rel_path.parts[:-1]:
        if part in _SKIP_DIRNAMES or part.endswith(".tmp"):
            return True
    return False


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0xFFFF
    return stat.S_ISLNK(mode)


def _validate_archive_entry_name(name: str) -> None:
    if not name or "\x00" in name:
        raise ValueError("Entri arsip tidak valid (kosong atau karakter null).")
    if name.startswith(("/", "\\")):
        raise ValueError(f"Path absolut tidak diizinkan dalam arsip: {name}")
    # Reject Windows drive letters like C:\ or C:/
    if len(name) >= 2 and name[1] == ":" and name[0].isalpha():
        raise ValueError(f"Path drive absolut tidak diizinkan dalam arsip: {name}")
    norm_parts = name.replace("\\", "/").split("/")
    for part in norm_parts:
        if part == "..":
            raise ValueError(f"Path traversal (Zip-Slip) terdeteksi dalam arsip: {name}")


def _allocate_unique_project_id() -> str:
    for _ in range(32):
        candidate = uuid.uuid4().hex[:10]
        if not (PROJECTS_DIR / candidate).exists() and store.get_project(candidate) is None:
            return candidate
    return uuid.uuid4().hex[:12]


def _dedupe_import_title(title: str) -> str:
    clean = (title or "Proyek Impor").strip() or "Proyek Impor"
    existing_lower = {p.title.strip().lower() for p in store.list_projects()}
    if clean.lower() not in existing_lower:
        return clean

    candidate = clean if clean.endswith("(Impor)") else f"{clean} (Impor)"
    if candidate.lower() not in existing_lower:
        return candidate

    base = clean[:-8].strip() if clean.endswith(" (Impor)") else clean
    idx = 2
    while True:
        numbered = f"{base} (Impor {idx})"
        if numbered.lower() not in existing_lower:
            return numbered
        idx += 1


def export_project_archive(project_id: str, output_path: Path) -> Path:
    """Export a full KlipDesk project (metadata, transcript, tracks, and media files) into a .klipdesk ZIP archive."""
    project = store.get_project(project_id)
    if project is None:
        raise FileNotFoundError(f"Proyek tidak ditemukan: {project_id}")

    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst.with_name(f"{dst.name}.{uuid.uuid4().hex[:6]}.tmp")

    manifest = {
        "format": ARCHIVE_FORMAT,
        "version": ARCHIVE_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "original_project_id": project.id,
        "title": project.title,
        "clip_count": len(project.clips),
    }

    pdir = PROJECTS_DIR / project.id

    try:
        with zipfile.ZipFile(tmp_dst, mode="w", allowZip64=True) as zf:
            zf.writestr(
                "manifest.json",
                json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8"),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            zf.writestr(
                "project.json",
                project.model_dump_json(indent=2).encode("utf-8"),
                compress_type=zipfile.ZIP_DEFLATED,
            )

            if pdir.exists() and pdir.is_dir():
                for root_str, dirnames, filenames in os.walk(pdir, followlinks=False):
                    # Prune skipped directories in-place
                    dirnames[:] = sorted(
                        d
                        for d in dirnames
                        if d not in _SKIP_DIRNAMES
                        and not d.endswith(".tmp")
                        and not (Path(root_str) / d).is_symlink()
                    )
                    root_path = Path(root_str)
                    for fname in sorted(filenames):
                        fpath = root_path / fname
                        if fpath.is_symlink() or not fpath.is_file():
                            continue
                        rel_path = fpath.relative_to(pdir)
                        if _should_skip_file(fpath, rel_path):
                            continue
                        arcname = f"files/{rel_path.as_posix()}"
                        ext = fpath.suffix.lower()
                        comp = zipfile.ZIP_STORED if ext in _STORED_EXTENSIONS else zipfile.ZIP_DEFLATED
                        zf.write(fpath, arcname=arcname, compress_type=comp)

        tmp_dst.replace(dst)
        return dst
    except Exception:
        tmp_dst.unlink(missing_ok=True)
        raise


def import_project_archive(archive_path: Path) -> Project:
    """Validate and import a .klipdesk archive into a brand-new project ID without overwriting existing projects."""
    src = Path(archive_path)
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(f"File arsip tidak ditemukan: {src}")
    if not zipfile.is_zipfile(src):
        raise ValueError("File bukan arsip ZIP .klipdesk yang valid.")

    with zipfile.ZipFile(src, mode="r") as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise ValueError(f"Arsip memiliki terlalu banyak file ({len(infos)} > {MAX_ARCHIVE_ENTRIES}).")

        names_set: set[str] = set()
        declared_total_bytes = 0
        for info in infos:
            _validate_archive_entry_name(info.filename)
            if _is_zip_symlink(info):
                raise ValueError(f"Symlink tidak diizinkan dalam arsip: {info.filename}")
            declared_total_bytes += max(0, int(info.file_size))
            if declared_total_bytes > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ValueError("Ukuran arsip terkompresi melebihi batas keamanan.")
            names_set.add(info.filename)

        if "manifest.json" not in names_set or "project.json" not in names_set:
            raise ValueError("Arsip .klipdesk tidak lengkap (manifest.json atau project.json hilang).")

        manifest_info = zf.getinfo("manifest.json")
        project_info = zf.getinfo("project.json")
        if manifest_info.file_size > MAX_METADATA_BYTES or project_info.file_size > MAX_METADATA_BYTES:
            raise ValueError("Metadata manifest.json atau project.json melebihi batas ukuran aman.")

        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"Gagal membaca manifest.json: {exc}") from exc

        if not isinstance(manifest, dict) or manifest.get("format") != ARCHIVE_FORMAT:
            raise ValueError("Format arsip tidak dikenal (bukan klipdesk-archive).")

        try:
            raw_project = json.loads(zf.read("project.json").decode("utf-8"))
            project = Project(**raw_project)
        except Exception as exc:
            raise ValueError(f"Gagal memvalidasi project.json: {exc}") from exc

        new_id = _allocate_unique_project_id()
        project.id = new_id
        project.title = _dedupe_import_title(project.title)

        dest_dir = PROJECTS_DIR / new_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_resolved = dest_dir.resolve()

        total_written = 0
        try:
            for info in infos:
                fname = info.filename.replace("\\", "/")
                if not fname.startswith("files/"):
                    continue
                rel_str = fname[len("files/") :]
                if not rel_str or rel_str.endswith("/"):
                    continue
                # Skip legacy root project.json if present in files/
                if rel_str == "project.json":
                    continue

                rel_path = Path(rel_str)
                if rel_path.is_absolute() or ".." in rel_path.parts:
                    raise ValueError(f"Path tidak aman (Zip-Slip) terdeteksi: {info.filename}")

                target = (dest_dir / rel_path).resolve()
                if not target.is_relative_to(dest_resolved):
                    raise ValueError(f"Path keluar dari direktori tujuan (Zip-Slip): {info.filename}")

                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src_stream, open(target, "wb") as dst_stream:
                    while True:
                        chunk = src_stream.read(_COPY_CHUNK_BYTES)
                        if not chunk:
                            break
                        total_written += len(chunk)
                        if total_written > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                            raise ValueError("Ukuran ekstraksi arsip melebihi batas keamanan.")
                        dst_stream.write(chunk)

            # Save via store so SQLite WAL, transcript.json, and tracks/*.json stay 100% consistent
            saved = store.save_project(project)
            return saved
        except Exception:
            shutil.rmtree(dest_dir, ignore_errors=True)
            raise
