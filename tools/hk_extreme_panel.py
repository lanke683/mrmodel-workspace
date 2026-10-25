#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
港股「极端位置」跟踪面板

回答一个具体问题：现在的"极端"，是价格极端、估值极端、情绪极端，还是结构极端？
—— 因为读法不同，操作完全相反。

自动计算（纯新浪接口，零依赖）：
  1. 价格位置：三大指数在 52 周区间中的分位
  2. 结构分化：恒指分位 − 恒科分位（衡量"价值 vs 成长"的撕裂程度）
  3. 单日异动：涨跌幅是否超过 ±3%

可选（调用 mx-data，需 MX_APIKEY）：
  4. 估值：恒生科技 PE(TTM)

需要人工补（用 eastmoney-fin-search 查当日）：
  5. 南向净买入
  6. 卖空成交占比

用法：
  python3 tools/hk_extreme_panel.py
  python3 tools/hk_extreme_panel.py --with-pe
"""

import argparse
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request

URL = "https://hq.sinajs.cn/list={}"
HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
}

INDICES = [
    ("hkHSI", "恒生指数", "价值 / 权重"),
    ("hkHSTECH", "恒生科技", "成长 / 应用层"),
    ("hkHSCEI", "恒生国企", "价值 / 中资"),
]

MXDATA_DIR = os.path.expanduser(
    "~/.openclaw/workspace/skills/mx-data"
)


def fetch(codes):
    req = urllib.request.Request(
        URL.format(",".join(urllib.parse.quote(c, safe="_$") for c in codes)),
        headers=HEADERS,
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        raw = r.read().decode("gb18030", errors="replace")
    out = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("var hq_str_") or "=" not in line:
            continue
        head, _, tail = line.partition("=")
        code = head[len("var hq_str_"):].strip()
        out[code] = tail.strip().rstrip(";").strip('"').split(",")
    return out


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def position_label(pct):
    if pct is None:
        return "—"
    if pct <= 10:
        return "★ 极端低位"
    if pct <= 25:
        return "低位"
    if pct >= 90:
        return "★ 极端高位"
    if pct >= 75:
        return "高位"
    return "中性"


def fetch_pe():
    """调用 mx-data 取恒科 PE(TTM)，解析 markdown 表格首行。"""
    script = os.path.join(MXDATA_DIR, "mx_data.py")
    if not os.path.exists(script):
        return None
    try:
        p = subprocess.run(
            [sys.executable, script, "恒生科技指数市盈率PE"],
            capture_output=True, text=True, timeout=90, cwd=MXDATA_DIR,
        )
    except Exception:
        return None
    for line in p.stdout.splitlines():
        line = line.strip()
        # 形如: | 2026-10-23(日) | 20.35倍 |
        if line.startswith("|") and "倍" in line:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if len(cells) >= 2 and "倍" in cells[-1]:
                try:
                    return float(cells[-1].replace("倍", ""))
                except ValueError:
                    continue
    return None


def main():
    ap = argparse.ArgumentParser(description="港股极端位置面板")
    ap.add_argument("--with-pe", action="store_true", help="额外查询恒生科技 PE(TTM)")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args()

    try:
        raw = fetch([c for c, _, _ in INDICES])
    except Exception as e:  # noqa: BLE001
        print(f"拉取失败：{e}", file=sys.stderr)
        return 2

    rows = []
    for code, name, role in INDICES:
        f = raw.get(code) or []
        try:
            last = _f(f[6])
            prev = _f(f[3])
            hi = _f(f[15])
            lo = _f(f[16])
            ts = f"{f[17]} {f[18]}"
        except (IndexError, TypeError):
            continue
        if last is None or hi is None or lo is None or hi == lo:
            continue
        pct = round((last - prev) / prev * 100, 2) if prev else None
        pos = round((last - lo) / (hi - lo) * 100, 1)
        dist_hi = round((last / hi - 1) * 100, 1)
        rows.append({
            "code": code, "name": name, "role": role, "last": last,
            "pct": pct, "high52": hi, "low52": lo,
            "pos": pos, "dist_hi": dist_hi, "ts": ts,
        })

    pe = fetch_pe() if args.with_pe else None

    if args.json:
        print(json.dumps({"indices": rows, "pe_ttm": pe}, ensure_ascii=False, indent=2))
        return 0

    print("港股「极端位置」面板")
    print("=" * 68)
    for r in rows:
        print(
            f"\n{r['name']}（{r['role']}）\n"
            f"  最新 {r['last']:,.2f}   {r['pct']:+.2f}%   [{r['ts']}]\n"
            f"  52周区间 {r['low52']:,.2f} – {r['high52']:,.2f}\n"
            f"  区间分位 {r['pos']:.1f}%   →  {position_label(r['pos'])}\n"
            f"  距52周高点 {r['dist_hi']:+.1f}%"
        )

    # 结构分化
    by = {r["code"]: r for r in rows}
    hsi, hstech = by.get("hkHSI"), by.get("hkHSTECH")
    print("\n" + "-" * 68)
    if hsi and hstech:
        div = round(hsi["pos"] - hstech["pos"], 1)
        if abs(div) >= 40:
            dlab = "★ 极端分化"
        elif abs(div) >= 20:
            dlab = "显著分化"
        else:
            dlab = "分化有限"
        who = "价值强于成长" if div > 0 else "成长强于价值"
        print(f"位置分化度（恒指分位 − 恒科分位）：{div:+.1f}pp  →  {dlab}（{who}）")
        print("  注：位置分化只在「一高一低」时敏感；两者同在低位时会低估撕裂程度，")
        print("      因此需配合下一条「回撤差异」一起看。")

        # 回撤差异：衡量「跌幅」层面的分化，与位置无关
        ddiff = round(hstech["dist_hi"] - hsi["dist_hi"], 1)
        if ddiff <= -15:
            dlab2 = "★ 成长跌幅显著更深"
        elif ddiff >= 15:
            dlab2 = "★ 价值跌幅显著更深"
        else:
            dlab2 = "回撤差异有限"
        print(f"回撤差异（恒科距高点 − 恒指距高点）：{ddiff:+.1f}pp  →  {dlab2}")

    # 单日异动
    print("\n单日异动：")
    any_move = False
    for r in rows:
        if r["pct"] is not None and abs(r["pct"]) >= 3:
            print(f"  ⚠ {r['name']} {r['pct']:+.2f}% —— 超过 ±3%，属极端单日波动")
            any_move = True
    if not any_move:
        print("  无（三大指数单日均在 ±3% 内）")

    if pe is not None:
        print(f"\n恒生科技 PE(TTM)：{pe:.2f} 倍")

    print("\n" + "-" * 68)
    print("仍需人工补充（mx-data 取不稳，需用 eastmoney-fin-search 查当日）：")
    print("  · 南向净买入：python3 mx_search.py \"南向资金今日净买入金额\"")
    print("  · 卖空占比：  python3 mx_search.py \"港股 卖空成交占比\"")
    print("\n判定口径：")
    print("  价格分位 ≤10% = 价格极端低位；≥90% = 极端高位")
    print("  结构分化 ≥40pp = 极端分化（价值与成长撕裂）")
    print("  ⚠ 极端 ≠ 反转。极端只说明「赔率」，不说明「催化剂」。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
