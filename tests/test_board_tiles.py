"""Board tiles on a listing (jarvis-server docs/PACKAGE-TILES.md P8): checked by the harness with
the SDK, kept on the version by finalize, shown by the detail endpoint."""
import json
from unittest.mock import patch

import pytest

from app.models import CommandVersion
from app.services import finalize as finalize_mod
from app.services import test_harness
from app.services.board_tiles import board_tiles_from_output, clean_board_tiles
from app.services.container_test import ContainerTestResult
from app.services.finalize import finalize_submission
from tests.test_finalize import FAKE_SHA, _manifest, _seed_submission

TILE = {"command": "get_weather", "id": "now", "title": "Weather", "shape": "value", "scope": "household"}


class TestClean:
    def test_keeps_well_formed_entries_only(self):
        raw = [TILE, {**TILE, "shape": "html"}, {**TILE, "scope": "everyone"}, {**TILE, "title": ""},
               {**TILE, "title": "x" * 81}, "nope", {**TILE, "id": 3}]
        assert clean_board_tiles(raw) == [TILE]

    def test_drops_other_keys_and_caps_the_list(self):
        assert clean_board_tiles([{**TILE, "script": "alert(1)"}]) == [TILE]
        assert len(clean_board_tiles([TILE] * 50)) == 20
        assert clean_board_tiles({"a": 1}) == []

    def test_reads_the_harness_output(self):
        assert board_tiles_from_output(json.dumps({"board_tiles": [TILE]})) == [TILE]
        assert board_tiles_from_output("not json") == []
        assert board_tiles_from_output("[]") == []


COMMAND = """\
from jarvis_command_sdk import IJarvisCommand, BoardTile, ValueTile, CommandResponse

class Weather(IJarvisCommand):
    command_name = "get_weather"
    description = "Weather"
    parameters = []
    required_secrets = []
    keywords = ["weather"]
    def generate_prompt_examples(self):
        return []
    def generate_adapter_examples(self):
        return []
    def run(self, request_info, **kwargs):
        return CommandResponse.success_response(context_data={{}})
    @property
    def board_tiles(self):
        return {tiles}
{tile_data}
"""
TILE_DATA = "    def tile_data(self, tile_id, params, request_info):\n        return ValueTile(value='1', label='x')\n"


def _harness(tmp_path, monkeypatch, tiles: str, tile_data: str = TILE_DATA) -> tuple[dict, list]:
    pytest.importorskip("jarvis_command_sdk.board_tiles")
    (tmp_path / "weather_cmd.py").write_text(COMMAND.format(tiles=tiles, tile_data=tile_data))
    monkeypatch.setattr(test_harness, "_REPO_DIR", str(tmp_path))
    monkeypatch.setattr(test_harness, "_BOARD_TILES", [])
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(__import__("sys").modules, "weather_cmd", raising=False)
    results: dict = {}
    test_harness._run_command_tests(lambda name, ok, err=None: results.__setitem__(name, (ok, err)), "weather_cmd.py")
    return results, test_harness._BOARD_TILES


class TestHarness:
    def test_a_good_declaration_passes_and_is_listed(self, tmp_path, monkeypatch):
        results, tiles = _harness(tmp_path, monkeypatch, '[BoardTile(id="now", title="Weather", shape="value")]')
        assert results["board_tiles"] == (True, None)
        assert tiles == [TILE]

    def test_tiles_without_tile_data_fail_review(self, tmp_path, monkeypatch):
        results, tiles = _harness(tmp_path, monkeypatch, '[BoardTile(id="now", title="Weather", shape="value")]', "")
        assert results["board_tiles"][0] is False
        assert "tile_data" in results["board_tiles"][1]
        assert tiles == []

    def test_a_bad_shape_fails_review(self, tmp_path, monkeypatch):
        results, _ = _harness(tmp_path, monkeypatch, '[BoardTile(id="now", title="Weather", shape="chart")]')
        assert results["board_tiles"][0] is False

    def test_no_tiles_passes(self, tmp_path, monkeypatch):
        results, tiles = _harness(tmp_path, monkeypatch, "[]")
        assert results["board_tiles"] == (True, None)
        assert tiles == []


def _finalize(db_session, manifest, raw_output):
    sub = _seed_submission(db_session)
    result = ContainerTestResult(passed=True, summary="2/2 passed", test_count=2, pass_count=2, fail_count=0,
                                 raw_output=raw_output)
    with patch.object(finalize_mod, "resolve_sdk_version", return_value=None):
        finalize_submission(db=db_session, submission=sub, manifest=manifest, review=None, author_github="finalizer",
                            repo_url=sub.github_repo_url, container_result=result, git_commit_sha=FAKE_SHA)
    return db_session.query(CommandVersion).filter(CommandVersion.version == "1.0.0").first()


class TestFinalize:
    def test_keeps_the_harness_tiles(self, db_session):
        ver = _finalize(db_session, _manifest(), json.dumps({"board_tiles": [TILE]}))
        assert ver.manifest_json["board_tiles"] == [TILE]

    def test_never_keeps_the_authors_own(self, db_session):
        ver = _finalize(db_session, _manifest(board_tiles=[{**TILE, "title": "Spoofed"}]), json.dumps({"tests": []}))
        assert "board_tiles" not in ver.manifest_json


class TestDetail:
    def test_the_listing_shows_the_latest_versions_tiles(self, db_session, client, seed_data):
        db_session.add(CommandVersion(command_id=1, version="1.1.0", git_tag="v1.1.0", danger_rating=2,
                                      min_jarvis_version="0.9.0",
                                      manifest_json={"name": "get_stock_price", "board_tiles": [TILE, {"id": "bad"}]}))
        db_session.commit()
        assert client.get("/v1/commands/get_stock_price").json()["board_tiles"] == [TILE]

    def test_none_is_an_empty_list(self, client, seed_data):
        assert client.get("/v1/commands/get_stock_price").json()["board_tiles"] == []
