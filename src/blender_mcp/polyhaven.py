"""Search and download free CC0 assets from Poly Haven (polyhaven.com).

Downloads happen here, in the MCP server process. Blender only imports the
local files, and only from under the cache folder.

Poly Haven asks software that uses its API to send a User-Agent naming the
software, and to tell users where the content comes from.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from blender_mcp import __version__
from blender_mcp.protocol import cache_root

logger = logging.getLogger(__name__)

API_URL = "https://api.polyhaven.com"
DOWNLOAD_HOSTS = {"dl.polyhaven.org", "cdn.polyhaven.com"}
USER_AGENT = f"blender-mcp/{__version__} (+https://github.com/albertshkhyan/blender-mcp)"
SOURCE = "Poly Haven (polyhaven.com), CC0"
REQUEST_TIMEOUT_SECONDS = 30
MAX_DOWNLOAD_BYTES = 500_000_000

AssetType = Literal["hdris", "textures", "models"]
Resolution = Literal["1k", "2k", "4k"]

ASSET_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
# Poly Haven map name -> the role create_texture_material expects.
TEXTURE_MAPS = {"Diffuse": "base_color", "Rough": "roughness", "nor_gl": "normal", "Metal": "metallic"}

Fetch = Callable[[str], bytes]


class PolyHavenError(RuntimeError):
    """Poly Haven could not be searched or an asset could not be downloaded."""


def _http_get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.read()
    except OSError as exc:
        raise PolyHavenError(f"Could not reach Poly Haven ({url}): {exc}") from exc


class PolyHaven:
    def __init__(self, fetch: Fetch = _http_get, root: Path | None = None) -> None:
        self._fetch = fetch
        self._root = root
        self._assets: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    @property
    def root(self) -> Path:
        return (self._root or cache_root()) / "polyhaven"

    def _json(self, path: str, **query: str) -> Any:
        url = f"{API_URL}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        try:
            return json.loads(self._fetch(url))
        except (ValueError, UnicodeDecodeError) as exc:
            raise PolyHavenError(f"Poly Haven sent an unreadable response for {path}") from exc

    def _catalog(self, asset_type: AssetType) -> dict[str, Any]:
        with self._lock:
            catalog = self._assets.get(asset_type)
        if catalog is None:
            catalog = self._json("/assets", t=asset_type)
            if not isinstance(catalog, dict):
                raise PolyHavenError("Poly Haven sent an unexpected asset list")
            with self._lock:
                self._assets[asset_type] = catalog
        return catalog

    def search(
        self,
        asset_type: AssetType,
        query: str | None = None,
        category: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        catalog = self._catalog(asset_type)
        if query:
            found = self._json("/search", q=query[:100], t=asset_type, limit=str(limit * 2))
            hits = found.get("results") if isinstance(found, dict) else None
            if not isinstance(hits, list):
                raise PolyHavenError("Poly Haven sent an unexpected search response")
            slugs = [item.get("slug") for item in hits if isinstance(item, dict)]
        else:
            ranked = sorted(
                catalog.items(),
                key=lambda pair: pair[1].get("download_count", 0),
                reverse=True,
            )
            slugs = [slug for slug, _info in ranked]
        results = []
        wanted = category.strip().lower() if category else None
        for slug in slugs:
            info = catalog.get(slug)
            if not isinstance(slug, str) or not isinstance(info, dict):
                continue
            categories = [str(item) for item in info.get("categories", [])]
            if wanted and wanted not in [item.lower() for item in categories]:
                continue
            results.append(
                {
                    "id": slug,
                    "name": info.get("name", slug),
                    "categories": categories,
                    "tags": [str(item) for item in info.get("tags", [])][:8],
                    "download_count": info.get("download_count"),
                }
            )
            if len(results) >= limit:
                break
        return results

    def download(
        self, asset_id: str, asset_type: AssetType, resolution: Resolution = "1k"
    ) -> dict[str, Any]:
        """Download one asset and return the local files to import.

        Returns {"path": main file} for hdris and models, or
        {"maps": {role: path}} for textures.
        """

        if not ASSET_ID.match(asset_id):
            raise PolyHavenError(f"not a Poly Haven asset id: {asset_id!r}")
        files = self._json(f"/files/{asset_id}")
        if not isinstance(files, dict):
            raise PolyHavenError(f"Poly Haven has no files for {asset_id}")
        folder = self.root / asset_type / asset_id / resolution

        if asset_type == "hdris":
            options = _pick(files, "hdri", resolution, asset_id)
            entry = options.get("hdr") or options.get("exr")
            if not isinstance(entry, dict):
                raise PolyHavenError(f"{asset_id} has no HDR or EXR file at {resolution}")
            plan = {_file_name(entry): entry}
            main = _file_name(entry)
        elif asset_type == "models":
            entry = _pick(files, "blend", resolution, asset_id).get("blend")
            if not isinstance(entry, dict):
                raise PolyHavenError(f"{asset_id} has no .blend file at {resolution}")
            main = _file_name(entry)
            plan = {main: entry}
            for relative, include in (entry.get("include") or {}).items():
                plan[_safe_relative(relative)] = include
        else:
            plan = {}
            roles: dict[str, str] = {}
            for map_name, role in TEXTURE_MAPS.items():
                if map_name not in files:
                    continue
                entry = _pick(files, map_name, resolution, asset_id).get("jpg")
                if isinstance(entry, dict):
                    name = _file_name(entry)
                    plan[name] = entry
                    roles[role] = name
            if "base_color" not in roles:
                raise PolyHavenError(f"{asset_id} has no color map at {resolution}")
            main = None

        total = sum(int(entry.get("size") or 0) for entry in plan.values())
        if total > MAX_DOWNLOAD_BYTES:
            raise PolyHavenError(
                f"{asset_id} at {resolution} is {total // 1_000_000} MB, over the "
                f"{MAX_DOWNLOAD_BYTES // 1_000_000} MB limit. Try a lower resolution."
            )
        for relative, entry in plan.items():
            self._download_file(entry, folder / relative)

        result: dict[str, Any] = {"id": asset_id, "type": asset_type, "resolution": resolution}
        if main is None:
            result["maps"] = {role: str(folder / name) for role, name in roles.items()}
        else:
            result["path"] = str(folder / main)
        return result

    def _download_file(self, entry: dict[str, Any], target: Path) -> None:
        url = entry.get("url")
        if not isinstance(url, str):
            raise PolyHavenError("Poly Haven listed a file without a URL")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in DOWNLOAD_HOSTS:
            raise PolyHavenError(f"refusing to download from {url}")
        md5 = entry.get("md5")
        if target.is_file() and isinstance(md5, str) and _md5(target) == md5:
            return
        logger.info("Downloading %s", url)
        data = self._fetch(url)
        if isinstance(md5, str) and hashlib.md5(data, usedforsecurity=False).hexdigest() != md5:
            raise PolyHavenError(f"download of {url} did not match its checksum")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(dir=target.parent, prefix=".part-")
        try:
            with os.fdopen(handle, "wb") as temp:
                temp.write(data)
            os.replace(temp_name, target)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise


def _pick(files: dict[str, Any], key: str, resolution: str, asset_id: str) -> dict[str, Any]:
    by_resolution = files.get(key)
    if not isinstance(by_resolution, dict):
        raise PolyHavenError(f"{asset_id} has no {key} files")
    options = by_resolution.get(resolution)
    if not isinstance(options, dict):
        available = ", ".join(sorted(by_resolution)) or "none"
        raise PolyHavenError(f"{asset_id} has no {resolution} {key}. Available: {available}")
    return options


def _file_name(entry: dict[str, Any]) -> str:
    url = entry.get("url")
    if not isinstance(url, str):
        raise PolyHavenError("Poly Haven listed a file without a URL")
    name = urllib.parse.unquote(PurePosixPath(urllib.parse.urlparse(url).path).name)
    return _safe_relative(name)


def _safe_relative(relative: str) -> str:
    path = PurePosixPath(relative)
    if not relative or path.is_absolute() or "\\" in relative or any(
        part in {"", ".", ".."} for part in path.parts
    ):
        raise PolyHavenError(f"refusing unsafe file path from Poly Haven: {relative!r}")
    return str(path)


def _md5(path: Path) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
