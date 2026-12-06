import json
from pathlib import Path

import pytest

import blender_mcp.local_files as local_files
from blender_mcp.local_files import LocalFileError, default_name, stage_model


def _write(path: Path, data: bytes | str = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode()
    path.write_bytes(data)
    return path


def test_glb_is_copied_under_imports(tmp_path: Path) -> None:
    source = _write(tmp_path / "in" / "Card.glb", b"glTF-data")
    staged = stage_model(str(source), root=tmp_path / "cache")
    assert staged.path.name == "Card.glb"
    assert staged.path.parent.parent == tmp_path / "cache" / "imports"
    assert staged.path.read_bytes() == b"glTF-data"
    assert (staged.copied, staged.skipped) == ([], [])


def test_same_file_reuses_its_copy_and_a_change_gets_a_new_one(tmp_path: Path) -> None:
    source = _write(tmp_path / "in" / "card.glb", b"one")
    first = stage_model(str(source), root=tmp_path / "cache")
    assert stage_model(str(source), root=tmp_path / "cache").path == first.path
    source.write_bytes(b"two")
    changed = stage_model(str(source), root=tmp_path / "cache")
    assert changed.path != first.path
    assert first.path.read_bytes() == b"one"
    leftovers = [item.name for item in (tmp_path / "cache" / "imports").iterdir() if item.name.startswith(".")]
    assert leftovers == []


def test_gltf_brings_the_files_it_names(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    _write(folder / "scene.bin", b"buffer")
    _write(folder / "textures" / "base color.png", b"png")
    _write(tmp_path / "secret.png", b"outside")
    document = {
        "buffers": [{"uri": "scene.bin"}, {"uri": "data:application/octet-stream;base64,AA=="}],
        "images": [
            {"uri": "textures/base%20color.png"},
            {"uri": "../secret.png"},
            {"uri": "https://example.com/remote.png"},
            {"uri": "missing.png"},
            {"bufferView": 3},
        ],
    }
    source = _write(folder / "scene.gltf", json.dumps(document))
    staged = stage_model(str(source), root=tmp_path / "cache")
    assert staged.copied == ["scene.bin", "textures/base color.png"]
    assert staged.skipped == ["../secret.png", "https://example.com/remote.png", "missing.png"]
    assert (staged.path.parent / "textures" / "base color.png").read_bytes() == b"png"
    assert not (staged.path.parent.parent / "secret.png").exists()


def test_obj_brings_its_materials_and_textures(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    _write(folder / "maps" / "wood.jpg", b"jpg")
    _write(folder / "rough.png", b"png")
    _write(folder / "bump.png", b"png")
    _write(
        folder / "chair.mtl",
        "newmtl Wood\n"
        "map_Kd maps/wood.jpg\n"
        "map_Ns C:\\Users\\someone\\Desktop\\rough.png\n"
        "bump -bm 0.5 bump.png\n"
        "map_d gone.png\n",
    )
    source = _write(folder / "chair.obj", "mtllib chair.mtl\nv 0 0 0\n")
    staged = stage_model(str(source), root=tmp_path / "cache")
    assert staged.copied == ["chair.mtl", "maps/wood.jpg", "rough.png", "bump.png"]
    assert staged.skipped == ["gone.png"]
    for name in staged.copied:
        assert (staged.path.parent / name).is_file()


def test_symlink_out_of_the_folder_is_not_copied(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    outside = _write(tmp_path / "private.bin", b"secret")
    folder.mkdir()
    (folder / "scene.bin").symlink_to(outside)
    source = _write(folder / "scene.gltf", json.dumps({"buffers": [{"uri": "scene.bin"}]}))
    staged = stage_model(str(source), root=tmp_path / "cache")
    assert staged.copied == []
    assert staged.skipped == ["scene.bin"]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("", "non-empty"),
        (None, "non-empty"),
        ("relative/card.glb", "absolute"),
        ("/nowhere/card.glb", "not found"),
        ("/nowhere/card.blend", "Supported files"),
        ("/nowhere/notes.txt", "Supported files"),
    ],
)
def test_bad_paths_are_refused(tmp_path: Path, value: object, message: str) -> None:
    with pytest.raises(LocalFileError, match=message):
        stage_model(value, root=tmp_path / "cache")
    assert not (tmp_path / "cache").exists()


def test_invalid_gltf_json_is_refused(tmp_path: Path) -> None:
    source = _write(tmp_path / "broken.gltf", b"{not json")
    with pytest.raises(LocalFileError, match="not valid glTF"):
        stage_model(str(source), root=tmp_path / "cache")


def test_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_files, "MAX_IMPORT_BYTES", 10)
    source = _write(tmp_path / "big.stl", b"x" * 11)
    with pytest.raises(LocalFileError, match="over the"):
        stage_model(str(source), root=tmp_path / "cache")


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("/d/Meshy_AI_My_Cards_Screen_20261206_texture.glb", "Meshy_AI_My_Cards_Screen_20261206_texture"),
        ("C:\\models\\chair.fbx", "chair"),
        ("/d/bad\x07name.glb", "badname"),
        ("/d/ .glb", "import"),
        ("/d/" + "a" * 100 + ".obj", "a" * 63),
    ],
)
def test_default_name(path: str, name: str) -> None:
    assert default_name(path) == name
