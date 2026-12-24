#!/usr/bin/env python3
"""销冠话术 · 红线 + 去 AI 味 + 隐私自动质检脚本（零依赖，Win/Mac 通用）

用法：
  # 1. 质检单条准备发给客户的草稿
  python3 lint_reply.py --platform 微信 --text "大哥 S72你要定的话 我给你算6280"
  echo "客户回复草稿" | python3 lint_reply.py --platform 抖音

  # 2. 全面体检整个技能目录（扫描客户隐私泄露、离职人误用、正向示例里的禁用词与 AI 腔）
  python3 lint_reply.py --audit-skill "/path/to/lingchen-sales-coach"
"""
from __future__ import annotations

import argparse
import os
import pathlib
import re
import sys
from typing import List, Tuple

# ===================== 规则表 =====================
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
LONG_ORDER_RE = re.compile(r"(?<!\d)\d{12,}(?!\d)")
WECHAT_ID_RE = re.compile(r"(?:微信号|vx|wxid)\s*[:：]?\s*[A-Za-z][A-Za-z0-9_-]{4,}", re.I)

# 红线禁用称呼（客服-004）
BANNED_SALUTATIONS = ("亲亲", "亲爱的", "美女")
BANNED_QIN_RE = re.compile(r"(?:^|[\s，,。！!？?「“\"])亲(?:[\s，,。！!？?」”\"]|$)")

# 高压当天逼单（客服-007）
BANNED_PRESSURE = (
    "今天下单才有", "今天下单今天享", "今天不下单就没", "今天不买就没",
    "限时最后一天", "错过今天就没", "最后一天错过", "限量抢完就没",
)

# 违禁极限词（规则 03 · 内容创作规范）
BANNED_EXTREME_WORDS = (
    "极致", "史上最低", "全网最低", "国家级", "唯一", "顶级", "独家",
    "军用级", "百分百精准", "激光武器级", "超越同行",
    "最划算", "最低价", "最好用", "第一名", "绝对正品", "绝对不会", "绝对不做",
    "第一时间", "第一眼",
)

# 抖音禁加微（客服-008）
DOUYIN_WECHAT_RE = re.compile(r"(加微信|加个微信|加我微|加微|微信号|二维码|加\s*v\b|加\s*vx\b)", re.I)

# 平台单私退（客服-006）
PRIVATE_REFUND_RE = re.compile(r"(微信退|私下退|支付宝退|转您微信|微信补差价)")

# 改发票品名违规承诺（规则 26）
INVOICE_RENAME_PROMISE_RE = re.compile(r"(帮您改品名|可以改品名|开成办公用品|帮您拆票|可以拆票)")

# AI 客服腔黑名单（tone-and-humanizer.md）
AI_CLICHES = (
    "好久没见您下单",
    "考虑得怎么样了",
    "决定好了吗",
    "感谢您的理解与支持",
    "随时为您服务",
    "希望能帮到您",
    "期待您的回复",
    "方便的时候回我一句",
    "把配置对准",
    "把这份心意补上",
    "为您单独配装",
    "保障落地效果",
    "规避潜在风险",
    "进一步满足您的需求",
    "请问您还有其他",
    "不好意思打扰您了",
    "冒昧打扰",
    "尊敬的",
    "很高兴为您解答",
    "祝您生活愉快",
    "祝您挥杆愉快",
    "最近是不是太忙啦",
    "不合适我再换",
)

# 全名+您好 群发味开场（如：周健您好 / 刘耀龙您好）
FULLNAME_GREETING_RE = re.compile(r"^[\u4e00-\u9fff]{2,4}您好")

# 机械编号或书面过渡词
LIST_PREFIX_RE = re.compile(r"(?:^|\n)\s*(?:[1-9]\)|[①②③④⑤]|首先[，,]|其次[，,]|此外[，,]|综上所述)")

# 已离职人员（仅允许出现在明确标明「离职/绝不」的提醒行）
RESIGNED_STAFF = ("洪丽华", "洪洪", "邹国瑜", "李秀娟", "阿娟")


def lint_draft(text: str, platform: str = "微信") -> Tuple[List[str], List[str]]:
    """检查单条待发客户话术，返回 (errors, warnings)。"""
    errors: List[str] = []
    warnings: List[str] = []
    s = text.strip()
    if not s:
        return ["草稿内容为空"], []

    # 1. 隐私红线
    if PHONE_RE.search(s):
        errors.append("🔴 隐私红线：正文包含 11 位手机号，必须立刻抹除")
    if LONG_ORDER_RE.search(s):
        errors.append("🔴 隐私红线：正文包含 12 位以上长数字（疑似订单号），必须抹除")
    if WECHAT_ID_RE.search(s):
        errors.append("🔴 隐私红线：正文包含微信号字段")

    # 2. 称呼红线（客服-004）
    for w in BANNED_SALUTATIONS:
        if w in s:
            errors.append(f"🔴 称呼红线（客服-004）：含禁用词「{w}」")
    if BANNED_QIN_RE.search(s):
        errors.append("🔴 称呼红线（客服-004）：含禁用词「亲」")

    # 3. 高压逼单（客服-007）
    for w in BANNED_PRESSURE:
        if w in s:
            errors.append(f"🔴 逼单红线（客服-007）：含高压/虚假紧迫词「{w}」")

    # 4. 违禁极限词（规则 03）
    for w in BANNED_EXTREME_WORDS:
        if w in s:
            errors.append(f"🔴 违禁词（规则 03）：含极限/绝对化词「{w}」")

    # 5. 平台专属红线
    if platform == "抖音" and DOUYIN_WECHAT_RE.search(s):
        errors.append("🔴 抖音红线（客服-008）：抖音平台严禁主动/引导加微信或发二维码")
    if platform in ("天猫", "淘宝", "京东", "抖音") and PRIVATE_REFUND_RE.search(s):
        errors.append("🔴 退款红线（客服-006）：平台订单严禁私下微信/支付宝退款或退差价")
    if INVOICE_RENAME_PROMISE_RE.search(s):
        errors.append("🔴 开票红线（规则 26）：改品名/拆票只允许回复「此项需与财务确认后答复」")

    # 6. 去 AI 味检查
    for c in AI_CLICHES:
        if c in s:
            warnings.append(f"⚠️ AI 客服腔：命中黑名单「{c}」，建议按 tone-and-humanizer.md 改写为真人短句")
    if FULLNAME_GREETING_RE.search(s):
        warnings.append("⚠️ 群发模板味：开头直呼全名+您好，私域回访建议直接说事或用平时称呼（哥/大哥/姐/X总）")
    if LIST_PREFIX_RE.search(s):
        warnings.append("⚠️ 书面腔：出现机械序号或「首先/其次/此外」，请拆成自然短句")
    if "——" in s or "；" in s:
        warnings.append("⚠️ 书面标点：微信/聊天回复尽量不用破折号「——」或分号「；」")
    if re.search(r"^\s*在吗[？?\s]*$", s):
        warnings.append("⚠️ 无效跟进：禁止单发「在吗」，请换具体新由头")

    # 7. 长度与占位符提醒
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    long_lines = [ln for ln in lines if len(ln) > 75]
    if long_lines:
        warnings.append(f"⚠️ 单条偏长（最长 {max(len(x) for x in long_lines)} 字）：建议拆成 2–3 条短句连发")
    placeholders = re.findall(r"【[^】]{1,30}】", s)
    if placeholders:
        warnings.append(f"ℹ️ 发前必填：请核实后替换占位符 {' / '.join(dict.fromkeys(placeholders))}")

    return errors, warnings


def extract_positive_quotes(md_text: str) -> List[Tuple[int, str]]:
    """从技能 Markdown 中提取「正向可发客户示例句」，跳过 ❌ 反面示例、规则禁令行与模板说明块。"""
    quotes: List[Tuple[int, str]] = []
    in_code = False
    code_lang = ""
    skip_section = False
    code_buf: List[Tuple[int, str]] = []

    for lineno, raw in enumerate(md_text.splitlines(), 1):
        line = raw.strip()
        if line.startswith("```"):
            if not in_code:
                in_code = True
                code_lang = line[3:].strip().lower()
                code_buf = []
            else:
                in_code = False
                # 只把 text/纯文本代码块视为对客话术样例，跳过 markdown 输出模板与 bash 命令块
                if not skip_section and code_lang in ("", "text", "txt"):
                    for cl, ct in code_buf:
                        if ct and not ct.startswith(("#", "python3", "用销冠话术", "这个客户", "帮我写", "【把", "【粘", "【客户")):
                            quotes.append((cl, ct))
            continue

        if in_code:
            code_buf.append((lineno, line))
            continue

        # 判断反面示例段（改前 ❌ 或 禁止出现表）
        if any(k in line for k in ("❌", "改前", "拉黑黑名单", "禁用", "严禁", "不许", "永不空问", "不喊", "不说「", "不写「", "不问「")):
            if line.startswith("#") or "❌" in line or "改前" in line or "拉黑黑名单" in line:
                skip_section = True
            continue
        if line.startswith("#") or line.startswith("- **✅") or "改后" in line or "可改发" in line or "直接可发" in line:
            skip_section = False

        if skip_section:
            continue

        # 提取「…」或 `…` 中的对客示例（过滤规则说明行）
        if any(k in line for k in ("红线", "禁", "原话", "规则", "黑名单", "示例", "触发", "脚本", "目录", "路径", "模式", "不要", "不写", "不说", "不问", "而不是", "绝不")):
            continue
        for m in re.finditer(r"「([^」]{6,120})」", line):
            quotes.append((lineno, m.group(1)))
        for m in re.finditer(r"(?<![`])`([^`]{8,120})`(?![`])", line):
            cand = m.group(1)
            if any(tok in cand for tok in (".md", ".py", "/", "--", "SKILL", "F1", "R1", "【】")):
                continue
            quotes.append((lineno, cand))

    return quotes


def audit_skill_dir(skill_dir: str) -> int:
    root = pathlib.Path(skill_dir)
    if not root.is_dir():
        print(f"✗ 目录不存在：{skill_dir}", file=sys.stderr)
        return 2

    total_errors = 0
    total_warnings = 0
    files = sorted(root.rglob("*.md"))
    print(f"🔍 审计技能目录：{root}（共 {len(files)} 个 Markdown 文件）")

    for f in files:
        if "_旧版" in str(f):
            continue
        rel = f.relative_to(root)
        text = f.read_text(encoding="utf-8")

        # 全文检查 1：真实 PII
        for lineno, line in enumerate(text.splitlines(), 1):
            if PHONE_RE.search(line):
                print(f"  ✗ [PII] {rel}:{lineno} 发现疑似手机号")
                total_errors += 1
            if LONG_ORDER_RE.search(line):
                print(f"  ✗ [PII] {rel}:{lineno} 发现 12 位以上长数字")
                total_errors += 1
            # 全文检查 2：已离职人员只能出现在明确标明「离职/绝不」的行里
            for name in RESIGNED_STAFF:
                if name in line and not any(k in line for k in ("离职", "绝不", "已排除")):
                    print(f"  ✗ [离职残留] {rel}:{lineno} 提及已离职人员「{name}」：{line.strip()[:60]}")
                    total_errors += 1

        # 正向示例检查：禁用词 & AI 腔
        quotes = extract_positive_quotes(text)
        for lineno, q in quotes:
            errs, warns = lint_draft(q, platform="微信")
            for e in errs:
                print(f"  ✗ [正向示例违规] {rel}:{lineno} {e} -> {q[:50]}")
                total_errors += 1
            for w in warns:
                if w.startswith("ℹ️") or "单条偏长" in w:
                    continue
                print(f"  ⚠ [正向示例AI味] {rel}:{lineno} {w} -> {q[:50]}")
                total_warnings += 1

    print("─" * 50)
    if total_errors == 0 and total_warnings == 0:
        print("✅ 技能体检通过：0 违规、0 AI腔残留、0 隐私泄露、0 离职人员残留")
        return 0
    print(f"结果：错误 {total_errors} 项，提示 {total_warnings} 项")
    return 1 if total_errors > 0 else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="销冠话术红线与去 AI 味质检工具")
    ap.add_argument("--platform", default="微信", choices=["微信", "天猫", "淘宝", "京东", "抖音"])
    ap.add_argument("--text", help="待检回复草稿")
    ap.add_argument("--audit-skill", help="审计整个技能目录")
    args = ap.parse_args()

    if args.audit_skill:
        return audit_skill_dir(args.audit_skill)

    text = args.text
    if text is None and not sys.stdin.isatty():
        text = sys.stdin.read()
    if not text:
        ap.print_help()
        return 2

    errs, warns = lint_draft(text, platform=args.platform)
    if not errs and not warns:
        print(f"✅ [{args.platform}] 质检通过：无红线违规、无 AI 味、无隐私泄露")
        return 0
    for e in errs:
        print(e)
    for w in warns:
        print(w)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
