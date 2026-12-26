#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""祥新团队知识库 · 同事端统一自动同步 + 飞书版本对齐回执上报工具（Windows / macOS 通用）.

特点：
- 零第三方依赖（纯 Python 标准库）
- 零密钥（完全复用本机已授权的 `lark-cli --as user` 与 git）
- 双渠道自动适配：
  * 有 `.git` 目录 -> 自动走 GitHub `git pull --ff-only origin main`（直连优先 + 本地常见代理自动兜底）
  * 无 `.git` 目录 -> 自动走飞书云盘 `lark-cli drive +pull` 增量同步镜像文件夹
- 每次同步后自动读取根目录 `VERSION.json`，把本机版本号、内容指纹、时间、结果上报到飞书
  「📦 团队知识库 · 版本对齐台账」（更新本人状态行 + 追加流水日志），同时落本地 `.sync_logs/sync.log`。

用法：
  python3 scripts/sync_team_kb/sync_team_kb.py --name 珊珊
  python3 scripts/sync_team_kb/sync_team_kb.py                # 读取已保存的 .sync_profile.json
  python3 scripts/sync_team_kb/sync_team_kb.py --check-only   # 只查版本对比，不拉取不上报
"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

TEAM_KB_ROOT = Path(__file__).resolve().parents[2]
PROFILE_FILE = TEAM_KB_ROOT / ".sync_profile.json"
LOG_DIR = TEAM_KB_ROOT / ".sync_logs"
LOG_FILE = LOG_DIR / "sync.log"
VERSION_FILE = TEAM_KB_ROOT / "VERSION.json"

# 飞书共享云盘与版本对齐台账标识（无密钥，严格依赖本机 lark-cli user 授权）
FEISHU_MIRROR_FOLDER = "H6r9fnWASlUgFXdju68csErLnXc"
ALIGN_BASE_TOKEN = "DZo3bm3zqakUBIsX7WiclGmVnSb"
STATUS_TABLE_ID = "tblpZEsZlQacYKFI"
LOG_TABLE_ID = "tblncYwreCEU39Ds"
COMMON_PROXIES = ["http://127.0.0.1:7890", "http://127.0.0.1:7897", "http://127.0.0.1:10809"]


def log(msg: str) -> None:
    line = f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def find_bin(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for cand in [
        f"/usr/local/bin/{name}",
        f"/opt/homebrew/bin/{name}",
        str(Path.home() / f".local/bin/{name}"),
    ]:
        if Path(cand).exists():
            return cand
    return None


def lark_env() -> dict[str, str]:
    env = os.environ.copy()
    env["LARK_CLI_NO_PROXY"] = "1"
    env["LARKSUITE_CLI_NO_UPDATE_NOTIFIER"] = "1"
    env["LARKSUITE_CLI_NO_SKILLS_NOTIFIER"] = "1"
    return env


def load_profile(cli_name: str | None = None, cli_mode: str | None = None) -> dict:
    prof: dict = {}
    if PROFILE_FILE.exists():
        try:
            prof = json.loads(PROFILE_FILE.read_text(encoding="utf-8"))
        except Exception:
            prof = {}
    changed = False
    if cli_name and cli_name.strip():
        if prof.get("name") != cli_name.strip():
            prof["name"] = cli_name.strip()
            changed = True
    if cli_mode and cli_mode in ("auto", "github", "feishu"):
        if prof.get("mode") != cli_mode:
            prof["mode"] = cli_mode
            changed = True
    if not prof.get("name"):
        prof["name"] = getpass.getuser()
    if not prof.get("mode"):
        prof["mode"] = "auto"
    if changed or not PROFILE_FILE.exists():
        try:
            PROFILE_FILE.write_text(json.dumps(prof, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
    return prof


def read_local_version() -> dict:
    if VERSION_FILE.exists():
        try:
            return json.loads(VERSION_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    # 兜底从 CHANGELOG.md 首行提取版本号
    cl = TEAM_KB_ROOT / "CHANGELOG.md"
    if cl.exists():
        import re
        for ln in cl.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*(v\d+\.\d+(?:\.\d+)?)\s*\|", ln.strip())
            if m:
                return {"version": m.group(2), "release_date": m.group(1), "content_fingerprint": "", "git_commit": ""}
    return {"version": "未知", "release_date": "", "content_fingerprint": "", "git_commit": ""}


def run_git_pull(git_bin: str) -> tuple[bool, str]:
    # 先检查工作区是否被误改（跳过未跟踪文件，不干扰 _我的笔记/ 与 .sync_profile.json）
    st = subprocess.run(
        [git_bin, "-C", str(TEAM_KB_ROOT), "status", "--porcelain", "-uno"],
        capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=30,
    )
    dirty = [ln.strip() for ln in (st.stdout or "").splitlines() if ln.strip()]
    if dirty:
        return False, f"本地有未提交的跟踪文件改动({len(dirty)}个，如 {dirty[0][:40]})，已中止防覆盖；个人笔记请放 _我的笔记/"

    direct_env = {k: v for k, v in os.environ.items() if k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
    attempts = [("直连", direct_env)] + [(f"代理 {p}", {**direct_env, "http_proxy": p, "https_proxy": p}) for p in COMMON_PROXIES]
    if os.environ.get("https_proxy") or os.environ.get("http_proxy"):
        attempts.insert(0, ("系统代理", os.environ.copy()))

    last_err = ""
    for label, env in attempts:
        try:
            r = subprocess.run(
                [git_bin, "-C", str(TEAM_KB_ROOT), "pull", "--ff-only", "origin", "main"],
                capture_output=True, text=True, encoding="utf-8", errors="ignore",
                env=env, timeout=45 if label == "直连" else 90,
            )
            out = (r.stdout + "\n" + r.stderr).strip()
            if r.returncode == 0:
                return True, f"{label}成功: {out.splitlines()[-1] if out else 'ok'}"
            last_err = f"{label}失败: {out[:160]}"
            # 若是非快进冲突，换代理也没用，直接返回
            if "Not possible to fast-forward" in out or "diverging branches" in out:
                return False, last_err
        except subprocess.TimeoutExpired:
            last_err = f"{label}超时"
        except Exception as e:
            last_err = f"{label}异常: {e}"
    return False, last_err


def run_feishu_pull(lark_bin: str) -> tuple[bool, str]:
    try:
        r = subprocess.run(
            [
                lark_bin, "drive", "+pull",
                "--folder-token", FEISHU_MIRROR_FOLDER,
                "--local-dir", ".",
                "--if-exists", "smart",
                "--as", "user",
                "--format", "json",
            ],
            cwd=str(TEAM_KB_ROOT),
            capture_output=True, text=True, encoding="utf-8", errors="ignore",
            env=lark_env(), timeout=240,
        )
        out = (r.stdout or r.stderr or "").strip()
        if r.returncode == 0:
            return True, f"飞书镜像拉取成功: {out[-140:]}"
        return False, f"飞书拉取失败(rc={r.returncode}): {out[-180:]}"
    except Exception as e:
        return False, f"飞书拉取异常: {e}"


def report_to_feishu_base(
    lark_bin: str | None,
    name: str,
    mode_label: str,
    ok: bool,
    before_ver: str,
    after_info: dict,
    elapsed_sec: float,
    detail: str,
) -> tuple[bool, str]:
    if not lark_bin:
        return False, "未找到 lark-cli，跳过飞书回执上报"

    after_ver = str(after_info.get("version") or "未知")
    fp = str(after_info.get("content_fingerprint") or "")
    commit = str(after_info.get("git_commit") or "")
    now_str = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    device = f"{platform.node()} ({platform.system()})"

    # 1) 查询当前状态表，拿到总库最新版基准和本人的 record_id
    r_list = subprocess.run(
        [
            lark_bin, "base", "+record-list",
            "--base-token", ALIGN_BASE_TOKEN,
            "--table-id", STATUS_TABLE_ID,
            "--limit", "200",
            "--as", "user",
            "--format", "json",
        ],
        capture_output=True, text=True, encoding="utf-8", errors="ignore",
        env=lark_env(), timeout=60,
    )
    if r_list.returncode != 0:
        return False, f"读取对齐台账失败: {(r_list.stderr or r_list.stdout)[:160]}"

    my_rid = None
    master_ver = after_ver
    try:
        data = json.loads(r_list.stdout).get("data") or {}
        fields = data.get("fields") or []
        rids = data.get("record_id_list") or []
        rows = data.get("data") or []
        for rid, vals in zip(rids, rows):
            rec = dict(zip(fields, vals))
            cname = str(rec.get("同事花名") or "").strip()
            if cname == name:
                my_rid = rid
            if cname == "阿祥(总库)" and rec.get("本地版本"):
                master_ver = str(rec.get("本地版本")).strip()
    except Exception as e:
        return False, f"解析台账失败: {e}"

    if not ok:
        status_val = "❌ 同步失败"
        action_val = "拉取失败"
    elif after_ver == master_ver or master_ver == "未知":
        status_val = "✅ 已对齐"
        action_val = "拉取更新" if before_ver != after_ver else "检查已是最新"
    else:
        status_val = "⚠️ 版本落后"
        action_val = "拉取更新" if before_ver != after_ver else "检查已是最新"

    status_payload = {
        "同事花名": name,
        "对齐状态": status_val,
        "本地版本": after_ver,
        "总库最新版": master_ver,
        "内容指纹": f"{fp} / {commit}".strip(" /") or "—",
        "同步方式": mode_label,
        "上次同步时间": now_str,
        "设备与系统": device,
        "备注与报错": detail[:220],
    }
    cmd_up = [
        lark_bin, "base", "+record-upsert",
        "--base-token", ALIGN_BASE_TOKEN,
        "--table-id", STATUS_TABLE_ID,
        "--json", json.dumps(status_payload, ensure_ascii=False),
        "--as", "user",
        "--format", "json",
    ]
    if my_rid:
        cmd_up += ["--record-id", my_rid]
    r_up = subprocess.run(cmd_up, capture_output=True, text=True, encoding="utf-8", errors="ignore", env=lark_env(), timeout=60)
    if r_up.returncode != 0:
        return False, f"更新状态行失败: {(r_up.stderr or r_up.stdout)[:160]}"

    # 2) 追加一条同步流水日志（方便老板查“谁在几点下载了什么版本”）
    log_payload = {
        "流水标题": f"{name} {action_val} {after_ver}",
        "同事花名": name,
        "动作": action_val,
        "同步前版本": before_ver,
        "同步后版本": after_ver,
        "同步方式": mode_label,
        "同步时间": now_str,
        "耗时秒": round(elapsed_sec, 1),
        "详情与报错": detail[:240],
    }
    r_lg = subprocess.run(
        [
            lark_bin, "base", "+record-upsert",
            "--base-token", ALIGN_BASE_TOKEN,
            "--table-id", LOG_TABLE_ID,
            "--json", json.dumps(log_payload, ensure_ascii=False),
            "--as", "user",
            "--format", "json",
        ],
        capture_output=True, text=True, encoding="utf-8", errors="ignore", env=lark_env(), timeout=60,
    )
    if r_lg.returncode != 0:
        return True, f"状态行已更新，但流水写入警告: {(r_lg.stderr or r_lg.stdout)[:120]}"
    return True, f"已上报飞书对齐台账（{status_val} · 本地 {after_ver} / 总库 {master_ver}）"


def main() -> int:
    parser = argparse.ArgumentParser(description="祥新团队知识库统一自动同步与版本对齐上报")
    parser.add_argument("--name", help="同事花名（如 珊珊 / 荔枝 / 娜娜），首次传入会自动记住")
    parser.add_argument("--mode", choices=["auto", "github", "feishu"], help="同步渠道，默认 auto")
    parser.add_argument("--check-only", action="store_true", help="仅查看当前版本，不拉取不上报")
    parser.add_argument("--no-report", action="store_true", help="只拉取不上报飞书台账")
    args = parser.parse_args()

    prof = load_profile(args.name, args.mode)
    name = prof["name"]
    before_info = read_local_version()
    before_ver = str(before_info.get("version") or "未知")

    if args.check_only:
        print(json.dumps({"name": name, "team_kb": str(TEAM_KB_ROOT), "local_version": before_info}, ensure_ascii=False, indent=2))
        return 0

    git_bin = find_bin("git")
    lark_bin = find_bin("lark-cli")
    mode = prof["mode"]
    if mode == "auto":
        mode = "github" if (TEAM_KB_ROOT / ".git").exists() and git_bin else "feishu"

    t0 = time.time()
    log(f"开始同步（同事={name}，方式={mode}，同步前={before_ver}）...")

    if mode == "github":
        mode_label = "GitHub"
        if not git_bin:
            ok, detail = False, "未找到 git 命令"
        else:
            ok, detail = run_git_pull(git_bin)
    else:
        mode_label = "飞书云盘"
        if not lark_bin:
            ok, detail = False, "未找到 lark-cli 命令"
        else:
            ok, detail = run_feishu_pull(lark_bin)

    elapsed = time.time() - t0
    after_info = read_local_version()
    after_ver = str(after_info.get("version") or "未知")
    log(f"拉取结果 ok={ok} ({elapsed:.1f}s) {before_ver} -> {after_ver} | {detail}")

    if not args.no_report:
        rep_ok, rep_msg = report_to_feishu_base(
            lark_bin=lark_bin,
            name=name,
            mode_label=mode_label,
            ok=ok,
            before_ver=before_ver,
            after_info=after_info,
            elapsed_sec=elapsed,
            detail=detail,
        )
        log(f"飞书回执: {rep_msg}")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
