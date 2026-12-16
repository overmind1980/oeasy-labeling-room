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
import tempfile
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

    # ---- 7. 把本地也同步到同一个 SHA ----
    #
    # 为什么需要：API 建的 commit 对象和本地 git 建的字节格式不完全一样
    # （时区表示、消息尾部换行），SHA 会对不上。
    # 结果就是本地 git 以为还没推过，下次 push 会说 "non-fast-forward"。
    #
    # 解决办法：按远程的真实元数据重建出字节完全一致的 commit 对象，
    # 用 git hash-object -t commit -w 写进本地对象库，再更新本地引用。
    sync_local(commit["sha"], api_base, userpass, args.branch)


def sync_local(remote_sha: str, api_base: str, userpass: str, branch: str):
    """重建与远程字节一致的 commit 对象，同步本地 main/origin/main"""
    import hashlib

    d = api("GET", f"{api_base}/git/commits/{remote_sha}", userpass)
    tree = d["tree"]["sha"]
    parent = d["parents"][0]["sha"]
    name = d["author"]["name"]
    email = d["author"]["email"]
    msg = d["message"].encode()

    # 时间戳：GitHub 返回的是 UTC ISO 字符串，转 epoch
    import datetime
    dt = datetime.datetime.fromisoformat(d["author"]["date"].replace("Z", "+00:00"))
    epoch = int(dt.timestamp())

    # 穷举：时区表示（GitHub 实际用 +0800）、消息尾部换行
    found = None
    for tz in ("+0800", "+0000"):
        for mb in (msg, msg + b"\n"):
            obj = (
                f"tree {tree}\nparent {parent}\n"
                f"author {name} <{email}> {epoch} {tz}\n"
                f"committer {name} <{email}> {epoch} {tz}\n\n"
            ).encode() + mb
            h = hashlib.sha1(b"commit %d\0" % len(obj) + obj).hexdigest()
            if h == remote_sha:
                found = obj
                break
        if found:
            break

    if not found:
        print("⚠️ 未能重建字节一致的 commit 对象——本地与远程 SHA 会不一致")
        print("   （不影响远程内容，但下次 git push 需先 git fetch）")
        return

    obj_file = Path(tempfile.gettempdir()) / "api_push_commit_obj.bin"
    obj_file.write_bytes(found)
    sha = subprocess.run(
        ["git", "hash-object", "-t", "commit", "-w", str(obj_file)],
        cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()

    for ref in (f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"):
        subprocess.run(["git", "update-ref", ref, sha], cwd=ROOT, check=True)

    print(f"✅ 本地已同步到同一 SHA：{sha[:8]}")


if __name__ == "__main__":
    main()
