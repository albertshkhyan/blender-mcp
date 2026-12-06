from __future__ import annotations

import hashlib
import json
import urllib.parse
from pathlib import Path

import pytest

from blender_mcp import polyhaven
from blender_mcp.polyhaven import PolyHaven, PolyHavenError

DL = "https://dl.polyhaven.org/file/ph-assets"


def _entry(url: str, body: bytes) -> dict:
    return {"url": url, "size": len(body), "md5": hashlib.md5(body).hexdigest()}


class FakeAPI:
    """Serves JSON for api.polyhaven.com and bytes for dl.polyhaven.org."""

    def __init__(self) -> None:
        self.json: dict[str, object] = {}
        self.blobs: dict[str, bytes] = {}
        self.requested: list[str] = []

    def add_file(self, url: str, body: bytes) -> dict:
        self.blobs[url] = body
        return _entry(url, body)

    def __call__(self, url: str) -> bytes:
        self.requested.append(url)
        parsed = urllib.parse.urlparse(url)
        if parsed.hostname == "api.polyhaven.com":
            key = parsed.path + ("?" + parsed.query if parsed.query else "")
            if key not in self.json:
                raise AssertionError(f"unexpected API call {key}")
            return json.dumps(self.json[key]).encode()
        return self.blobs[url]


CATALOG = {
    "WoodenChair_01": {
        "name": "Wooden Chair 01",
        "categories": ["furniture", "seating"],
        "tags": ["wood", "chair"],
        "download_count": 10,
    },
    "ArmChair_01": {
        "name": "Arm Chair 01",
        "categories": ["furniture"],
        "tags": ["chair"],
        "download_count": 50,
    },
    "Rock_01": {"name": "Rock 01", "categories": ["nature"], "tags": [], "download_count": 99},
}


@pytest.fixture
def api() -> FakeAPI:
    fake = FakeAPI()
    fake.json["/assets?t=models"] = CATALOG
    return fake


def test_search_with_query_keeps_search_order_and_joins_names(api: FakeAPI) -> None:
    api.json["/search?q=wooden+chair&t=models&limit=4"] = {
        "results": [
            {"slug": "WoodenChair_01", "score": 0.7},
            {"slug": "Gone_01", "score": 0.6},
            {"slug": "ArmChair_01", "score": 0.5},
        ]
    }
    results = PolyHaven(api).search("models", query="wooden chair", limit=2)
    assert [item["id"] for item in results] == ["WoodenChair_01", "ArmChair_01"]
    assert results[0]["name"] == "Wooden Chair 01"
    assert results[0]["tags"] == ["wood", "chair"]


def test_search_without_query_ranks_by_downloads_and_filters_category(api: FakeAPI) -> None:
    results = PolyHaven(api).search("models", category="Furniture", limit=10)
    assert [item["id"] for item in results] == ["ArmChair_01", "WoodenChair_01"]


def test_catalog_is_fetched_once(api: FakeAPI) -> None:
    haven = PolyHaven(api)
    haven.search("models")
    haven.search("models", category="nature")
    assert api.requested.count(f"{polyhaven.API_URL}/assets?t=models") == 1


def test_requests_send_a_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return b"{}"

    def fake_urlopen(request, timeout):
        seen["agent"] = request.get_header("User-agent")
        return Response()

    monkeypatch.setattr(polyhaven.urllib.request, "urlopen", fake_urlopen)
    polyhaven._http_get("https://api.polyhaven.com/assets?t=models")
    assert seen["agent"].startswith("blender-mcp/")


def test_hdri_download_prefers_hdr(api: FakeAPI, tmp_path: Path) -> None:
    hdr = api.add_file(f"{DL}/HDRIs/hdr/1k/sky_1k.hdr", b"hdr-bytes")
    exr = api.add_file(f"{DL}/HDRIs/exr/1k/sky_1k.exr", b"exr-bytes")
    api.json["/files/sky"] = {"hdri": {"1k": {"hdr": hdr, "exr": exr}}}
    result = PolyHaven(api, root=tmp_path).download("sky", "hdris", "1k")
    path = Path(result["path"])
    assert path == tmp_path / "polyhaven" / "hdris" / "sky" / "1k" / "sky_1k.hdr"
    assert path.read_bytes() == b"hdr-bytes"


def test_model_download_keeps_include_paths(api: FakeAPI, tmp_path: Path) -> None:
    texture = api.add_file(f"{DL}/Models/jpg/1k/Chair/Chair_diff_1k.jpg", b"jpg")
    blend = api.add_file(f"{DL}/Models/blend/1k/Chair/Chair_1k.blend", b"blend")
    blend["include"] = {"textures/Chair_diff_1k.jpg": texture}
    api.json["/files/Chair"] = {"blend": {"1k": {"blend": blend}}}
    result = PolyHaven(api, root=tmp_path).download("Chair", "models", "1k")
    folder = tmp_path / "polyhaven" / "models" / "Chair" / "1k"
    assert result["path"] == str(folder / "Chair_1k.blend")
    assert (folder / "textures" / "Chair_diff_1k.jpg").read_bytes() == b"jpg"


def test_texture_download_maps_roles(api: FakeAPI, tmp_path: Path) -> None:
    files = {}
    for map_name, stem in [("Diffuse", "diff"), ("Rough", "rough"), ("nor_gl", "nor_gl"), ("AO", "ao")]:
        url = f"{DL}/Textures/jpg/1k/rock/rock_{stem}_1k.jpg"
        files[map_name] = {"1k": {"jpg": api.add_file(url, stem.encode())}}
    api.json["/files/rock"] = files
    result = PolyHaven(api, root=tmp_path).download("rock", "textures", "1k")
    assert set(result["maps"]) == {"base_color", "roughness", "normal"}
    assert Path(result["maps"]["normal"]).read_bytes() == b"nor_gl"


@pytest.mark.parametrize("relative", ["../escape.jpg", "/abs/escape.jpg", "a/../../b.jpg", "a\\b.jpg"])
def test_unsafe_include_paths_are_refused(api: FakeAPI, tmp_path: Path, relative: str) -> None:
    blend = api.add_file(f"{DL}/Models/blend/1k/Chair/Chair_1k.blend", b"blend")
    blend["include"] = {relative: api.add_file(f"{DL}/x.jpg", b"x")}
    api.json["/files/Chair"] = {"blend": {"1k": {"blend": blend}}}
    with pytest.raises(PolyHavenError, match="unsafe"):
        PolyHaven(api, root=tmp_path).download("Chair", "models", "1k")
    assert not (tmp_path / "escape.jpg").exists()


def test_checksum_mismatch_is_refused_and_nothing_is_written(api: FakeAPI, tmp_path: Path) -> None:
    hdr = api.add_file(f"{DL}/HDRIs/hdr/1k/sky_1k.hdr", b"good")
    api.blobs[hdr["url"]] = b"tampered"
    api.json["/files/sky"] = {"hdri": {"1k": {"hdr": hdr}}}
    with pytest.raises(PolyHavenError, match="checksum"):
        PolyHaven(api, root=tmp_path).download("sky", "hdris", "1k")
    assert not list((tmp_path).rglob("*.hdr"))


def test_cached_file_is_not_downloaded_again(api: FakeAPI, tmp_path: Path) -> None:
    hdr = api.add_file(f"{DL}/HDRIs/hdr/1k/sky_1k.hdr", b"hdr-bytes")
    api.json["/files/sky"] = {"hdri": {"1k": {"hdr": hdr}}}
    haven = PolyHaven(api, root=tmp_path)
    haven.download("sky", "hdris", "1k")
    haven.download("sky", "hdris", "1k")
    assert api.requested.count(hdr["url"]) == 1


def test_download_host_must_be_poly_haven(api: FakeAPI, tmp_path: Path) -> None:
    hdr = api.add_file("https://example.com/sky_1k.hdr", b"hdr")
    api.json["/files/sky"] = {"hdri": {"1k": {"hdr": hdr}}}
    with pytest.raises(PolyHavenError, match="refusing to download"):
        PolyHaven(api, root=tmp_path).download("sky", "hdris", "1k")


@pytest.mark.parametrize("asset_id", ["../etc", "a/b", "", "x" * 101, "sky?x=1"])
def test_bad_asset_ids_are_refused_before_any_request(api: FakeAPI, asset_id: str) -> None:
    with pytest.raises(PolyHavenError, match="not a Poly Haven asset id"):
        PolyHaven(api).download(asset_id, "hdris", "1k")
    assert api.requested == []


def test_missing_resolution_lists_what_exists(api: FakeAPI, tmp_path: Path) -> None:
    api.json["/files/sky"] = {"hdri": {"2k": {}, "4k": {}}}
    with pytest.raises(PolyHavenError, match="Available: 2k, 4k"):
        PolyHaven(api, root=tmp_path).download("sky", "hdris", "1k")


def test_oversized_download_is_refused(api: FakeAPI, tmp_path: Path) -> None:
    hdr = api.add_file(f"{DL}/HDRIs/hdr/4k/sky_4k.hdr", b"x")
    hdr["size"] = polyhaven.MAX_DOWNLOAD_BYTES + 1
    api.json["/files/sky"] = {"hdri": {"4k": {"hdr": hdr}}}
    with pytest.raises(PolyHavenError, match="over the"):
        PolyHaven(api, root=tmp_path).download("sky", "hdris", "4k")
    assert hdr["url"] not in api.requested
