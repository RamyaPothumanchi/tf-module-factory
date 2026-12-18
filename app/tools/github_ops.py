import io
import os
import tarfile
import time
from pathlib import Path
from typing import Tuple
import httpx
from github import Github, GithubException

_MODULES_CACHE = {"timestamp": 0.0, "modules": []}
CACHE_TTL_SECONDS = 3600  # Cache for 1 hour


def list_upstream_modules() -> list[str]:
    """Fetches all active terraform-aws-* module names from terraform-aws-modules on GitHub."""
    now = time.time()
    if _MODULES_CACHE["modules"] and (now - _MODULES_CACHE["timestamp"]) < CACHE_TTL_SECONDS:
        return _MODULES_CACHE["modules"]

    headers = {"Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    modules: list[str] = []
    page = 1
    with httpx.Client(follow_redirects=True, timeout=30.0) as client:
        while True:
            resp = client.get(
                "https://api.github.com/orgs/terraform-aws-modules/repos",
                params={"per_page": 100, "page": page, "type": "public"},
                headers=headers,
            )
            resp.raise_for_status()
            batch = resp.json()
            if not batch:
                break
            for repo in batch:
                name = repo.get("name", "")
                if (
                    name.startswith("terraform-aws-")
                    and not repo.get("archived", False)
                ):
                    modules.append(name.removeprefix("terraform-aws-"))
            if len(batch) < 100:
                break
            page += 1

    modules.sort()
    _MODULES_CACHE["modules"] = modules
    _MODULES_CACHE["timestamp"] = now
    return modules


def fetch_upstream_module(module_name: str, dest_dir: Path) -> Tuple[str, str]:
    """Downloads the latest release of terraform-aws-modules/terraform-aws-<module_name>."""
    repo_slug = f"terraform-aws-modules/terraform-aws-{module_name}"
    headers = {"Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    with httpx.Client(follow_redirects=True, timeout=60.0) as client:
        rel_resp = client.get(
            f"https://api.github.com/repos/{repo_slug}/releases/latest",
            headers=headers,
        )
        rel_resp.raise_for_status()
        release = rel_resp.json()
        tag = release["tag_name"]
        tarball_url = release["tarball_url"]

        tar_resp = client.get(tarball_url, headers=headers)
        tar_resp.raise_for_status()

    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tar_resp.content), mode="r:gz") as tar:
        members = tar.getmembers()
        prefix = members[0].name.split("/")[0] + "/"
        for m in members:
            if m.name.startswith(prefix):
                rel_path = m.name[len(prefix):]
                # Only extract root module files (skip upstream examples/tests for cleanliness)
                if not rel_path or "/" in rel_path:
                    continue
                m.name = rel_path
                tar.extract(m, path=dest_dir)

    return repo_slug, tag


def create_module_pr(
    target_repo_name: str,
    upstream_slug: str,
    upstream_tag: str,
    workspace: Path,
    tfvars_example: str,
    migration_notes: str,
) -> str:
    """Creates repo (if missing), pushes root & nested files to a feature branch, and opens a PR."""
    token = os.environ["GITHUB_TOKEN"]
    gh = Github(token)
    user = gh.get_user()

    try:
        repo = user.get_repo(target_repo_name)
    except GithubException as e:
        if e.status == 404:
            repo = user.create_repo(
                name=target_repo_name,
                description=f"Internal hardened fork of {upstream_slug} ({upstream_tag})",
                auto_init=True,
                private=False,
            )
        else:
            raise

    default_branch = repo.default_branch
    branch_name = f"feat/upstream-{upstream_tag}"

    base_ref = repo.get_git_ref(f"heads/{default_branch}")
    try:
        repo.create_git_ref(ref=f"refs/heads/{branch_name}", sha=base_ref.object.sha)
    except GithubException as e:
        if e.status != 422:  # Branch already exists
            raise

    # Collect root .tf files AND nested example files (skip .terraform cache)
    files_to_commit = {}
    for p in sorted(workspace.rglob("*")):
        if not p.is_file():
            continue
        if ".terraform" in p.parts:
            continue
        rel = p.relative_to(workspace).as_posix()
        if p.suffix == ".tf" or p.name == "terraform.tfvars.example":
            files_to_commit[rel] = p.read_text(encoding="utf-8")

    # Root-level convenience files
    files_to_commit["terraform.tfvars.example"] = tfvars_example
    files_to_commit["MIGRATION_NOTES.md"] = migration_notes

    for filename, content in files_to_commit.items():
        commit_msg = f"refactor: update {filename} from {upstream_slug} {upstream_tag}"
        try:
            existing = repo.get_contents(filename, ref=branch_name)
            repo.update_file(filename, commit_msg, content, existing.sha, branch=branch_name)
        except GithubException as e:
            if e.status == 404:
                repo.create_file(filename, commit_msg, content, branch=branch_name)
            else:
                raise

    pr = repo.create_pull(
        title=f"feat: sync and harden {upstream_slug} {upstream_tag}",
        body=migration_notes,
        head=branch_name,
        base=default_branch,
    )
    return pr.html_url
