"""Copy a model file from this computer into the cache, so Blender can import it.

The add-on imports files only from under the cache folder. This copies the
model, and the files it names next to it (a .gltf's buffers and images, an
.obj's materials and their textures), into imports/<digest>/ there. The same
files give the same folder, so importing a file again reuses its copy.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from blender_mcp.protocol import cache_root

# Keep equal to MODEL_IMPORTERS in addon/blender_mcp/bridge.py.
MODEL_SUFFIXES = frozenset(
    {".glb", ".gltf", ".fbx", ".obj", ".stl", ".ply", ".usd", ".usda", ".usdc", ".usdz"}
)
MAX_IMPORT_BYTES = 1_000_000_000
MAX_RESOURCES = 500
MAX_GLTF_JSON_BYTES = 100_000_000
# Words in a .mtl file whose last argument is a texture file.
MTL_MAPS = ("map_", "bump", "disp", "decal", "refl", "norm")


class LocalFileError(ValueError):
    """The file cannot be imported."""


@dataclass
class StagedModel:
    path: Path
    copied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def stage_model(value: object, root: Path | None = None) -> StagedModel:
    """Copy a model and the files it names into the cache. Return the copy."""

    source = _source(value)
    if source.suffix.lower() == ".gltf":
        copied, skipped = _gltf_resources(source)
    elif source.suffix.lower() == ".obj":
        copied, skipped = _obj_resources(source)
    else:
        copied, skipped = [], []
    if len(copied) > MAX_RESOURCES:
        raise LocalFileError(f"{source.name} names more than {MAX_RESOURCES} files")
    files = [(source.name, source), *((name, source.parent / name) for name in copied)]
    total = sum(path.stat().st_size for _name, path in files)
    if total > MAX_IMPORT_BYTES:
        raise LocalFileError(
            f"{source.name} and its files are {total // 1_000_000} MB, over the "
            f"{MAX_IMPORT_BYTES // 1_000_000} MB limit"
        )

    base = (root or cache_root()) / "imports"
    base.mkdir(parents=True, exist_ok=True)
    temp = Path(tempfile.mkdtemp(dir=base, prefix=".part-"))
    try:
        digest = hashlib.sha256()
        for name, path in files:
            digest.update(f"{name}\0{path.stat().st_size}\0".encode())
            _copy(path, temp / name, digest)
        target = base / digest.hexdigest()[:16]
        if target.is_dir():
            shutil.rmtree(temp)
        else:
            try:
                temp.rename(target)
            except OSError:
                # Another import of the same files finished first.
                if not target.is_dir():
                    raise
                shutil.rmtree(temp)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return StagedModel(target / source.name, copied=copied, skipped=skipped)


def default_name(path: str) -> str:
    """An object name from a file name: its stem, without control characters."""

    stem = PurePosixPath(path.replace("\\", "/")).stem
    name = "".join(character for character in stem if ord(character) >= 32).strip()
    return name[:63] or "import"


def _source(value: object) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise LocalFileError("path must be a non-empty string")
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        raise LocalFileError(
            f"path must be absolute, such as /Users/me/Downloads/model.glb, got {value!r}"
        )
    if path.suffix.lower() not in MODEL_SUFFIXES:
        supported = ", ".join(sorted(MODEL_SUFFIXES))
        raise LocalFileError(f"cannot import {path.name}. Supported files: {supported}")
    path = path.resolve()
    if not path.is_file():
        raise LocalFileError(f"file not found: {path}")
    return path


def _inside(folder: Path, name: str) -> Path | None:
    """The file name points to, if it is a file inside folder."""

    if not name or "\0" in name:
        return None
    candidate = PurePosixPath(name.replace("\\", "/"))
    if candidate.is_absolute() or (candidate.parts and candidate.parts[0].endswith(":")):
        return None
    path = (folder / candidate).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        return None
    return path


class _Collector:
    """Files to copy, relative to the model's folder, and names left out."""

    def __init__(self, source: Path) -> None:
        self.source = source
        self.copied: list[str] = []
        self.skipped: list[str] = []

    def add(self, path: Path | None, name: str) -> Path | None:
        if path is None or path == self.source:
            if path is None and name not in self.skipped:
                self.skipped.append(name)
            return None
        relative = path.relative_to(self.source.parent).as_posix()
        if relative not in self.copied:
            self.copied.append(relative)
        return path

    def result(self) -> tuple[list[str], list[str]]:
        return self.copied, self.skipped


def _gltf_resources(source: Path) -> tuple[list[str], list[str]]:
    """Buffers and images a .gltf names by a path inside its folder.

    Blender's glTF importer looks for them only at that path.
    """

    if source.stat().st_size > MAX_GLTF_JSON_BYTES:
        raise LocalFileError(f"{source.name} is too large to read as glTF JSON")
    try:
        document = json.loads(source.read_bytes())
    except (ValueError, UnicodeDecodeError) as exc:
        raise LocalFileError(f"{source.name} is not valid glTF JSON") from exc
    if not isinstance(document, dict):
        raise LocalFileError(f"{source.name} is not valid glTF JSON")
    found = _Collector(source)
    for key in ("buffers", "images"):
        entries = document.get(key)
        for entry in entries if isinstance(entries, list) else []:
            uri = entry.get("uri") if isinstance(entry, dict) else None
            if not isinstance(uri, str) or uri.startswith("data:"):
                continue
            parsed = urllib.parse.urlparse(uri)
            local = not (parsed.scheme or parsed.netloc)
            path = _inside(source.parent, urllib.parse.unquote(parsed.path)) if local else None
            found.add(path, uri)
    return found.result()


def _obj_resources(source: Path) -> tuple[list[str], list[str]]:
    """Material libraries an .obj names, and the textures they name.

    Blender's OBJ importer also looks for a texture by its file name alone
    next to the .mtl, so a path from another computer can still be found.
    """

    found = _Collector(source)
    libraries: list[Path] = []
    with source.open("rb") as handle:
        for raw in handle:
            if raw.startswith(b"mtllib"):
                rest = raw[len(b"mtllib") :].decode("utf-8", "replace").strip()
                for name in _names(source.parent, rest):
                    library = found.add(_nearby(source.parent, name), name)
                    if library is not None and library not in libraries:
                        libraries.append(library)
    for library in libraries:
        for raw in library.read_bytes().splitlines():
            line = raw.decode("utf-8", "replace").strip()
            words = line.split()
            if len(words) < 2 or not words[0].lower().startswith(MTL_MAPS):
                continue
            # Options such as -bm 0.5 come first; the file name is last.
            rest = line[len(words[0]) :].strip()
            name = words[-1] if _nearby(library.parent, words[-1]) else rest
            found.add(_nearby(library.parent, name), name)
    return found.result()


def _nearby(folder: Path, name: str) -> Path | None:
    return _inside(folder, name) or _inside(folder, PurePosixPath(name.replace("\\", "/")).name)


def _names(folder: Path, rest: str) -> list[str]:
    """File names after mtllib: one name with spaces, or several without."""

    if not rest:
        return []
    if _nearby(folder, rest):
        return [rest]
    return rest.split()


def _copy(source: Path, target: Path, digest: Any) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as reader, target.open("wb") as writer:
        for chunk in iter(lambda: reader.read(1 << 20), b""):
            digest.update(chunk)
            writer.write(chunk)
