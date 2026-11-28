"""
Publie automatiquement le dépôt legi-milei-v2 sur GitHub (création du repo + git push + GitHub Pages)
sans dépendre de `gh` CLI (fonctionne avec `git` + un Personal Access Token `GITHUB_TOKEN` dans `.env`).
Le token n'est JAMAIS écrit dans `.git/config` : il est passé uniquement en en-tête HTTP éphémère.
"""
from __future__ import annotations
import base64
import os
from pathlib import Path
import subprocess
import sys

from dotenv import load_dotenv
import requests

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

GH_API = "https://api.github.com"


def _gh_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def ensure_repo_and_pages(
    *,
    repo_name: str = "legi-milei-V3",
    description: str = "Simplification du droit français au crible d'une grille Milei V3 (Claude Opus 5.5, Loi vs Décret, explorateur interactif)",
    private: bool = False,
) -> dict:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        raise RuntimeError("GITHUB_TOKEN manquant dans .env.")

    headers = _gh_headers(token)
    me = requests.get(f"{GH_API}/user", headers=headers, timeout=20)
    if me.status_code != 200:
        raise RuntimeError(f"Token GitHub invalide (HTTP {me.status_code}): {me.text[:300]}")
    login = me.json()["login"]
    full_name = f"{login}/{repo_name}"

    # 1. Créer le dépôt s'il n'existe pas encore
    check = requests.get(f"{GH_API}/repos/{full_name}", headers=headers, timeout=20)
    created = False
    if check.status_code == 404:
        r = requests.post(
            f"{GH_API}/user/repos",
            headers=headers,
            json={
                "name": repo_name,
                "description": description,
                "private": private,
                "auto_init": False,
            },
            timeout=30,
        )
        if r.status_code not in (200, 201):
            raise RuntimeError(f"Échec création repo {full_name} (HTTP {r.status_code}): {r.text[:400]}")
        created = True
    elif check.status_code != 200:
        raise RuntimeError(f"Erreur vérification repo {full_name} (HTTP {check.status_code}): {check.text[:300]}")

    return {
        "login": login,
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "clone_url": f"https://github.com/{full_name}.git",
        "pages_url": f"https://{login}.github.io/{repo_name}/",
        "created": created,
    }


def enable_github_pages(full_name: str, token: str) -> str:
    headers = _gh_headers(token)
    r = requests.post(
        f"{GH_API}/repos/{full_name}/pages",
        headers=headers,
        json={"source": {"branch": "main", "path": "/docs"}},
        timeout=20,
    )
    if r.status_code in (200, 201, 409):
        return "enabled"
    return f"skipped (HTTP {r.status_code})"


def git_push_clean(clone_url: str, token: str, commit_msg: str = "Update legi-milei v2 results") -> None:
    def run_git(args: list[str], extra_auth: bool = False) -> subprocess.CompletedProcess:
        cmd = ["git", "-c", "safe.directory=*"]
        if extra_auth:
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            cmd += ["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"]
        cmd += args
        return subprocess.run(cmd, cwd=str(PROJECT_ROOT), check=True, text=True, capture_output=True)

    if not (PROJECT_ROOT / ".git").exists():
        run_git(["init", "-b", "main"])

    # Identité git locale si non définie
    u = subprocess.run(["git", "-c", "safe.directory=*", "config", "user.name"], cwd=str(PROJECT_ROOT), text=True, capture_output=True)
    if not u.stdout.strip():
        run_git(["config", "user.name", "anonyme2704"])
        run_git(["config", "user.email", "anonyme2704@users.noreply.github.com"])

    # Remote origin sans aucun token intégré
    rem = subprocess.run(["git", "-c", "safe.directory=*", "remote", "get-url", "origin"], cwd=str(PROJECT_ROOT), text=True, capture_output=True)
    if rem.returncode != 0:
        run_git(["remote", "add", "origin", clone_url])
    elif rem.stdout.strip() != clone_url:
        run_git(["remote", "set-url", "origin", clone_url])

    run_git(["add", "-A"])
    # Vérifier qu'il y a quelque chose à committer
    st = subprocess.run(["git", "-c", "safe.directory=*", "status", "--porcelain"], cwd=str(PROJECT_ROOT), text=True, capture_output=True)
    if st.stdout.strip():
        run_git(["commit", "-m", commit_msg])

    run_git(["push", "-u", "origin", "main"], extra_auth=True)


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Publie legi-milei sur GitHub + GitHub Pages.")
    parser.add_argument("repo", nargs="?", default="legi-milei-V3")
    parser.add_argument("msg", nargs="?", default="Publish legi-milei V3")
    parser.add_argument("--message", "-m", dest="msg_opt", default=None)
    args = parser.parse_args()
    repo = args.repo
    if repo.startswith("-"):
        raise ValueError(f"Nom de dépôt invalide : {repo!r}")
    msg = args.msg_opt or args.msg
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    info = ensure_repo_and_pages(repo_name=repo)
    git_push_clean(info["clone_url"], token, commit_msg=msg)
    pages_state = enable_github_pages(info["full_name"], token)
    print(f"Repo : {info['html_url']} (created={info['created']})")
    print(f"GitHub Pages : {info['pages_url']} ({pages_state})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
