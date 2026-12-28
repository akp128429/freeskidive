import shutil

import config
import local_model


def test_muse_glimmer_is_catalogued_as_manual_optional_multifile_model():
    item = config.MODEL_CATALOG["muse-glimmer-1.5"]
    assert item["download_gb"] > 17
    assert len(item["files"]) == 2
    assert "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf" in item["files"][0]["file"]
    assert "mmproj-" in item["files"][1]["file"]


def test_muse_glimmer_hardware_gate_blocks_eight_gb_intel(monkeypatch):
    monkeypatch.setattr(local_model, "system_ram_gb", lambda: 8.0)
    monkeypatch.setattr(local_model.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(local_model, "server_binary", lambda: "/fake/llama-server")
    status = local_model.hardware_status("muse-glimmer-1.5")
    assert status["compatible"] is False
    assert any("24 GB" in reason for reason in status["reasons"])


def test_muse_glimmer_hardware_gate_fails_closed_when_ram_unknown(monkeypatch):
    monkeypatch.setattr(local_model, "system_ram_gb", lambda: 0.0)
    monkeypatch.setattr(local_model.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(local_model, "server_binary", lambda: "/fake/llama-server")
    assert local_model.hardware_status("muse-glimmer-1.5")["compatible"] is False


def test_delete_muse_glimmer_removes_weights_and_vision_projector(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "models_dir", lambda: tmp_path)
    for item in config.MODEL_CATALOG["muse-glimmer-1.5"]["files"]:
        (tmp_path / item["file"]).write_bytes(b"test")
    local_model.delete_model("muse-glimmer-1.5")
    assert all(not (tmp_path / item["file"]).exists()
               for item in config.MODEL_CATALOG["muse-glimmer-1.5"]["files"])
