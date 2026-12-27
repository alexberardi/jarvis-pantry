"""sign_ins: the account providers a package uses, read on every ingest path, listed and filtered."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from app.models import Command
from app.services import finalize as finalize_mod
from app.services import upstream
from app.services.finalize import finalize_submission
from app.services.sign_ins import clean_sign_ins
from app.services.submission_pipeline import process_submission

from tests.test_finalize import FAKE_SHA, _manifest, _passing_result, _seed_submission
from tests.test_submission_pipeline import _approving_review, _make_repo, _seed_author
from tests.test_upstream import _repo, admin, mirror  # noqa: F401  (fixtures)

GOOD = [
    {"provider": "google", "setting": {"key": "calendar_id", "value": "primary"}},
    {"provider": "microsoft"},
]
# The valid entries plus every malformed shape: none may fail a submission.
MIXED = GOOD + [
    {"setting": {"key": "k", "value": "v"}},  # no provider
    {"provider": "yahoo"},
    "google",
    None,
]
STORED = [
    {"provider": "google", "setting": {"key": "calendar_id", "value": "primary"}},
    {"provider": "microsoft"},
]


class TestCleanSignIns:
    def test_keeps_valid_entries_and_drops_the_rest(self):
        assert clean_sign_ins(MIXED) == STORED

    def test_not_a_list_is_empty(self):
        for raw in (None, "x", {"provider": "google"}, 3):
            assert clean_sign_ins(raw) == []

    def test_malformed_setting_is_dropped_but_entry_kept(self):
        raw = [
            {"provider": "google", "setting": "calendar"},
            {"provider": "google", "setting": {"key": 1, "value": "v"}},
            {"provider": "microsoft", "setting": {"key": "k", "value": {"nested": 1}}},
            {"provider": "google", "setting": {"key": "k", "value": True, "extra": "x"}},
        ]
        assert clean_sign_ins(raw) == [
            {"provider": "google"},
            {"provider": "google"},
            {"provider": "microsoft"},
            {"provider": "google", "setting": {"key": "k", "value": True}},
        ]


def _cmd(db, name: str, sign_ins) -> None:
    author_id = db.query(Command).first().author_id  # seed_data's author
    db.add(Command(command_name=name, display_name=name, description="d", author_id=author_id,
                   latest_version="1.0.0", published=True, install_count=0, sign_ins=sign_ins))
    db.commit()


class TestIngest:
    def _finalize(self, db_session, sub, manifest):
        with patch.object(finalize_mod, "resolve_sdk_version", return_value=None):
            finalize_submission(
                db=db_session, submission=sub, manifest=manifest, review=None, author_github="finalizer",
                repo_url=sub.github_repo_url, container_result=_passing_result(), git_commit_sha=FAKE_SHA,
            )
        return db_session.query(Command).filter(Command.command_name == "widget").one()

    def test_finalize_create_and_update(self, db_session):
        sub = _seed_submission(db_session)
        cmd = self._finalize(db_session, sub, _manifest(sign_ins=MIXED))
        assert cmd.sign_ins == STORED
        # The update path: a later version that drops the field clears it.
        cmd = self._finalize(db_session, sub, _manifest(version="1.1.0", sign_ins="x"))
        assert cmd.sign_ins is None

    async def test_submission_pipeline(self, db_session, tmp_path):
        author = _seed_author(db_session)
        repo = _make_repo(tmp_path, {"sign_ins": MIXED})
        with patch("app.services.submission_pipeline.clone_repo", return_value=(repo, FAKE_SHA)), patch(
            "app.services.submission_pipeline.run_security_review", new=AsyncMock(return_value=_approving_review()),
        ), patch("app.services.finalize.resolve_sdk_version", return_value=None):
            result = await process_submission(
                repo_url="https://github.com/test/jarvis-command-widget", llm_provider="claude",
                llm_api_key="sk-test", author=author, db=db_session,
            )
        assert result["status"] == "published"
        cmd = db_session.query(Command).filter(Command.command_name == "widget").one()
        assert cmd.sign_ins == STORED

    def test_local_from_repo(self, client, admin, tmp_path, monkeypatch):  # noqa: F811
        root = _repo(tmp_path)
        manifest = root / "jarvis_package.yaml"
        manifest.write_text(manifest.read_text() + "sign_ins:\n  - provider: microsoft\n  - provider: yahoo\n  - x\n")
        monkeypatch.setattr("app.api.local_commands.clone_repo", lambda url, ref=None: (root, "ab" * 20))
        r = client.post("/v1/admin/commands/from-repo", json={"github_repo_url": "https://github.com/me/x"},
                        headers=admin)
        assert r.status_code == 200, r.text
        assert client.get("/v1/commands/my_private").json()["sign_ins"] == [{"provider": "microsoft"}]


class TestBrowse:
    def test_list_and_detail_carry_sign_ins(self, client, db_session, seed_data):
        _cmd(db_session, "gcal", STORED)
        listed = {c["command_name"]: c for c in client.get("/v1/commands").json()["commands"]}
        assert listed["gcal"]["sign_ins"] == STORED
        assert listed["get_stock_price"]["sign_ins"] == []  # existing rows: empty
        assert client.get("/v1/commands/gcal").json()["sign_ins"] == STORED
        assert client.get("/v1/commands/get_stock_price").json()["sign_ins"] == []

    def test_provider_filter(self, client, db_session, seed_data):
        _cmd(db_session, "gcal", [{"provider": "google"}])
        _cmd(db_session, "outlook", [{"provider": "microsoft", "setting": {"key": "k", "value": "v"}}])
        _cmd(db_session, "both", STORED)

        def names(provider):
            return sorted(c["command_name"] for c in client.get(f"/v1/commands?provider={provider}").json()["commands"])

        assert names("google") == ["both", "gcal"]
        assert names("microsoft") == ["both", "outlook"]
        assert names("yahoo") == []
        assert names("%") == []

    def test_provider_filter_merged(self, client, db_session, seed_data, mirror):  # noqa: F811
        _cmd(db_session, "gcal", [{"provider": "google"}])
        items = [{"command_name": "up_ms", "sign_ins": [{"provider": "microsoft"}]}, {"command_name": "plain"},
                 {"command_name": "bad", "sign_ins": "microsoft"}]
        with patch.object(upstream, "list_commands", return_value=items):
            assert [c["command_name"] for c in client.get("/v1/commands?provider=microsoft").json()["commands"]] == [
                "up_ms"]
            assert [c["command_name"] for c in client.get("/v1/commands?provider=google").json()["commands"]] == [
                "gcal"]
