"""Shared publish/reject logic for the submission pipeline.

Both the in-process worker (LocalRunner) and the async callback endpoint
(GitHubActionsRunner) land here once a container-test result is known.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Author, Command, CommandVersion, SecurityReport, Submission
from .board_tiles import board_tiles_from_output
from .container_test import ContainerTestResult
from .security_review import SecurityReviewResult
from .sign_ins import clean_sign_ins

logger = logging.getLogger(__name__)


def resolve_sdk_version() -> str | None:
    """Version of the jarvis_command_sdk this Pantry validates against.

    Tries a direct import from the settings.sdk_path checkout first (the
    same tree the local container-test base image is built from), then
    falls back to the pip-installed package (the Fly image installs the
    SDK without keeping a checkout). Returns None when neither is
    loadable — callers must leave the manifest untouched.
    """
    sdk_path = Path(get_settings().sdk_path)
    pkg_dir = sdk_path / "jarvis_command_sdk"
    try:
        spec = importlib.util.spec_from_file_location(
            "jarvis_command_sdk",
            pkg_dir / "__init__.py",
            submodule_search_locations=[str(pkg_dir)],
        )
        if spec is None or spec.loader is None:
            raise ImportError(f"no importable jarvis_command_sdk at {pkg_dir}")
        module = importlib.util.module_from_spec(spec)
        # Register under the real name so the SDK's relative imports
        # resolve, then restore — this probe must not shadow a
        # pip-installed SDK for the rest of the process.
        previous = sys.modules.get("jarvis_command_sdk")
        sys.modules["jarvis_command_sdk"] = module
        try:
            spec.loader.exec_module(module)
            return str(module.__version__)
        finally:
            if previous is not None:
                sys.modules["jarvis_command_sdk"] = previous
            else:
                sys.modules.pop("jarvis_command_sdk", None)
    except Exception as checkout_err:
        try:
            return str(importlib.import_module("jarvis_command_sdk").__version__)
        except Exception as installed_err:
            logger.warning(
                "Could not resolve SDK version (checkout %s: %s; installed: %s) — "
                "min_sdk_version left to the author's manifest",
                sdk_path, checkout_err, installed_err,
            )
            return None


def ensure_min_sdk_version(manifest: dict[str, Any]) -> None:
    """Auto-set min_sdk_version to the validation SDK's version.

    Authors who declare their own floor keep it. When the SDK version
    can't be resolved the field is left absent (nodes treat absent as
    "always passes") rather than blocking the publish.
    """
    if manifest.get("min_sdk_version"):
        return
    sdk_version = resolve_sdk_version()
    if sdk_version:
        manifest["min_sdk_version"] = sdk_version


_SKIP_SUMMARIES = {"SKIP - Docker not available", "SKIP - SDK not available"}


def _review_to_json(review: SecurityReviewResult | None) -> dict[str, Any] | None:
    if review is None:
        return None
    if is_dataclass(review):
        return asdict(review)
    return review  # type: ignore[return-value]


def _review_from_json(data: dict[str, Any] | None) -> SecurityReviewResult | None:
    if not data:
        return None
    return SecurityReviewResult(
        danger_score=data["danger_score"],
        summary=data["summary"],
        concerns=data.get("concerns", []),
        recommendation=data["recommendation"],
        raw_response=data.get("raw_response", {}),
    )


def build_dispatch_context(
    *,
    manifest: dict[str, Any],
    review: SecurityReviewResult | None,
    author_github: str,
    repo_url: str,
    git_commit_sha: str | None = None,
) -> dict[str, Any]:
    """Serialize everything the finalize step needs when the container test
    runs out-of-process (e.g. GitHub Actions) and finalization happens later
    via the callback endpoint."""
    return {
        "manifest": manifest,
        "review": _review_to_json(review),
        "author_github": author_github,
        "repo_url": repo_url,
        "git_commit_sha": git_commit_sha,
    }


# The operator bulk-upload author (app/api/admin_bulk.py). It curates the
# catalogue, so it may publish new versions of any package.
OPERATOR_GITHUB_USERNAME = "pantry-operator"


def may_publish_to(db: Session, existing: Command | None, author_id: int) -> bool:
    """Whether ``author_id`` may publish a version of the package ``existing``.

    A new name is free; an existing package takes versions only from its own
    author or the operator. Without this, any GitHub user could publish a repo
    whose manifest reuses a popular package's name and repoint that package
    at their code.
    """
    if existing is None or existing.author_id == author_id:
        return True
    submitter = db.get(Author, author_id)
    return (
        submitter is not None
        and submitter.github_username == OPERATOR_GITHUB_USERNAME
        and submitter.github_id == 0
    )


def finalize_submission(
    *,
    db: Session,
    submission: Submission,
    manifest: dict[str, Any],
    review: SecurityReviewResult | None,
    author_github: str,
    repo_url: str,
    container_result: ContainerTestResult,
    git_commit_sha: str | None = None,
) -> None:
    """Apply the container-test outcome: either publish or reject."""

    submission.container_test_result = container_result.to_dict()

    # Reject path — container tests failed and were not a known skip.
    if not container_result.passed and container_result.summary not in _SKIP_SUMMARIES:
        submission.status = "rejected"
        error_detail = container_result.summary
        if container_result.errors:
            error_detail += " | " + "; ".join(container_result.errors[:3])
        submission.error_message = f"Container tests failed: {error_detail}"
        submission.completed_at = datetime.now(timezone.utc)
        db.commit()
        logger.info("Submission %d rejected: %s", submission.id, error_detail)
        return

    # Publish path — validation passed; pin the SDK floor before any rows
    # are written so manifest_json carries it.
    ensure_min_sdk_version(manifest)
    # The listing's board tiles are only what the harness checked, never the author's word.
    manifest.pop("board_tiles", None)
    if tiles := board_tiles_from_output(container_result.raw_output):
        manifest["board_tiles"] = tiles

    command_name = manifest["name"]
    version = manifest.get("version", "0.1.0")
    components = manifest.get("components", [])
    is_bundle = len(components) > 1 or (
        len(components) == 1 and components[0].get("type") != "command"
    ) or (
        len(components) == 1 and "/" in components[0].get("path", "")
    )
    package_type = "bundle" if is_bundle else "command"
    danger_rating = review.danger_score if review else None

    existing = db.query(Command).filter(Command.command_name == command_name).first()
    if not may_publish_to(db, existing, submission.author_id):
        # Re-checked here, not only at submit time: another author may have
        # published the name while this submission was in the queue.
        submission.status = "rejected"
        submission.error_message = f"Package name '{command_name}' belongs to another author"
        submission.completed_at = datetime.now(timezone.utc)
        db.commit()
        logger.warning(
            "Submission %d rejected: %s is owned by author %d, not %d",
            submission.id, command_name, existing.author_id, submission.author_id,
        )
        return
    if existing:
        command = existing
        command.description = manifest.get("description", command.description)
        command.display_name = manifest.get("display_name", command.display_name)
        command.github_repo_url = repo_url
        command.categories = manifest.get("categories", [])
        command.platforms = manifest.get("platforms", [])
        command.license = manifest.get("license")
        command.latest_version = version
        command.package_type = package_type
        command.components = components if components else None
        command.sign_ins = clean_sign_ins(manifest.get("sign_ins")) or None
        if danger_rating is not None:
            command.danger_rating = danger_rating
    else:
        author = db.query(Author).filter(Author.github_username == author_github).first()
        if not author:
            author = Author(
                github_id=0,
                github_username=author_github,
                display_name=author_github,
            )
            db.add(author)
            db.flush()

        command = Command(
            command_name=command_name,
            display_name=manifest.get("display_name", command_name),
            description=manifest.get("description", ""),
            github_repo_url=repo_url,
            author_id=author.id,
            latest_version=version,
            categories=manifest.get("categories", []),
            platforms=manifest.get("platforms", []),
            license=manifest.get("license", "MIT"),
            danger_rating=danger_rating,
            package_type=package_type,
            components=components if components else None,
            sign_ins=clean_sign_ins(manifest.get("sign_ins")) or None,
        )
        db.add(command)
        db.flush()

    report_id = None
    if review:
        report = SecurityReport(
            command_id=command.id,
            version=version,
            ai_review_summary=review.summary,
            ai_danger_score=review.danger_score,
            ai_concerns=review.concerns,
            ai_recommendation=review.recommendation,
            overall_danger_rating=review.danger_score,
            raw_ai_response=review.raw_response,
        )
        db.add(report)
        db.flush()
        report_id = report.id

    existing_ver = db.query(CommandVersion).filter(
        CommandVersion.command_id == command.id,
        CommandVersion.version == version,
    ).first()
    if not existing_ver:
        db.add(CommandVersion(
            command_id=command.id,
            version=version,
            git_tag=f"v{version}",
            git_commit_sha=git_commit_sha,
            manifest_json=manifest,
            danger_rating=danger_rating,
            security_report_id=report_id,
            min_jarvis_version=manifest.get("min_jarvis_version", "0.9.0"),
        ))

    command.published = True

    submission.command_id = command.id
    submission.status = "published"
    submission.completed_at = datetime.now(timezone.utc)
    submission.callback_nonce = None  # single-use, consume after finalize
    db.commit()
    logger.info("Submission %d published as %s", submission.id, command_name)
