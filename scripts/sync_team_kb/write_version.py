#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成并刷新祥新团队知识库根目录 VERSION.json（跨 GitHub 与飞书镜像统一版本基准）。

用途：
- 解决「GitHub 有 commit 但飞书云盘没有 .git，两边没法用同一口径比对版本」的问题。
- 每次发版/自动同步前调用本脚本，从 CHANGELOG.md 提取最新版本、日期、摘要，结合 git HEAD 与
  关键文件清单哈希，写入 `VERSION.json`。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import re
import subprocess
import sys

TEAM_KB = pathlib.Path("/Users/mac/obsidian/祥新团队知识库")
CHANGELOG = TEAM_KB / "CHANGELOG.md"
VERSION_FILE = TEAM_KB / "VERSION.json"


def parse_latest_changelog(changelog_path: pathlib.Path) -> dict:
    if not changelog_path.exists():
        return {"version": "v0.0", "release_date": "", "summary": "", "contributor": ""}
    for ln in changelog_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = re.match(
            r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*(v\d+\.\d+(?:\.\d+)?)\s*\|\s*(.+?)\s*\|\s*(.+?)\s*\|$",
            ln.strip(),
        )
        if m:
            summary = re.sub(r"\*\*([^*]+)\*\*", r"\1", m.group(3)).strip()
            return {
                "version": m.group(2).strip(),
                "release_date": m.group(1).strip(),
                "summary": summary[:220],
                "contributor": m.group(4).strip(),
            }
    return {"version": "v0.0", "release_date": "", "summary": "", "contributor": ""}


def get_git_info(repo: pathlib.Path) -> tuple[str, str]:
    try:
        r1 = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        commit = r1.stdout.strip() if r1.returncode == 0 else ""
        r2 = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
        branch = r2.stdout.strip() if r2.returncode == 0 else "main"
        return commit, branch
    except Exception:
        return "", "main"


def compute_manifest_fingerprint(repo: pathlib.Path) -> tuple[str, int]:
    """计算团队库除 .git/.obsidian/VERSION.json 外的内容指纹（用于飞书云盘无 git 场景精确校验）。"""
    h = hashlib.sha256()
    count = 0
    skip_dirs = {".git", ".obsidian", "__pycache__", ".venv", "_我的笔记"}
    for p in sorted(repo.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(repo)
        if any(part in skip_dirs for part in rel.parts):
            continue
        if rel.name in {".DS_Store", "VERSION.json"}:
            continue
        count += 1
        st = p.stat()
        h.update(f"{rel.as_posix()}:{st.st_size}\n".encode("utf-8"))
        # 核心入口与规则文件纳入全文哈希，确保小改动必变指纹
        if rel.parts[0] in {"01-部门规则", "02-客服话术", ".workbuddy"} or rel.name in {
            "AGENTS.md", "CLAUDE.md", "CHANGELOG.md", "README.md"
        }:
            try:
                h.update(p.read_bytes())
            except OSError:
                pass
    return h.hexdigest()[:16], count


def build_version_payload(repo: pathlib.Path) -> dict:
    meta = parse_latest_changelog(repo / "CHANGELOG.md")
    commit, branch = get_git_info(repo)
    fingerprint, file_count = compute_manifest_fingerprint(repo)
    return {
        "schema": "xiangxin-team-kb-version/v1",
        "version": meta["version"],
        "release_date": meta["release_date"],
        "updated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "git_branch": branch,
        "git_commit": commit,
        "content_fingerprint": fingerprint,
        "file_count": file_count,
        "contributor": meta["contributor"],
        "summary": meta["summary"],
        "github_repo": "6j5tnmyqyw-star/xiangxin-team-kb",
        "feishu_mirror_folder": "H6r9fnWASlUgFXdju68csErLnXc",
    }


def main() -> int:
    repo = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else TEAM_KB
    payload = build_version_payload(repo)
    out_path = repo / "VERSION.json"
    # 若仅 updated_at 变化而内容指纹、版本、commit 都没变，避免制造空 git diff
    if out_path.exists():
        try:
            old = json.loads(out_path.read_text(encoding="utf-8"))
            same = all(
                old.get(k) == payload.get(k)
                for k in ("version", "release_date", "content_fingerprint", "file_count", "summary", "contributor")
            )
            if same:
                print(f"[VERSION.json] 无变更，保持 {old.get('version')} ({old.get('content_fingerprint')})")
                return 0
        except Exception:
            pass
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[VERSION.json] 已更新 -> {payload['version']} (fp={payload['content_fingerprint']}, files={payload['file_count']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
