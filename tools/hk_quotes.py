#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
港股 / A股 / 美股 + 港元流动性 实时行情 CLI

数据源：新浪财经公开行情接口 (hq.sinajs.cn)，纯 stdlib，无第三方依赖。

延迟特性（重要）：
  - 港股个股  rt_hk00700  → 实时
  - 港股指数  hkHSI 等    → 约 15 分钟延迟
  - A股       sh/sz       → 实时
  - 美股      gb_XXX      → 盘中实时 / 非交易时段为最近收盘
  - 汇率      fx_XXX      → 实时
  每次输出都会带上数据源自报的交易所时间戳，便于判断新鲜度。

交易时段（所有时间戳均为交易所当地 UTC+8）：
  - 港股：09:30–12:00 / 13:00–16:00，16:00–16:10 收市竞价，收盘价约 16:10 定盘
  - A股：09:30–11:30 / 13:00–15:00
  - 美股：21:30–04:00（夏令时）
  盘中拉到的都是盘中价，不要当收盘价用。

用法：
  python3 hk_quotes.py                      # 默认面板（指数 + 港元流动性）
  python3 hk_quotes.py 00700 09988 HSI      # 指定标的
  python3 hk_quotes.py --json               # 结构化输出
  python3 hk_quotes.py --watchlist FILE     # 用自定义清单文件
  python3 hk_quotes.py --no-fx              # 不带港元流动性块
"""

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request

URL = "https://hq.sinajs.cn/list={}"
HEADERS = {
    "Referer": "https://finance.sina.com.cn",
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
}

# 默认面板：港股三大指数 + 港元流动性 + A股 + 美股
DEFAULT_SYMBOLS = [
    "hkHSI", "hkHSTECH", "hkHSCEI",
    "sh000001", "sz399001",
    "gb_$dji", "gb_$ixic",
]
DEFAULT_FX = ["fx_susdhkd", "fx_susdcnh"]

ALIASES = {
    "HSI": "hkHSI", "恒指": "hkHSI", "恒生指数": "hkHSI",
    "HSTECH": "hkHSTECH", "恒科": "hkHSTECH", "恒生科技": "hkHSTECH",
    "HSCEI": "hkHSCEI", "国企指数": "hkHSCEI", "恒生国企": "hkHSCEI",
    "上证": "sh000001", "上证指数": "sh000001",
    "深证": "sz399001", "深证成指": "sz399001",
    "创业板": "sz399006", "科创50": "sh000688", "沪深300": "sh000300",
    "道指": "gb_$dji", "纳指": "gb_$ixic", "标普": "gb_$inx",
    "USDHKD": "fx_susdhkd", "美元港元": "fx_susdhkd", "港元": "fx_susdhkd",
    "USDCNH": "fx_susdcnh", "美元人民币": "fx_susdcnh", "CNH": "fx_susdcnh",
}

# 常用中文名 → 代码（可自行增补）
NAME_MAP = {
    "腾讯": "rt_hk00700", "腾讯控股": "rt_hk00700",
    "阿里": "rt_hk09988", "阿里巴巴": "rt_hk09988",
    "美团": "rt_hk03690", "小米": "rt_hk01810", "小米集团": "rt_hk01810",
    "京东": "rt_hk09618", "网易": "rt_hk09999", "快手": "rt_hk01024",
    "百度": "rt_hk09888", "比亚迪": "rt_hk01211", "中芯国际": "rt_hk00981",
    "港交所": "rt_hk00388", "香港交易所": "rt_hk00388",
    "汇丰": "rt_hk00005", "汇丰控股": "rt_hk00005",
    "友邦": "rt_hk01299", "友邦保险": "rt_hk01299",
    "长和": "rt_hk00001", "中国移动": "rt_hk00941",
    "理想": "rt_hk02015", "理想汽车": "rt_hk02015",
    "小鹏": "rt_hk09868", "小鹏汽车": "rt_hk09868",
    "蔚来": "rt_hk09866", "药明生物": "rt_hk02269", "安踏": "rt_hk02020",
}


def normalize(sym):
    """把用户输入转成新浪代码。返回 None 表示无效。"""
    s = (sym or "").strip()
    if not s:
        return None
    if s in ALIASES:
        return ALIASES[s]
    if s in NAME_MAP:
        return NAME_MAP[s]
    up = s.upper()
    if up in ALIASES:
        return ALIASES[up]
    # 已经是新浪代码
    for p in ("rt_hk", "hk", "sh", "sz", "gb_", "fx_"):
        if s.lower().startswith(p):
            return s
    # 纯数字
    if s.isdigit():
        if len(s) == 5:
            return "rt_hk" + s
        if len(s) == 6:
            return ("sh" if s[0] in "569" else "sz") + s
        return None
    # 字母（美股）
    if s.replace(".", "").replace("-", "").isalpha():
        return "gb_" + s.lower()
    # 含非 ASCII 的中文名等，无法解析（无名称→代码表），明确拒绝而不是崩溃
    if not s.isascii():
        return None
    return None


def fetch(codes):
    """批量拉取原始文本，返回 {code: [字段...]}。"""
    if not codes:
        return {}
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
        body = tail.strip().rstrip(";").strip('"')
        out[code] = body.split(",") if body else []
    return out


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse(code, f):
    """按市场解析字段，返回统一 dict。"""
    d = {"code": code, "ok": True}
    try:
        if code.startswith("rt_hk"):          # 港股个股（实时）
            d.update(
                kind="hk_stock", name=f[1], last=_f(f[6]), prev_close=_f(f[3]),
                open=_f(f[2]), high=_f(f[4]), low=_f(f[5]),
                change=_f(f[7]), pct=_f(f[8]),
                pe=_f(f[13]), w52_high=_f(f[15]), w52_low=_f(f[16]),
                ts=f"{f[17]} {f[18]}",
            )
        elif code.startswith("hk"):           # 港股指数（约15分钟延迟）
            d.update(
                kind="hk_index", name=f[1], last=_f(f[6]), prev_close=_f(f[3]),
                open=_f(f[2]), high=_f(f[4]), low=_f(f[5]),
                change=_f(f[7]), pct=_f(f[8]),
                w52_high=_f(f[15]), w52_low=_f(f[16]),
                ts=f"{f[17]} {f[18]}",
            )
        elif code.startswith(("sh", "sz")):   # A股
            d.update(
                kind="a_share", name=f[0], open=_f(f[1]), prev_close=_f(f[2]),
                last=_f(f[3]), high=_f(f[4]), low=_f(f[5]),
                ts=f"{f[30]} {f[31]}" if len(f) > 31 else None,
            )
            if d["prev_close"] and d["last"] is not None:
                d["change"] = round(d["last"] - d["prev_close"], 4)
                d["pct"] = round(d["change"] / d["prev_close"] * 100, 3)
        elif code.startswith("gb_"):          # 美股
            d.update(
                kind="us_stock", name=f[0], last=_f(f[1]), pct=_f(f[2]),
                change=_f(f[4]), open=_f(f[5]), high=_f(f[6]), low=_f(f[7]),
                w52_high=_f(f[8]), w52_low=_f(f[9]), ts=f[3],
            )
            # 美股无昨收字段，用 现价-涨跌额 反推
            if d.get("last") is not None and d.get("change") is not None:
                d["prev_close"] = round(d["last"] - d["change"], 4)
            # 新浪对未知美股代码会把代码原样回填到名称位，借此判无效
            if d.get("name") and d["name"].strip().upper() == code[3:].upper():
                d.update(ok=False, invalid=True)
        elif code.startswith("fx_"):          # 汇率
            d.update(
                kind="fx", name=f[9] if len(f) > 9 else code,
                last=_f(f[8]), bid=_f(f[1]), ask=_f(f[2]),
                open=_f(f[5]), high=_f(f[6]), low=_f(f[7]),
                pct=_f(f[10]), change=_f(f[11]),
                w52_high=_f(f[14]), w52_low=_f(f[15]),
                ts=f[0],
            )
        else:
            d.update(kind="unknown", ok=False, raw=f)
    except (IndexError, TypeError):
        d.update(ok=False, name=None)
    return d


def fmt(v, nd=2, dash="—"):
    return dash if v is None else f"{v:,.{nd}f}"


def render(rows, fx_rows, show_fx=True):
    lines = []
    unparsed = [r["code"] for r in rows if r.get("invalid")]
    for r in rows:
        if not r.get("ok"):
            lines.append(f"  ! {r['code']}  —— 无数据/代码无效")
            continue
        pct = r.get("pct")
        arrow = "→" if pct is None else ("▲" if pct > 0 else ("▼" if pct < 0 else "→"))
        sign = "" if pct is None else ("+" if pct > 0 else "")
        nd = 2
        lines.append(
            f"  {r['name']:<12} {fmt(r.get('last'), nd):>13}  "
            f"{arrow} {sign}{fmt(pct, 2)}%   "
            f"昨收 {fmt(r.get('prev_close'), nd)}  "
            f"高 {fmt(r.get('high'), nd)} 低 {fmt(r.get('low'), nd)}   [{r.get('ts') or '-'}]"
        )

    if show_fx and fx_rows:
        lines.append("")
        lines.append("  ── 港元流动性 ──")
        for r in fx_rows:
            if not r.get("ok"):
                lines.append(f"  ! {r['code']} —— 无数据")
                continue
            note = ""
            if r["code"] == "fx_susdhkd" and r.get("last") is not None:
                lv = r["last"]
                if lv >= 7.84:
                    note = "  ⚠ 逼近弱方兑换保证 7.85，金管局或需出手"
                elif lv <= 7.77:
                    note = "  ⚠ 逼近强方兑换保证 7.75，资金流入"
                else:
                    note = f"  区间 7.75–7.85 内（距弱方 {7.85 - lv:+.3f}）"
            lines.append(
                f"  {r['name']:<14} {fmt(r.get('last'), 4):>10}"
                f"  {fmt(r.get('pct'), 2)}%   [{r.get('ts')}]{note}"
            )
    return "\n".join(lines), unparsed


def main():
    ap = argparse.ArgumentParser(description="港股/A股/美股 + 港元流动性 行情")
    ap.add_argument("symbols", nargs="*", help="代码，如 00700 HSI 600519 AAPL")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    ap.add_argument("--watchlist", help="自定义清单文件（每行一个代码，# 开头为注释）")
    ap.add_argument("--no-fx", action="store_true", help="不显示港元流动性块")
    args = ap.parse_args()

    symbols = list(args.symbols)
    if args.watchlist and os.path.exists(args.watchlist):
        with open(args.watchlist, encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.split("#", 1)[0].strip()
                if ln:
                    symbols.append(ln)
    if not symbols:
        symbols = list(DEFAULT_SYMBOLS)

    codes, bad = [], []
    for s in symbols:
        c = normalize(s)
        if c:
            codes.append(c)
        else:
            bad.append(s)

    fx_codes = [] if args.no_fx else [c for c in DEFAULT_FX if c not in codes]
    all_codes = list(dict.fromkeys(codes + fx_codes))

    try:
        raw = fetch(all_codes)
    except Exception as e:  # noqa: BLE001
        print(f"拉取失败：{e}", file=sys.stderr)
        return 2

    rows, fx_rows = [], []
    for c in codes:
        rows.append(parse(c, raw.get(c, [])) if raw.get(c) else {"code": c, "ok": False})
    for c in fx_codes:
        fx_rows.append(parse(c, raw.get(c, [])) if raw.get(c) else {"code": c, "ok": False})

    if args.json:
        print(json.dumps(
            {"quotes": rows, "fx": fx_rows, "invalid": bad + [r["code"] for r in rows if r.get("invalid")]},
            ensure_ascii=False, indent=2,
        ))
    else:
        body, unparsed = render(rows, fx_rows, show_fx=not args.no_fx)
        print(body)
        unknown = bad + unparsed
        if unknown:
            print(f"\n  （无法识别：{', '.join(unknown)}）")
        print("\n  数据源：新浪财经公开接口｜港股指数约15分钟延迟，港股个股/A股/汇率实时")
        print("  仅供研究参考，非交易依据。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
