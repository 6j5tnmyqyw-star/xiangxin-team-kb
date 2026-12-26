#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键为同事电脑安装「祥新团队知识库每日自动同步 + 飞书版本回执」定时任务（Windows / macOS 通用）.

用法（同事直接把下面命令交给自己电脑的 AI 或在终端执行一次即可）：
  python3 scripts/sync_team_kb/install_auto_sync.py --name 珊珊
  （Windows 下若无 python3 可用 python scripts/sync_team_kb/install_auto_sync.py --name 珊珊）

安装效果：
1. 保存花名到库根目录 `.sync_profile.json`（已进 .gitignore，不污染仓库）
2. 自动注册系统级定时任务：每天 09:05 和 14:05 自动后台拉取最新总库并上报版本号到飞书台账
   - Windows：使用系统 Task Scheduler (`schtasks`)
   - macOS：生成 `~/Library/LaunchAgents/com.xiangxin.team-kb-autosync.plist`
3. 立刻现场实跑一次 `sync_team_kb.py`，验证拉取与飞书版本对齐回执一次通过
"""
from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYNC_SCRIPT = HERE / "sync_team_kb.py"
TEAM_KB_ROOT = HERE.parents[1]


def install_windows(name: str) -> bool:
    py_exe = sys.executable
    # 优先使用 pythonw.exe 避免定时触发时弹出黑框
    pyw = Path(py_exe).with_name("pythonw.exe")
    runner = str(pyw) if pyw.exists() else py_exe
    tr = f'"{runner}" "{SYNC_SCRIPT}"'
    ok_all = True
    for suffix, hhmm in [("AM", "09:05"), ("PM", "14:05")]:
        tname = f"XiangxinTeamKBSync_{suffix}"
        cmd = [
            "schtasks", "/Create", "/F",
            "/SC", "DAILY",
            "/ST", hhmm,
            "/TN", tname,
            "/TR", tr,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            print(f"✅ 已注册 Windows 每日定时任务 {tname}（每天 {hhmm}）")
        else:
            ok_all = False
            print(f"❌ 注册 {tname} 失败: {(r.stderr or r.stdout).strip()}")
    return ok_all


def install_macos(name: str) -> bool:
    plist_dir = Path.home() / "Library/LaunchAgents"
    plist_dir.mkdir(parents=True, exist_ok=True)
    plist_path = plist_dir / "com.xiangxin.team-kb-autosync.plist"
    log_dir = TEAM_KB_ROOT / ".sync_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.xiangxin.team-kb-autosync</string>
  <key>ProgramArguments</key>
  <array>
    <string>{sys.executable}</string>
    <string>{SYNC_SCRIPT}</string>
  </array>
  <key>WorkingDirectory</key>
  <string>{TEAM_KB_ROOT}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>LANG</key>
    <string>zh_CN.UTF-8</string>
    <key>LARK_CLI_NO_PROXY</key>
    <string>1</string>
  </dict>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>5</integer></dict>
    <dict><key>Hour</key><integer>14</integer><key>Minute</key><integer>5</integer></dict>
  </array>
  <key>RunAtLoad</key>
  <false/>
  <key>StandardOutPath</key>
  <string>{log_dir / "launchd.stdout.log"}</string>
  <key>StandardErrorPath</key>
  <string>{log_dir / "launchd.stderr.log"}</string>
</dict>
</plist>
"""
    plist_path.write_text(plist, encoding="utf-8")
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}", str(plist_path)], capture_output=True)
    r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path)], capture_output=True, text=True)
    if r.returncode == 0:
        print(f"✅ 已安装并加载 macOS 定时任务：{plist_path}（每天 09:05 / 14:05）")
        return True
    print(f"⚠️ 已写入 {plist_path}，但 launchctl 加载返回提示：{(r.stderr or r.stdout).strip()}（重新登录后自动生效）")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="一键安装团队知识库每日自动同步与版本对齐回执")
    parser.add_argument("--name", required=True, help="你的花名（必须与花名册一致，如 珊珊 / 荔枝 / 娜娜 / 嘉欣）")
    parser.add_argument("--mode", choices=["auto", "github", "feishu"], default="auto", help="同步方式（默认自动识别）")
    parser.add_argument("--skip-schedule", action="store_true", help="只保存配置并跑一次同步，不写系统定时任务")
    args = parser.parse_args()

    print(f"=== 开始配置祥新团队知识库自动同步（同事：{args.name}，目录：{TEAM_KB_ROOT}） ===")
    # 1) 先跑一次同步并写入 .sync_profile.json
    r1 = subprocess.run([sys.executable, str(SYNC_SCRIPT), "--name", args.name, "--mode", args.mode])
    if r1.returncode != 0:
        print("⚠️ 首次同步遇到异常，请看上面日志排查后再重试（仍继续配置定时任务）")

    # 2) 注册系统级每日自动定时任务
    if not args.skip_schedule:
        sys_name = platform.system().lower()
        if "windows" in sys_name:
            install_windows(args.name)
        elif "darwin" in sys_name:
            install_macos(args.name)
        else:
            print(f"ℹ️ 当前系统 {sys_name} 请手动添加 crontab：5 9,14 * * * {sys.executable} {SYNC_SCRIPT}")

    print("=== 配置完成：以后每天 09:05 / 14:05 会自动同步总库并上报版本号到飞书台账 ===")
    return r1.returncode


if __name__ == "__main__":
    raise SystemExit(main())
