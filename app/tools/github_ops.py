import io
import os
import tarfile
from pathlib import Path
from typing import Tuple
import httpx
from github import Github, GithubException

def fetch_upstream_module(module_name: str, dest_dir: Path) -> Tuple[str, str]:
    """Downloads the latest release of terraform-aws-modules/terraform-aws-<module_name>."""
    repo_slug = f"terraform-aws-modules/terraform-aws-{module_name}"
    headers = {"Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    with httpx.Client(follow_redirects=True, timeout=60.0) as client:
        rel_resp = client.get(f"https://api.github.com/repos/{repo_slug}/releases/latest", headers=headers)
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
                # Only extract root module files (skip examples/tests for speed & cleanliness)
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
    """Creates repo (if missing), pushes refactored files to feature branch, opens PR."""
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

    # Collect files to commit
    files_to_commit = {}
    for p in workspace.glob("*.tf"):
        files_to_commit[p.name] = p.read_text(encoding="utf-8")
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
