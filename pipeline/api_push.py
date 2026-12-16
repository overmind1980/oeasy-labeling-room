#!/usr/bin/env python3
# ============================================================
# 用 GitHub Git Data API 推送（绕过 git 协议主机的网络问题）
#
# 背景：某些网络环境下 github.com:443 不通，但 api.github.com 通。
#      git push 走 git-https 协议需要连 github.com，会超时。
#      但 REST API 只连 api.github.com，可以用 API 直接构造提交。
#
# 用法：
#   python3 pipeline/api_push.py --branch main
#
# 做法（Git Data API 三步）：
#   1. 对每个变更文件 create blob（拿 sha）
#   2. create tree（基于远程 base commit 的 tree，加变更文件）
#   3. create commit → update ref
# ============================================================

import argparse
import base64
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent


def get_cred():
    """从 ~/.git-credentials 取 GitHub 凭据（只用于 API 调用，不打印）"""
    cf = Path.home() / ".git-credentials"
    if not cf.exists():
        raise SystemExit("❌ 找不到 ~/.git-credentials")
    for line in cf.read_text(encoding="utf-8").splitlines():
        if "github.com" in line:
            rest = line.split("https://", 1)[-1]
            userpass = rest.split("@github.com", 1)[0]
            return userpass
    raise SystemExit("❌ ~/.git-credentials 里没有 github.com 的凭据")


def api(method, url, userpass, body=None):
    """调 GitHub REST API"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Basic {base64.b64encode(userpass.encode()).decode()}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read().decode()
    return json.loads(raw) if raw else None


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True,
                          text=True, check=True).stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="overmind1980/oeasy-labeling-room")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--message", default="")
    args = ap.parse_args()

    userpass = get_cred()
    api_base = f"https://api.github.com/repos/{args.repo}"

    # ---- 1. 找远程当前的 HEAD commit ----
    ref = api("GET", f"{api_base}/git/ref/heads/{args.branch}", userpass)
    remote_sha = ref["object"]["sha"]
    print(f"远程 {args.branch} 当前: {remote_sha[:8]}")

    base_commit = api("GET", f"{api_base}/git/commits/{remote_sha}", userpass)
    base_tree = base_commit["tree"]["sha"]

    # ---- 2. 收集本地变更文件 ----
    #   以远程 commit 为基准，取本地 HEAD 相对它的差异
    diff = subprocess.run(
        ["git", "diff", "--name-only", "-z", remote_sha, "HEAD"],
        cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    files = [f for f in diff.split("\0") if f]
    if not files:
        print("没有变更需要推送")
        return

    # 删除的文件要标成 null
    deleted = subprocess.run(
        ["git", "diff", "--diff-filter=D", "--name-only", "-z", remote_sha, "HEAD"],
        cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    deleted_set = {f for f in deleted.split("\0") if f}

    print(f"待推送 {len(files)} 个文件")

    # ---- 3. 逐个建 blob ----
    entries = []
    for f in files:
        if f in deleted_set:
            entries.append({"path": f, "mode": "100644", "type": "blob", "sha": None})
            print(f"  D {f}")
            continue
        content = (ROOT / f).read_bytes()
        blob = api("POST", f"{api_base}/git/blobs", userpass, {
            "content": base64.b64encode(content).decode(),
            "encoding": "base64",
        })
        mode = "100755" if (ROOT / f).stat().st_mode & 0o111 else "100644"
        entries.append({"path": f, "mode": mode, "type": "blob", "sha": blob["sha"]})
        print(f"  M {f}  ({len(content)} bytes)")

    # ---- 4. 建 tree ----
    tree = api("POST", f"{api_base}/git/trees", userpass, {
        "base_tree": base_tree,
        "tree": entries,
    })
    print(f"tree: {tree['sha'][:8]}")

    # ---- 5. 建 commit ----
    msg = args.message or git("log", "-1", "--pretty=%B", "HEAD").strip()
    author = git("log", "-1", "--pretty=%an", "HEAD")
    email = git("log", "-1", "--pretty=%ae", "HEAD")
    commit = api("POST", f"{api_base}/git/commits", userpass, {
        "message": msg,
        "tree": tree["sha"],
        "parents": [remote_sha],
        "author": {"name": author, "email": email},
    })
    print(f"commit: {commit['sha'][:8]}")

    # ---- 6. 更新 ref ----
    updated = api("PATCH", f"{api_base}/git/refs/heads/{args.branch}", userpass, {
        "sha": commit["sha"],
        "force": False,
    })
    print(f"✅ 已推送 {args.branch} → {updated['object']['sha'][:8]}")


if __name__ == "__main__":
    main()
