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
from jarvis_command_sdk import IJarvisCommand, BoardTile, ValueTile, ListTile, CommandResponse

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
        results, _ = _harness(tmp_path, monkeypatch, '[BoardTile(id="now", title="Weather", shape="gauge")]')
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


class TestPreview:
    VALUE = {"shape": "value", "value": "72°", "label": "Sunny", "icon": "weather-sunny", "detail": "H 78 · L 61",
             "buttons": []}

    def test_a_value_preview_is_kept(self):
        assert clean_board_tiles([{**TILE, "preview": self.VALUE}]) == [{**TILE, "preview": self.VALUE}]

    def test_unknown_fields_and_button_callbacks_are_dropped(self):
        raw = {**self.VALUE, "html": "<b>", "buttons": [{"label": "Add", "callback": "x", "data": {"a": 1}}] * 3}
        assert clean_board_tiles([{**TILE, "preview": raw}])[0]["preview"]["buttons"] == [{"label": "Add"}] * 2
        assert "html" not in clean_board_tiles([{**TILE, "preview": raw}])[0]["preview"]

    def test_a_bad_preview_is_dropped_but_the_tile_stays(self):
        for bad in [{**self.VALUE, "shape": "list"}, {**self.VALUE, "value": ""}, {**self.VALUE, "value": "x" * 21}, "72°"]:
            assert clean_board_tiles([{**TILE, "preview": bad}]) == [TILE]
        assert "icon" not in clean_board_tiles([{**TILE, "preview": {**self.VALUE, "icon": "../x"}}])[0]["preview"]

    def test_a_list_preview_is_bounded(self):
        rows = [{"title": f"Item {i}", "subtitle": "s", "icon": "cart", "x": 1} for i in range(8)]
        p = clean_board_tiles([{**TILE, "shape": "list", "preview": {"shape": "list", "rows": rows, "more": -3}}])[0]["preview"]
        assert len(p["rows"]) == 5 and p["rows"][0] == {"title": "Item 0", "icon": "cart", "subtitle": "s"}
        assert p["more"] == 0

    def test_a_status_preview_keeps_a_valid_progress(self):
        raw = {"shape": "status", "title": "Dryer", "status": "Drying", "progress": 0.4, "ends_at": "2026-01-01T00:00:00Z"}
        p = clean_board_tiles([{**TILE, "shape": "status", "preview": raw}])[0]["preview"]
        assert p == {"shape": "status", "title": "Dryer", "status": "Drying", "progress": 0.4, "buttons": []}
        raw["progress"] = 3
        assert "progress" not in clean_board_tiles([{**TILE, "shape": "status", "preview": raw}])[0]["preview"]

    def test_a_chart_preview_is_rebuilt_and_bounded(self):
        t0 = 1797357600000
        raw = {"shape": "chart", "kind": "line", "unit": "°F", "html": "<b>", "series": [
            {"label": "Temperature", "points": [[t0, 41], [t0 + 1, None], [t0 + 2, "72"], [True, 1], [t0 + 3, float("nan")], [t0]], "x": 1},
            {"label": "", "points": []},
        ] + [{"label": f"S{i}", "points": [[t0, i]] * 600} for i in range(5)]}
        p = clean_board_tiles([{**TILE, "shape": "chart", "preview": raw}])[0]["preview"]
        assert p["kind"] == "line" and p["unit"] == "°F" and "html" not in p
        assert p["series"][0] == {"label": "Temperature", "points": [[t0, 41.0], [t0 + 1, None]]}
        assert len(p["series"]) == 4 and len(p["series"][1]["points"]) == 500

    def test_a_bad_chart_preview_is_dropped_but_the_tile_stays(self):
        chart = {**TILE, "shape": "chart"}
        for bad in [{"shape": "chart", "kind": "pie", "unit": "", "series": [{"label": "a", "points": []}]},
                    {"shape": "chart", "kind": "line", "unit": "x" * 13, "series": [{"label": "a", "points": []}]},
                    {"shape": "chart", "kind": "line", "unit": "%", "series": []}]:
            assert clean_board_tiles([{**chart, "preview": bad}]) == [chart]

    def test_the_harness_lists_a_chart_preview(self, tmp_path, monkeypatch):
        sdk = pytest.importorskip("jarvis_command_sdk")
        if not hasattr(sdk, "ChartTile"):
            pytest.skip("SDK before 0.30.0")
        # COMMAND imports only what every SDK has, so the chart classes come in by module.
        preview = ("__import__('jarvis_command_sdk').ChartTile(kind='line', unit='°F', series=["
                   "__import__('jarvis_command_sdk').ChartSeries('Temperature', [(__import__('datetime')"
                   ".datetime(2026, 12, 15, tzinfo=__import__('datetime').timezone.utc), 41.5)])])")
        results, tiles = _harness(tmp_path, monkeypatch,
                                  f'[BoardTile(id="now", title="Weather", shape="chart", preview={preview})]')
        assert results["board_tiles"] == (True, None)
        assert tiles[0]["preview"] == {"shape": "chart", "kind": "line", "unit": "°F", "buttons": [],
                                       "series": [{"label": "Temperature", "points": [[1797292800000, 41.5]]}]}

    def test_the_harness_lists_the_preview(self, tmp_path, monkeypatch):
        pytest.importorskip("jarvis_command_sdk.board_tiles")
        if not hasattr(BoardTileSDK, "__dataclass_fields__") or "preview" not in BoardTileSDK.__dataclass_fields__:
            pytest.skip("SDK before 0.26.0")
        results, tiles = _harness(tmp_path, monkeypatch,
                                  '[BoardTile(id="now", title="Weather", shape="value", preview=ValueTile(value="72°", label="Sunny"))]')
        assert results["board_tiles"] == (True, None)
        assert tiles[0]["preview"] == {"shape": "value", "value": "72°", "label": "Sunny", "buttons": []}

    def test_a_preview_of_the_wrong_shape_fails_review(self, tmp_path, monkeypatch):
        pytest.importorskip("jarvis_command_sdk.board_tiles")
        if "preview" not in getattr(BoardTileSDK, "__dataclass_fields__", {}):
            pytest.skip("SDK before 0.26.0")
        results, _ = _harness(tmp_path, monkeypatch,
                              '[BoardTile(id="now", title="Weather", shape="value", preview=ListTile(rows=[]))]')
        assert results["board_tiles"][0] is False


try:
    from jarvis_command_sdk import BoardTile as BoardTileSDK
except ImportError:  # pragma: no cover
    BoardTileSDK = None
