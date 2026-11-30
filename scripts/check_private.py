#!/usr/bin/env python3
"""Exit 0 only if the GitHub repo behind `origin` is private.

Used by the pre-commit hook (when resumes/ is staged) and by every workflow.
Uses GITHUB_TOKEN/GH_TOKEN if set, otherwise the `gh` CLI.
"""
import json, os, re, subprocess, sys, urllib.request


def repo_slug() -> str:
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    url = subprocess.check_output(["git", "remote", "get-url", "origin"], text=True).strip()
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?$", url)
    if not m:
        sys.exit(f"privacy check: cannot parse origin URL {url!r}")
    return m.group(1)


def is_private(slug: str) -> bool:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{slug}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
    else:
        data = json.loads(subprocess.check_output(["gh", "api", f"repos/{slug}"], text=True))
    return data.get("private") is True and data.get("visibility") != "public"


def main() -> None:
    slug = repo_slug()
    try:
        private = is_private(slug)
    except Exception as e:  # fail closed
        sys.exit(f"privacy check FAILED for {slug}: {e}. Refusing to continue.")
    if not private:
        sys.exit(f"privacy check: {slug} is PUBLIC. Refusing to commit or run with resumes. Make it private first.")
    print(f"privacy check: {slug} is private")


if __name__ == "__main__":
    main()
