#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROOT_DIR="$(cd "$DESKTOP_DIR/.." && pwd)"
VENDOR_DIR="$DESKTOP_DIR/vendor"
BACKEND_VENV="$ROOT_DIR/backend/.venv"

STAGE_FFMPEG=1
STAGE_PYTHON=1
CLEAN_ALL=0

usage() {
  cat <<'EOF'
Usage: desktop/scripts/stage-standalone.sh [options]

Menyiapkan runtime mandiri macOS di desktop/vendor/:
  - desktop/vendor/bin/{ffmpeg,ffprobe} + desktop/vendor/lib/*.dylib (relocatable + ad-hoc signed)
  - desktop/vendor/python-runtime/ (Python 3.12 + stdlib + site-packages, relocatable + ad-hoc signed)

Options:
  --ffmpeg-only   Hanya stage & verifikasi FFmpeg/FFprobe relocatable
  --python-only   Hanya stage & verifikasi Python runtime mandiri
  --clean         Hapus seluruh desktop/vendor/ sebelum staging
  -h, --help      Tampilkan bantuan ini
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ffmpeg-only)
      STAGE_FFMPEG=1
      STAGE_PYTHON=0
      shift
      ;;
    --python-only)
      STAGE_FFMPEG=0
      STAGE_PYTHON=1
      shift
      ;;
    --clean)
      CLEAN_ALL=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Opsi tidak dikenal: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: stage-standalone.sh hanya mendukung macOS (Darwin)." >&2
  exit 1
fi

HOST_PYTHON=""
for cand in "$BACKEND_VENV/bin/python3" "$(command -v python3 || true)" "/usr/bin/python3"; do
  if [[ -n "$cand" && -x "$cand" ]]; then
    HOST_PYTHON="$cand"
    break
  fi
done
if [[ -z "$HOST_PYTHON" ]]; then
  echo "ERROR: Tidak menemukan python3 untuk menjalankan skrip staging." >&2
  exit 1
fi

if [[ "$CLEAN_ALL" -eq 1 ]]; then
  echo "==> Membersihkan $VENDOR_DIR..."
  rm -rf "$VENDOR_DIR"
fi
mkdir -p "$VENDOR_DIR"

resolve_tool_bin() {
  local name="$1"
  local override="${2:-}"
  if [[ -n "$override" && -x "$override" ]]; then
    echo "$override"
    return 0
  fi
  for cand in "$(command -v "$name" || true)" "/opt/homebrew/bin/$name" "/usr/local/bin/$name"; do
    if [[ -n "$cand" && -x "$cand" ]]; then
      echo "$cand"
      return 0
    fi
  done
  return 1
}

stage_ffmpeg() {
  echo "==> [FFmpeg] Menemukan binary ffmpeg & ffprobe lokal..."
  local ffmpeg_src ffprobe_src
  ffmpeg_src="$(resolve_tool_bin ffmpeg "${KLIPDESK_FFMPEG_SRC:-}")" || {
    echo "ERROR: ffmpeg tidak ditemukan di PATH, /opt/homebrew/bin, atau /usr/local/bin." >&2
    exit 1
  }
  ffprobe_src="$(resolve_tool_bin ffprobe "${KLIPDESK_FFPROBE_SRC:-}")" || {
    echo "ERROR: ffprobe tidak ditemukan di PATH, /opt/homebrew/bin, atau /usr/local/bin." >&2
    exit 1
  }
  echo "    ffmpeg  : $ffmpeg_src"
  echo "    ffprobe : $ffprobe_src"

  rm -rf "$VENDOR_DIR/bin" "$VENDOR_DIR/lib"
  mkdir -p "$VENDOR_DIR/bin" "$VENDOR_DIR/lib"

  "$HOST_PYTHON" - "$ffmpeg_src" "$ffprobe_src" "$VENDOR_DIR" <<'PYEOF'
import glob
import os
import shutil
import stat
import subprocess
import sys
from collections import deque

ffmpeg_src, ffprobe_src, vendor_dir = sys.argv[1:4]
bin_dir = os.path.join(vendor_dir, "bin")
lib_dir = os.path.join(vendor_dir, "lib")


def run(cmd, check=True):
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def is_system_dep(dep: str) -> bool:
    return dep.startswith("/usr/lib/") or dep.startswith("/System/Library/")


def get_otool_deps(macho_path: str, is_dylib: bool):
    out = run(["otool", "-L", macho_path]).stdout.splitlines()
    deps = []
    # First line is "<path>:"
    # For a dylib, second line is usually its own install name (ID).
    start_idx = 2 if is_dylib and len(out) > 2 else 1
    for line in out[start_idx:]:
        stripped = line.strip()
        if not stripped:
            continue
        dep = stripped.split(" (", 1)[0].strip()
        if dep:
            deps.append(dep)
    return deps


def get_rpaths(macho_path: str):
    out = run(["otool", "-l", macho_path]).stdout.splitlines()
    rpaths = []
    for i, line in enumerate(out):
        if line.strip() == "cmd LC_RPATH":
            for j in range(i + 1, min(i + 6, len(out))):
                s = out[j].strip()
                if s.startswith("path "):
                    rpaths.append(s[len("path "):].split(" (", 1)[0].strip())
                    break
    return rpaths


def resolve_dep(dep: str, loader_real: str, loader_orig: str, exe_real: str):
    if dep.startswith("/"):
        if os.path.exists(dep):
            return os.path.realpath(dep)
        return None

    if dep.startswith("@loader_path/"):
        rel = dep[len("@loader_path/"):]
        for base in (os.path.dirname(loader_real), os.path.dirname(loader_orig)):
            cand = os.path.normpath(os.path.join(base, rel))
            if os.path.exists(cand):
                return os.path.realpath(cand)
        return None

    if dep.startswith("@executable_path/"):
        rel = dep[len("@executable_path/"):]
        cand = os.path.normpath(os.path.join(os.path.dirname(exe_real), rel))
        if os.path.exists(cand):
            return os.path.realpath(cand)
        return None

    if dep.startswith("@rpath/"):
        rel = dep[len("@rpath/"):]
        rpaths = get_rpaths(loader_real)
        candidates = []
        for rp in rpaths:
            if rp.startswith("@loader_path"):
                rp_exp = os.path.normpath(rp.replace("@loader_path", os.path.dirname(loader_real), 1))
            elif rp.startswith("@executable_path"):
                rp_exp = os.path.normpath(rp.replace("@executable_path", os.path.dirname(exe_real), 1))
            else:
                rp_exp = rp
            candidates.append(os.path.join(rp_exp, rel))
        candidates.extend([
            os.path.join(os.path.dirname(loader_real), rel),
            os.path.join("/opt/homebrew/lib", rel),
            os.path.join("/usr/local/lib", rel),
        ])
        for cand in candidates:
            if os.path.exists(cand):
                return os.path.realpath(cand)
        for pattern in (f"/opt/homebrew/opt/*/lib/{rel}", f"/usr/local/opt/*/lib/{rel}"):
            matches = glob.glob(pattern)
            if matches:
                return os.path.realpath(matches[0])
        return None

    return None


def copy_writable(src: str, dst: str):
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o755)


ffmpeg_real = os.path.realpath(ffmpeg_src)
ffprobe_real = os.path.realpath(ffprobe_src)
ffmpeg_dst = os.path.join(bin_dir, "ffmpeg")
ffprobe_dst = os.path.join(bin_dir, "ffprobe")
copy_writable(ffmpeg_real, ffmpeg_dst)
copy_writable(ffprobe_real, ffprobe_dst)

# Map basename -> (staged_dst, real_src_path, orig_ref_path)
collected = {}
queue = deque([
    (ffmpeg_dst, ffmpeg_real, ffmpeg_src, True, ffmpeg_real),
    (ffprobe_dst, ffprobe_real, ffprobe_src, True, ffprobe_real),
])

while queue:
    staged_path, src_real, src_orig, is_exe, exe_real = queue.popleft()
    deps = get_otool_deps(src_real, is_dylib=not is_exe)
    for dep in deps:
        if is_system_dep(dep):
            continue
        dep_base = os.path.basename(dep)
        if dep_base in collected:
            continue
        resolved = resolve_dep(dep, src_real, src_orig, exe_real)
        if not resolved:
            raise RuntimeError(f"Tidak dapat menemukan dylib '{dep}' (diperlukan oleh {src_real})")
        dst_dylib = os.path.join(lib_dir, dep_base)
        copy_writable(resolved, dst_dylib)
        collected[dep_base] = (dst_dylib, resolved, dep)
        queue.append((dst_dylib, resolved, dep, False, exe_real))

print(f"    Mengumpulkan {len(collected)} dylib non-sistem ke desktop/vendor/lib/...")

# Rewrite install names in binaries
for bin_path in (ffmpeg_dst, ffprobe_dst):
    deps = get_otool_deps(bin_path, is_dylib=False)
    for dep in deps:
        if is_system_dep(dep):
            continue
        new_ref = f"@executable_path/../lib/{os.path.basename(dep)}"
        if dep != new_ref:
            run(["install_name_tool", "-change", dep, new_ref, bin_path])

# Rewrite IDs and install names in dylibs
for base, (dylib_path, _, _) in sorted(collected.items()):
    run(["install_name_tool", "-id", f"@loader_path/{base}", dylib_path])
    deps = get_otool_deps(dylib_path, is_dylib=True)
    for dep in deps:
        if is_system_dep(dep):
            continue
        new_ref = f"@loader_path/{os.path.basename(dep)}"
        if dep != new_ref:
            run(["install_name_tool", "-change", dep, new_ref, dylib_path])

# Ad-hoc codesign all dylibs first, then binaries (mandatory on Apple Silicon arm64)
print(f"    Menandatangani ad-hoc {len(collected)} dylib + ffmpeg/ffprobe...")
for base, (dylib_path, _, _) in sorted(collected.items()):
    run(["codesign", "--force", "--sign", "-", dylib_path])
for bin_path in (ffmpeg_dst, ffprobe_dst):
    run(["codesign", "--force", "--sign", "-", bin_path])

# Verify zero /opt/homebrew or /usr/local references across binaries and dylibs
leaks = []
for check_path in [ffmpeg_dst, ffprobe_dst] + [v[0] for v in collected.values()]:
    out = run(["otool", "-L", check_path]).stdout
    for line in out.splitlines()[1:]:
        dep = line.strip().split(" (", 1)[0].strip()
        if dep.startswith("/opt/homebrew") or dep.startswith("/usr/local"):
            leaks.append((check_path, dep))

if leaks:
    details = "\n".join(f"  {p} -> {d}" for p, d in leaks[:20])
    raise RuntimeError(f"Masih ditemukan referensi Homebrew/usr/local setelah relokasi:\n{details}")

print("    Verifikasi otool -L bersih (0 referensi /opt/homebrew atau /usr/local).")
PYEOF

  echo "==> [FFmpeg] Memverifikasi eksekusi mandiri dengan env -i..."
  local ffmpeg_ver ffprobe_ver
  ffmpeg_ver="$(env -i PATH=/usr/bin:/bin "$VENDOR_DIR/bin/ffmpeg" -version | head -n 1)"
  ffprobe_ver="$(env -i PATH=/usr/bin:/bin "$VENDOR_DIR/bin/ffprobe" -version | head -n 1)"
  echo "    OK: $ffmpeg_ver"
  echo "    OK: $ffprobe_ver"
}

stage_python() {
  echo "==> [Python] Mendeteksi base Python 3.12 dari $BACKEND_VENV..."
  if [[ ! -x "$BACKEND_VENV/bin/python" ]]; then
    echo "ERROR: $BACKEND_VENV/bin/python tidak ditemukan. Pastikan virtualenv backend sudah dibuat." >&2
    exit 1
  fi

  local py_info base_prefix py_ver base_exe_real
  py_info="$("$BACKEND_VENV/bin/python" -c '
import os, sys
print(sys.base_prefix)
print(f"{sys.version_info.major}.{sys.version_info.minor}")
print(os.path.realpath(sys.executable))
')"
  base_prefix="$(printf '%s\n' "$py_info" | sed -n '1p')"
  py_ver="$(printf '%s\n' "$py_info" | sed -n '2p')"
  base_exe_real="$(printf '%s\n' "$py_info" | sed -n '3p')"

  local venv_site_packages="$BACKEND_VENV/lib/python${py_ver}/site-packages"
  if [[ ! -d "$venv_site_packages" ]]; then
    echo "ERROR: site-packages tidak ditemukan di $venv_site_packages" >&2
    exit 1
  fi

  echo "    base_prefix   : $base_prefix"
  echo "    python_ver    : $py_ver"
  echo "    base_exe_real : $base_exe_real"
  echo "    site_packages : $venv_site_packages"

  local py_dst="$VENDOR_DIR/python-runtime"
  rm -rf "$py_dst"
  mkdir -p "$py_dst/bin" "$py_dst/lib/python${py_ver}/site-packages" "$py_dst/include"

  # 1. Salin executable Python yang sebenarnya (pada macOS Framework build, bin/python3.12
  #    hanyalah stub pythonw yang melakukan posix_spawn ke Resources/Python.app/Contents/MacOS/Python).
  local py_bin_src="$base_exe_real"
  if [[ -x "$base_prefix/Resources/Python.app/Contents/MacOS/Python" ]]; then
    py_bin_src="$base_prefix/Resources/Python.app/Contents/MacOS/Python"
  fi
  echo "    python_bin    : $py_bin_src -> bin/python${py_ver}"
  cp -L "$py_bin_src" "$py_dst/bin/python${py_ver}"
  chmod 755 "$py_dst/bin/python${py_ver}"
  ln -sf "python${py_ver}" "$py_dst/bin/python3"
  ln -sf "python${py_ver}" "$py_dst/bin/python"

  # 2. Salin libpython shared library jika ada (Homebrew framework Python atau standalone)
  local libpy_src=""
  for cand in \
    "$base_prefix/lib/libpython${py_ver}.dylib" \
    "$base_prefix/Python" \
    "$base_prefix/lib/libpython${py_ver}m.dylib"; do
    if [[ -e "$cand" ]]; then
      libpy_src="$cand"
      break
    fi
  done
  if [[ -n "$libpy_src" ]]; then
    cp -L "$libpy_src" "$py_dst/lib/libpython${py_ver}.dylib"
    chmod 755 "$py_dst/lib/libpython${py_ver}.dylib"
    echo "    libpython     : $libpy_src -> lib/libpython${py_ver}.dylib"
  fi

  # 3. Salin stdlib Python (tanpa __pycache__, *.pyc, tests, idle/tkinter)
  echo "    Menyalin stdlib Python ${py_ver}..."
  rsync -aL \
    --exclude '__pycache__' \
    --exclude '*.pyc' \
    --exclude '*.pyo' \
    --exclude 'test/' \
    --exclude 'tests/' \
    --exclude 'idlelib/' \
    --exclude 'tkinter/' \
    --exclude 'turtledemo/' \
    --exclude 'ensurepip/' \
    --exclude 'site-packages/' \
    "$base_prefix/lib/python${py_ver}/" "$py_dst/lib/python${py_ver}/"

  # 4. Salin headers include (jika tersedia)
  if [[ -d "$base_prefix/include/python${py_ver}" ]]; then
    rsync -aL "$base_prefix/include/python${py_ver}/" "$py_dst/include/python${py_ver}/"
  fi

  # 5. Salin site-packages dari backend/.venv (mengikuti symlink, exclude __pycache__, *.pyc, tests)
  echo "    Menyalin site-packages dari backend/.venv..."
  rsync -aL \
    --exclude '__pycache__' \
    --exclude '*.pyc' \
    --exclude '*.pyo' \
    --exclude 'tests/' \
    "$venv_site_packages/" "$py_dst/lib/python${py_ver}/site-packages/"

  # 6. Relokasi semua dependency non-sistem (libpython + dylib Homebrew untuk lib-dynload & site-packages)
  echo "    Merelokasi dylib & menandatangani ad-hoc Python runtime..."
  "$HOST_PYTHON" - "$py_dst" "$py_ver" <<'PYEOF'
import glob
import os
import shutil
import subprocess
import sys
from collections import deque

py_dst, py_ver = sys.argv[1:3]
py_bin = os.path.join(py_dst, "bin", f"python{py_ver}")
py_lib = os.path.join(py_dst, "lib")
libpy_dst = os.path.join(py_lib, f"libpython{py_ver}.dylib")


def run(cmd, check=True):
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def is_external_homebrew_dep(dep: str) -> bool:
    return dep.startswith("/opt/homebrew/") or dep.startswith("/usr/local/")


def is_system_dep(dep: str) -> bool:
    return dep.startswith("/usr/lib/") or dep.startswith("/System/Library/")


def get_otool_deps(macho_path: str, is_dylib: bool):
    out = run(["otool", "-L", macho_path]).stdout.splitlines()
    start_idx = 2 if is_dylib and len(out) > 2 else 1
    deps = []
    for line in out[start_idx:]:
        s = line.strip()
        if not s:
            continue
        dep = s.split(" (", 1)[0].strip()
        if dep:
            deps.append(dep)
    return deps


def copy_writable(src: str, dst: str):
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o755)


def ensure_writable(path: str):
    mode = os.stat(path).st_mode
    if not (mode & 0o200):
        os.chmod(path, mode | 0o200)


collected = {}
queue = deque()


def collect_dylib(dep: str, loader_real: str):
    if dep.startswith("/"):
        resolved = os.path.realpath(dep) if os.path.exists(dep) else None
    elif dep.startswith("@loader_path/"):
        rel = dep[len("@loader_path/"):]
        cand = os.path.normpath(os.path.join(os.path.dirname(loader_real), rel))
        resolved = os.path.realpath(cand) if os.path.exists(cand) else None
    elif dep.startswith("@rpath/"):
        rel = dep[len("@rpath/"):]
        resolved = None
        for cand in (
            os.path.join(os.path.dirname(loader_real), rel),
            os.path.join("/opt/homebrew/lib", rel),
            os.path.join("/usr/local/lib", rel),
        ):
            if os.path.exists(cand):
                resolved = os.path.realpath(cand)
                break
        if not resolved:
            for pat in (f"/opt/homebrew/opt/*/lib/{rel}", f"/usr/local/opt/*/lib/{rel}"):
                matches = glob.glob(pat)
                if matches:
                    resolved = os.path.realpath(matches[0])
                    break
    else:
        resolved = None

    if not resolved:
        raise RuntimeError(f"Tidak dapat menemukan dylib Python '{dep}' (diperlukan oleh {loader_real})")

    base = os.path.basename(dep)
    if base not in collected:
        dst = os.path.join(py_lib, base)
        copy_writable(resolved, dst)
        collected[base] = (dst, resolved)
        queue.append((dst, resolved))
    return base


# 1. Relocate bin/python3.12
ensure_writable(py_bin)
for dep in get_otool_deps(py_bin, is_dylib=False):
    if not is_external_homebrew_dep(dep):
        continue
    if os.path.exists(libpy_dst) and (
        dep.endswith(f"/Versions/{py_ver}/Python") or os.path.basename(dep).startswith(f"libpython{py_ver}")
    ):
        run(["install_name_tool", "-change", dep, f"@executable_path/../lib/libpython{py_ver}.dylib", py_bin])
    else:
        base = collect_dylib(dep, py_bin)
        run(["install_name_tool", "-change", dep, f"@executable_path/../lib/{base}", py_bin])

# 2. Relocate lib/libpython3.12.dylib if present
if os.path.exists(libpy_dst):
    ensure_writable(libpy_dst)
    run(["install_name_tool", "-id", f"@loader_path/libpython{py_ver}.dylib", libpy_dst])
    for dep in get_otool_deps(libpy_dst, is_dylib=True):
        if is_external_homebrew_dep(dep):
            base = collect_dylib(dep, libpy_dst)
            run(["install_name_tool", "-change", dep, f"@loader_path/{base}", libpy_dst])

# 3. Scan lib-dynload and site-packages for any Mach-O referencing /opt/homebrew or /usr/local
modified_extensions = []
scan_roots = [
    os.path.join(py_lib, f"python{py_ver}", "lib-dynload"),
    os.path.join(py_lib, f"python{py_ver}", "site-packages"),
]
for root_dir in scan_roots:
    if not os.path.isdir(root_dir):
        continue
    for cur_root, _, files in os.walk(root_dir):
        for fname in files:
            if not (fname.endswith(".so") or fname.endswith(".dylib")):
                continue
            fpath = os.path.join(cur_root, fname)
            if os.path.islink(fpath):
                continue
            res = subprocess.run(["otool", "-L", fpath], text=True, capture_output=True)
            if res.returncode != 0:
                continue
            lines = res.stdout.splitlines()
            start_idx = 2 if fname.endswith(".dylib") and len(lines) > 2 else 1
            ext_deps = []
            for line in lines[start_idx:]:
                dep = line.strip().split(" (", 1)[0].strip()
                if is_external_homebrew_dep(dep):
                    ext_deps.append(dep)
            if not ext_deps:
                continue
            ensure_writable(fpath)
            rel_to_lib = os.path.relpath(py_lib, os.path.dirname(fpath)).replace(os.sep, "/")
            for dep in ext_deps:
                base = collect_dylib(dep, fpath)
                new_ref = f"@loader_path/{rel_to_lib}/{base}"
                run(["install_name_tool", "-change", dep, new_ref, fpath])
            modified_extensions.append(fpath)

# 4. Collect transitive dependencies of collected dylibs
while queue:
    dst_path, real_src = queue.popleft()
    for dep in get_otool_deps(real_src, is_dylib=True):
        if is_system_dep(dep):
            continue
        collect_dylib(dep, real_src)

# 5. Rewrite IDs and internal references for all collected dylibs in python-runtime/lib/
for base, (dylib_path, _) in sorted(collected.items()):
    ensure_writable(dylib_path)
    run(["install_name_tool", "-id", f"@loader_path/{base}", dylib_path])
    for dep in get_otool_deps(dylib_path, is_dylib=True):
        if is_system_dep(dep):
            continue
        new_ref = f"@loader_path/{os.path.basename(dep)}"
        if dep != new_ref:
            run(["install_name_tool", "-change", dep, new_ref, dylib_path])

# 6. Ad-hoc codesign all modified binaries, dylibs, and extension modules
print(f"    Menandatangani ad-hoc {len(collected)} dylib Python + {len(modified_extensions)} ekstensi + python{py_ver}...")
for base, (dylib_path, _) in sorted(collected.items()):
    run(["codesign", "--force", "--sign", "-", dylib_path])
if os.path.exists(libpy_dst):
    run(["codesign", "--force", "--sign", "-", libpy_dst])
for ext_path in modified_extensions:
    run(["codesign", "--force", "--sign", "-", ext_path])
run(["codesign", "--force", "--sign", "-", py_bin])

# 7. Verify zero /opt/homebrew or /usr/local leaks
check_targets = [py_bin]
if os.path.exists(libpy_dst):
    check_targets.append(libpy_dst)
check_targets.extend(v[0] for v in collected.values())
check_targets.extend(modified_extensions)
dynload_dir = os.path.join(py_lib, f"python{py_ver}", "lib-dynload")
if os.path.isdir(dynload_dir):
    check_targets.extend(glob.glob(os.path.join(dynload_dir, "*.so")))

leaks = []
for target in dict.fromkeys(check_targets):
    out = run(["otool", "-L", target]).stdout
    for line in out.splitlines()[1:]:
        dep = line.strip().split(" (", 1)[0].strip()
        if is_external_homebrew_dep(dep):
            leaks.append((target, dep))

if leaks:
    details = "\n".join(f"  {p} -> {d}" for p, d in leaks[:20])
    raise RuntimeError(f"Masih ditemukan referensi Homebrew/usr/local pada Python runtime:\n{details}")

print("    Verifikasi otool -L Python runtime bersih (0 referensi /opt/homebrew atau /usr/local).")
PYEOF

  echo "==> [Python] Memverifikasi import mandiri dengan env -i (tanpa PATH Homebrew/uv)..."
  local py_check
  py_check="$(
    env -i \
      PATH=/usr/bin:/bin \
      HOME=/tmp \
      PYTHONHOME="$py_dst" \
      PYTHONPATH="$py_dst/lib/python${py_ver}/site-packages" \
      PYTHONNOUSERSITE=1 \
      "$py_dst/bin/python3" -c \
      "import ssl, sqlite3, lzma, decimal, fastapi, uvicorn, cv2, numpy, PIL, faster_whisper; print('STANDALONE_PY_OK')"
  )"
  echo "    Output: $py_check"
  if [[ "$py_check" != *"STANDALONE_PY_OK"* ]]; then
    echo "ERROR: Verifikasi import Python mandiri gagal!" >&2
    exit 1
  fi
}

if [[ "$STAGE_FFMPEG" -eq 1 ]]; then
  stage_ffmpeg
fi

if [[ "$STAGE_PYTHON" -eq 1 ]]; then
  stage_python
fi

VENDOR_SIZE="$(du -sh "$VENDOR_DIR" | awk '{print $1}')"
echo ""
echo "Staging standalone selesai! Total ukuran desktop/vendor: $VENDOR_SIZE"
