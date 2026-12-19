#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
恒指期貨每日報告 — 第 1、2、3 部分（獨立版）

只用 Python 標準函式庫，毋須 pip install。

資料來源
--------
1. etnet 恒指期貨分時頁（即日 15 分鐘 bars、前一日摘要、夜期 AT 報價區塊）
   https://www.etnet.com.hk/www/eng/futures/index.php?subtype=HSI&tab=interval
2. HKEX 恒指期貨每日市場報告（日市 + 夜期高低位，逐日核對周／月高低）
   https://www.hkex.com.hk/eng/stat/dmstat/dayrpt/hsifYYMMDD.htm
3. （可選 --tencent）Tencent hf_HSI 只作交叉核對，經常 timeout，預設關閉。

原則：取不到的數據一律寫「沒有」，不估數、不用恒指現貨代替期貨。

用法見 README.md。
"""

import argparse
import json
import re
import sys
import time as _time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HKT = ZoneInfo("Asia/Hong_Kong")
ETNET_URL = "https://www.etnet.com.hk/www/eng/futures/index.php?subtype=HSI&tab=interval"
HKEX_URL = "https://www.hkex.com.hk/eng/stat/dmstat/dayrpt/hsif{yymmdd}.htm"
TENCENT_URL = "https://qt.gtimg.cn/q=hf_HSI"
BIN_SIZE = 10          # Market Profile 每格 10 點
VALUE_AREA_PCT = 0.70  # 價值區約 70% TPO
MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}

# 本次執行 HKEX 擷取失敗（網絡錯誤，非 404 假期）的日期 -> 警告訊息。
# 只存記憶體、不入快取檔案，避免一次失敗永久標記。每次主執行開始時清空。
_HKEX_FAILURES = {}


def reset_hkex_failures():
    _HKEX_FAILURES.clear()


def hkex_warnings():
    return [f"⚠️ HKEX 報告擷取失敗（{d}），數據可能不齊，周／月幅度可能偏細。"
            for d in sorted(_HKEX_FAILURES)]


# ---------------------------------------------------------------- utilities
def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return raw.decode("utf-8", "ignore")


def strip_html(html):
    html = re.sub(r"<script.*?</script>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<style.*?</style>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", html)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&")
    return re.sub(r"\s+", " ", text)


def num(s):
    return int(s.replace(",", ""))


def fmt(v):
    return "沒有" if v is None else f"{v:,}"


# ------------------------------------------------------------------- cache
def load_cache(path):
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("days", {})
                data.setdefault("nights", {})
                data.setdefault("hkex_reports", {})
                return data
        except (ValueError, OSError):
            pass
    return {"days": {}, "nights": {}, "hkex_reports": {}}


def save_cache(path, cache):
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=1),
                    encoding="utf-8")


# ------------------------------------------------------------------- etnet
def parse_etnet(html):
    """回傳 dict: front_month, prv_day, today, bars, regular, at（夜期）。"""
    text = strip_html(html)
    out = {"front_month": None, "prv_day": None, "today": None,
           "bars": [], "regular": None, "at": None, "last_updated": None}

    # etnet 頁尾「Last updated: dd/mm/yyyy hh:mm」— 用來分辨假期舊數據：
    # 平日假期分時表仍是上一個交易日，但 last updated 日期不會是今日。
    m = re.search(r"Last updated:\s*(\d{2})/(\d{2})/(\d{4})\s+(\d{2}):(\d{2})",
                  text)
    if m:
        dd, mm, yyyy, hh, mi = (int(x) for x in m.groups())
        try:
            out["last_updated"] = datetime(yyyy, mm, dd, hh, mi, tzinfo=HKT)
        except ValueError:
            pass

    m = re.search(r"Futures\((\d{2}/\d{4})\)", text)
    if m:
        out["front_month"] = m.group(1)

    for key, label in (("prv_day", "Prv Day"), ("today", "Today")):
        m = re.search(label + r"\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)",
                      text)
        if m:
            o, h, l, last = (num(x) for x in m.groups())
            out[key] = {"open": o, "high": h, "low": l, "last": last}

    # 15 分鐘 bars：HH:MM O H L Last ...
    idx = text.find("15 minutes record")
    segment = text[idx:] if idx >= 0 else text
    for m in re.finditer(
            r"\b(\d{2}:\d{2})\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)",
            segment):
        t, o, h, l, last = m.groups()
        bar = {"time": t, "open": num(o), "high": num(h),
               "low": num(l), "last": num(last)}
        if bar["high"] >= bar["low"] > 10000:
            out["bars"].append(bar)

    # 報價區塊：第一個 = 日市，第二個 = AT 夜期
    blocks = html.split('FuturesQuoteNominal">')[1:]
    parsed = []
    for block in blocks[:2]:
        btext = strip_html(block[:4000])
        hl = re.search(r"H\s*/\s*L[：:︰]\s*([\d,]+)\s*/\s*([\d,]+)", btext)
        op = re.search(r"\bO[：:︰]\s*([\d,]+)", btext)
        first = re.search(r"([\d,]{5,})", btext)
        if hl and first:
            parsed.append({
                "last": num(first.group(1)),
                "open": num(op.group(1)) if op else None,
                "high": num(hl.group(1)),
                "low": num(hl.group(2)),
            })
    if parsed:
        out["regular"] = parsed[0]
    if len(parsed) > 1:
        out["at"] = parsed[1]
    return out


# -------------------------------------------------------------------- HKEX
def parse_hkex(html):
    """解析 HKEX 每日報告，回傳主力合約（合併成交量最高）的日市／夜期高低。"""
    text = strip_html(html)
    dates = re.findall(r"(\d{1,2}) ([A-Z]{3}) (\d{4})", text)
    if len(dates) < 2:
        return None

    def to_date(d):
        return date(int(d[2]), MONTHS[d[1]], int(d[0]))

    prev_day, trading_day = to_date(dates[0]), to_date(dates[1])

    rows = []
    # 合約列：MON-YY 後接 16 個數字
    # 夜期 O H L C Vol | 日市 O H L Vol 結算 變動 | 合併 高 低 Vol OI OI變動
    text = text.replace("|", " ")
    pattern = re.compile(
        r"\b(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)-(\d{2})\s+"
        r"((?:[+-]?[\d,]+\s+){15}[+-]?[\d,]+)")
    for m in pattern.finditer(text):
        vals = [num(x) for x in m.group(3).split()]
        if len(vals) != 16:
            continue
        rows.append({
            "contract": f"{m.group(1)}-{m.group(2)}",
            "night_open": vals[0], "night_high": vals[1],
            "night_low": vals[2], "night_close": vals[3],
            "night_volume": vals[4],
            "day_open": vals[5], "day_high": vals[6], "day_low": vals[7],
            "day_volume": vals[8], "settle": vals[9],
            "combined_volume": vals[13],
        })
    rows = [r for r in rows if r["combined_volume"] > 0]
    if not rows:
        return None
    front = max(rows, key=lambda r: r["combined_volume"])
    front["prev_trading_day"] = prev_day.isoformat()
    front["trading_day"] = trading_day.isoformat()
    return front


def _fetch_hkex_once(d):
    """擷取一日 HKEX 報告，回傳 (report, status)。

    status: "ok" 有報告；"no_report" 404（過去平日 = 假期；今日／未來 = 未出版）；
    "failed" 網絡錯誤／5xx／解析失敗（已重試，唔可以當假期靜靜跳過）。
    """
    key = d.isoformat()
    url = HKEX_URL.format(yymmdd=d.strftime("%y%m%d"))
    last_exc = None
    for attempt in range(3):  # 首次 + 重試 2 次，短暫退避
        if attempt:
            _time.sleep(attempt)  # 1 秒、2 秒
        try:
            report = parse_hkex(fetch(url, timeout=15))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None, "no_report"
            last_exc = exc  # 5xx 等：重試
            continue
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last_exc = exc
            continue
        if report is None or report["trading_day"] != key:
            # 頁面存在但日期不符／解析不到：當擷取失敗處理，不當假期
            last_exc = ValueError("HKEX 報告內容不符")
            continue
        return report, "ok"
    _HKEX_FAILURES[key] = str(last_exc)
    return None, "failed"


def hkex_report(cache, d, allow_fetch=True):
    """取得日期 d 的 HKEX 報告（先查快取）；非交易日／未出版回傳 None。

    網絡擷取失敗亦回傳 None，但會記入 _HKEX_FAILURES 並在報告出警告，
    不會靜靜當假期跳過。
    """
    key = d.isoformat()
    if key in cache["hkex_reports"]:
        return cache["hkex_reports"][key]
    if not allow_fetch or key in _HKEX_FAILURES:
        return None
    report, _status = _fetch_hkex_once(d)
    if report:
        cache["hkex_reports"][key] = report
    return report


def prefetch_hkex(cache, start, end):
    """平行預取一段日期的 HKEX 報告入快取（之後每日只補新一日）。"""
    dates = []
    d = start
    while d <= end:
        if d.weekday() < 5 and d.isoformat() not in cache["hkex_reports"]:
            dates.append(d)
        d += timedelta(days=1)
    if not dates:
        return

    def one(d):
        report, _status = _fetch_hkex_once(d)
        return d, report

    with ThreadPoolExecutor(max_workers=6) as pool:
        for d, report in pool.map(one, dates):
            if report:
                cache["hkex_reports"][d.isoformat()] = report


def previous_trading_days(cache, before, count, allow_fetch=True):
    """由 before 的前一日往回找 count 個交易日（以 HKEX 報告存在為準）。"""
    days, d, guard = [], before - timedelta(days=1), 0
    while len(days) < count and guard < 40:
        if d.weekday() < 5 and hkex_report(cache, d, allow_fetch):
            days.append(d)
        d -= timedelta(days=1)
        guard += 1
    return days  # 由近至遠


# ----------------------------------------------------------- Market Profile
def merge_30min_bars(bars):
    """兩支 15 分鐘 bars 合一支 30 分鐘；上下午分開，唔跨午市。
    上午最後一支（11:45-12:00）單獨計一個 TPO。"""
    out = []
    sessions = [[b for b in bars if b.get("time", "") <= "12:00"],
                [b for b in bars if b.get("time", "") > "12:00"]]
    for sess in sessions:
        for i in range(0, len(sess) - 1, 2):
            a, b = sess[i], sess[i + 1]
            out.append({"time": b.get("time"), "open": a.get("open"),
                        "high": max(a["high"], b["high"]),
                        "low": min(a["low"], b["low"]),
                        "last": b.get("last")})
        if len(sess) % 2:
            out.append(sess[-1])
    return out


def tpo_counts(bars):
    """30 分鐘 TPO：先合併 15 分鐘 bars，每格 10 點。"""
    counts = Counter()
    for bar in merge_30min_bars(bars):
        start = (bar["low"] // BIN_SIZE) * BIN_SIZE
        end = (bar["high"] // BIN_SIZE) * BIN_SIZE
        for price in range(start, end + 1, BIN_SIZE):
            counts[price] += 1
    return counts


def profile_from_counts(counts, high, low):
    """POC = TPO 最多的一格；價值區由 POC 向 TPO 較多的一邊擴展至約 70%。"""
    if not counts:
        return None
    total = sum(counts.values())
    mid = (high + low) / 2
    poc = max(counts, key=lambda p: (counts[p], -abs(p - mid)))
    lo = hi = poc
    acc = counts[poc]
    while acc < VALUE_AREA_PCT * total:
        below = counts.get(lo - BIN_SIZE, 0)
        above = counts.get(hi + BIN_SIZE, 0)
        if below == 0 and above == 0:
            break
        if above >= below:
            hi += BIN_SIZE
            acc += counts.get(hi, 0)
        else:
            lo -= BIN_SIZE
            acc += counts.get(lo, 0)
    return {"poc": poc, "vah": hi, "val": lo,
            "high": high, "low": low, "tpo_total": total}


def day_profile(cache, d):
    """某交易日的 profile：快取有完整 bars 就即場計，否則用快取 profile。"""
    entry = cache["days"].get(d.isoformat(), {})
    bars = entry.get("bars") or []
    if bars and entry.get("complete"):
        high = max(b["high"] for b in bars)
        low = min(b["low"] for b in bars)
        prof = profile_from_counts(tpo_counts(bars), high, low)
        if prof:
            prof["source"] = entry.get("source", "etnet 15 分鐘 bars（快取）")
            return prof
    if entry.get("profile"):
        prof = dict(entry["profile"])
        prof.setdefault("source", entry.get("source", "快取"))
        return prof
    return None


def day_high_low(cache, d, allow_fetch=True):
    # HKEX 官方最終數優先；快取（可能係日市進行中嘅部分數據／種子數）只作後備，
    # 避免部分數據永遠蓋過官方最終高低位。
    report = hkex_report(cache, d, allow_fetch)
    if report and report["day_high"] > 0:
        return report["day_high"], report["day_low"]
    entry = cache["days"].get(d.isoformat(), {})
    if entry.get("day_high") and entry.get("day_low"):
        return entry["day_high"], entry["day_low"]
    prof = day_profile(cache, d)
    if prof and prof.get("high") and prof.get("low"):
        return prof["high"], prof["low"]
    return None, None


# ---------------------------------------------------------------- Tencent
def parse_tencent(raw):
    """Tencent hf_HSI：價、漲跌%、買、賣、高、低、時間、昨結、開、量..."""
    m = re.search(r'="([^"]+)"', raw)
    if not m:
        return None
    f = m.group(1).split(",")
    if len(f) < 13:
        return None
    try:
        return {"price": float(f[0]), "pct": float(f[1]),
                "bid": float(f[2]), "ask": float(f[3]),
                "high": float(f[4]), "low": float(f[5]),
                "time": f[6], "prev_close": float(f[7]),
                "open": float(f[8]), "date": f[12],
                "source": "Tencent hf_HSI"}
    except ValueError:
        return None


def fetch_tencent_quote():
    return parse_tencent(fetch(TENCENT_URL, timeout=8))


def breakout_score(price, resistance, support, vah=None, val=None,
                   night_range=None, external=0):
    """突破評分試版 0-100，70 確認。external: -1 跌 / 0 中性 / 1 升。"""
    def clamp(v): return max(0, min(100, int(round(v))))
    up_parts, down_parts = [], []
    # 價位企穩 25
    up_parts.append(("價位企穩", 25 if price >= resistance else
                     10 if resistance - price <= 50 else 0, 25,
                     f"{price:.0f} 對阻力 {resistance:.0f}"))
    down_parts.append(("價位跌穿", 25 if price <= support else
                       10 if price - support <= 50 else 0, 25,
                       f"{price:.0f} 對支持 {support:.0f}"))
    # 密集區 15
    up_parts.append(("密集區 VAH", 15 if vah and abs(resistance - vah) <= 50 else 5, 15,
                     f"VAH {vah}" if vah else "沒有"))
    down_parts.append(("密集區 VAL", 15 if val and abs(support - val) <= 50 else 5, 15,
                       f"VAL {val}" if val else "沒有"))
    # 波動 15：夜期波幅近平均 300 點較有利
    vol = 15 if night_range and 200 <= night_range <= 400 else 8 if night_range else 0
    up_parts.append(("波動狀態", vol, 15, f"夜期波幅 {night_range}" if night_range else "沒有"))
    down_parts.append(("波動狀態", vol, 15, f"夜期波幅 {night_range}" if night_range else "沒有"))
    # 外圍 15
    up_parts.append(("外圍方向", 15 if external > 0 else 5 if external == 0 else 0, 15, ""))
    down_parts.append(("外圍方向", 15 if external < 0 else 5 if external == 0 else 0, 15, ""))
    # 距離/確認預留 30：突破後企穩回踩先畀滿，未突破只畀接近分
    up_parts.append(("突破確認", 30 if price >= resistance + 30 else
                     15 if price >= resistance else 5 if resistance - price <= 50 else 0, 30, "回踩守住再確認"))
    down_parts.append(("跌穿確認", 30 if price <= support - 30 else
                       15 if price <= support else 5 if price - support <= 50 else 0, 30, "反彈唔返再確認"))
    return {"up": clamp(sum(x[1] for x in up_parts)), "down": clamp(sum(x[1] for x in down_parts)),
            "up_parts": up_parts, "down_parts": down_parts, "confirm_line": 70}


# --------------------------------------------------------------- etnet 入快取
def ingest_etnet(cache, etnet, now, allow_fetch=True):
    """把 etnet 即日 bars 與夜期 AT 寫入快取，並判斷 bars 屬於邊一日。

    假期保護：用 etnet 頁尾 last updated 日期核對。平日假期分時表仍是
    上一個交易日、AT 區塊仍是舊夜期，但 last updated 日期唔會係今日；
    日期不符就唔入快取（回傳警告），避免舊數扮今日／今晚。
    正常情況不受影響：06:00 開市前 bars 屬前一交易日（last updated
    可為今日凌晨或前一晚，均 >= bars 日期）；16:35 bars 屬今日，
    last updated 日期必為今日。
    回傳警告訊息 list。
    """
    warnings = []
    today = now.date()
    updated = etnet.get("last_updated")
    updated_date = updated.date() if updated else None
    bars = etnet["bars"]
    if bars:
        if now.time() < time(9, 15) or today.weekday() >= 5:
            # 開市前／週末：分時表仍是上一個交易日的日市
            prev = previous_trading_days(cache, today, 1, allow_fetch)
            bars_date = prev[0] if prev else today - timedelta(days=1)
            complete = True
        elif now.time() >= time(16, 30):
            bars_date, complete = today, True
        else:
            bars_date, complete = today, False  # 日市進行中，屬部分數據
        # 假期／舊數據檢查
        stale = False
        if bars_date == today and updated_date != today:
            stale = True  # 今日 bars 但頁面唔係今日更新 -> 今日多數係假期
        elif bars_date < today and updated_date is not None \
                and updated_date < bars_date:
            stale = True
        if stale:
            warnings.append(
                f"⚠️ etnet 頁面最後更新日期（{updated_date or '沒有'}）與今日"
                f"（{today.isoformat()}）不符，今日可能係假期；"
                "分時數據不入快取，避免舊數扮今日。")
        else:
            key = bars_date.isoformat()
            old = cache["days"].get(key, {})
            if not (old.get("complete") and not complete):
                old.update({
                    "bars": bars,
                    "complete": complete,
                    "day_high": max(b["high"] for b in bars),
                    "day_low": min(b["low"] for b in bars),
                    "source": f"etnet 15 分鐘 bars（{now:%Y-%m-%d %H:%M} HKT 擷取"
                              + ("，完整日市）" if complete else "，日市進行中）"),
                })
                cache["days"][key] = old

    # 前一日摘要若與快取某日高低吻合，標記該日完整
    prv = etnet.get("prv_day")
    if prv:
        for entry in cache["days"].values():
            if (entry.get("day_high") == prv["high"]
                    and entry.get("day_low") == prv["low"]):
                entry["complete"] = True

    # 夜期 AT 區塊：17:00 前屬上一個交易日晚開始的夜期；17:00 後屬今晚
    at = etnet.get("at")
    if at and at["high"] > 0:
        if now.time() >= time(17, 0) and today.weekday() < 5:
            night_start, complete = today, False
            stale = updated_date != today  # 假期傍晚 AT 仍是舊夜期
        else:
            prev = previous_trading_days(cache, today, 1, allow_fetch)
            night_start = prev[0] if prev else today - timedelta(days=1)
            # 凌晨 03:00 前夜期未完，唔可以標完整
            complete = not (now.time() < time(3, 0)
                            and night_start == today - timedelta(days=1))
            stale = updated_date is not None and updated_date < night_start
        if stale:
            warnings.append(
                f"⚠️ etnet 夜期（AT）數據日期（{updated_date or '沒有'}）與"
                f"今晚（{today.isoformat()}）不符，今日可能係假期；"
                "夜期數據不入快取。")
        else:
            key = night_start.isoformat()
            old = cache["nights"].get(key, {})
            if not (old.get("complete") and not complete):
                cache["nights"][key] = {
                    "high": at["high"], "low": at["low"], "close": at["last"],
                    "complete": complete,
                    "source": f"etnet 夜期（AT）報價（{now:%Y-%m-%d %H:%M} HKT 擷取）",
                }
    return warnings


def night_figures(cache, night_start, allow_fetch=True):
    """某晚開始的夜期高／低／收：HKEX 下一個交易日報告優先，其次快取。"""
    # HKEX 報告：夜期（night_start 晚開始）出現在下一個交易日的報告
    d = night_start + timedelta(days=1)
    for _ in range(7):
        if d.weekday() < 5:
            report = hkex_report(cache, d, allow_fetch)
            if report:
                if (report["prev_trading_day"] == night_start.isoformat()
                        and report["night_high"] > 0):
                    return {"high": report["night_high"],
                            "low": report["night_low"],
                            "close": report["night_close"],
                            "source": f"HKEX 每日報告 {d.isoformat()}"}
                break
        d += timedelta(days=1)
    cached = cache["nights"].get(night_start.isoformat())
    if cached:
        return cached
    return None


# ------------------------------------------------------------------ 周／月
def period_high_low(cache, start, report_date, etnet, now, allow_fetch=True):
    """start 至報告日時段內，日市 + 夜期（以開始日期歸屬）的高低位。

    包括報告日日市（進行中則截至執行時，取 etnet Today 高低）；
    不包括報告日晚才開始的夜期。
    """
    highs, lows = [], []  # (價位, 日期, 時段)
    hkex_nights = set()    # 已有 HKEX 夜期數的夜期開始日期（快取唔再重複計）
    report_day_hkex = False
    d = start
    while d <= report_date:
        if d.weekday() < 5:
            report = hkex_report(cache, d, allow_fetch)
            if report:
                if d == report_date:
                    report_day_hkex = True
                if report["day_high"] > 0:
                    highs.append((report["day_high"], d, "日市"))
                    lows.append((report["day_low"], d, "日市"))
                # 該報告的夜期屬上一個交易日晚開始
                night_start = date.fromisoformat(report["prev_trading_day"])
                if start <= night_start <= report_date and report["night_high"] > 0:
                    highs.append((report["night_high"], night_start, "夜期"))
                    lows.append((report["night_low"], night_start, "夜期"))
                    hkex_nights.add(night_start)
        d += timedelta(days=1)

    # 報告日日市：HKEX 報告已出就以官方最終數為準，唔再用 etnet／快取
    # 部分數據補（避免舊部分數蓋過最終數）；報告未出先用 etnet Today。
    if not report_day_hkex:
        if etnet and report_date == now.date() and etnet.get("today"):
            t = etnet["today"]
            if t["high"] > 0:
                highs.append((t["high"], report_date, "日市（截至執行時）"))
                lows.append((t["low"], report_date, "日市（截至執行時）"))
        cached_day = cache["days"].get(report_date.isoformat(), {})
        if cached_day.get("day_high") and cached_day.get("day_low"):
            highs.append((cached_day["day_high"], report_date, "日市（快取）"))
            lows.append((cached_day["day_low"], report_date, "日市（快取）"))
    # 最近一晚夜期可能未入 HKEX 報告：用快取（etnet AT）補上；
    # 已有 HKEX 數的夜期唔用快取，避免舊數重複／蓋過官方數。
    for key, night in cache["nights"].items():
        nd = date.fromisoformat(key)
        if start <= nd < report_date and nd not in hkex_nights and night.get("high"):
            highs.append((night["high"], nd, "夜期"))
            lows.append((night["low"], nd, "夜期"))

    if not highs or not lows:
        return None
    high = max(highs, key=lambda x: x[0])
    low = min(lows, key=lambda x: x[0])
    # 時段內有交易日 HKEX 擷取失敗（非假期）：幅度可能偏細，必須標明
    missing = sorted(d for d in _HKEX_FAILURES
                     if start.isoformat() <= d <= report_date.isoformat())
    return {"high": high[0], "high_when": f"{high[1]:%m-%d} {high[2]}",
            "low": low[0], "low_when": f"{low[1]:%m-%d} {low[2]}",
            "range": high[0] - low[0],
            "incomplete": bool(missing), "missing": missing}


# --------------------------------------------------------------------- 主程式
def build_report(report_date, cache, etnet, now, allow_fetch=True):
    lines = []
    if allow_fetch:
        # 預取：本月首日與 45 日前取較早者，至報告日（涵蓋周／月／4 日所需）
        start = min(report_date.replace(day=1),
                    report_date - timedelta(days=45))
        prefetch_hkex(cache, start, report_date)
    prev_days = previous_trading_days(cache, report_date, 4, allow_fetch)
    if not prev_days:
        return "沒有：找不到報告日之前的交易日數據（HKEX 報告取不到）。"

    # ---- 1. 前一日市四度空間
    d1 = prev_days[0]
    prof = day_profile(cache, d1)
    high, low = day_high_low(cache, d1, allow_fetch)
    lines.append(f"1. 前一日市四度空間圖參數（{d1.isoformat()}，09:15–16:30）")
    if prof:
        lines.append(
            f"POC {fmt(prof['poc'])}｜VAH {fmt(prof['vah'])}｜"
            f"VAL {fmt(prof['val'])}｜日市高位 {fmt(high)}｜日市低位 {fmt(low)}")
        lines.append(f"（POC = 成交最集中的價位；VAH／VAL = 約 70% 價值區上下緣；"
                     f"來源：{prof.get('source', '快取')}）")
    else:
        lines.append(
            f"POC 沒有｜VAH 沒有｜VAL 沒有｜日市高位 {fmt(high)}｜日市低位 {fmt(low)}")
        lines.append("（該日 15 分鐘 bars 不在快取，POC／VAH／VAL 沒有，不估數；"
                     "高低位取自 HKEX 每日報告。）")
    lines.append("")

    # ---- 2. 4 日市
    four = list(reversed(prev_days))  # 由舊至新
    lines.append("2. 4 日市四度空間圖參數（"
                 + "、".join(f"{d:%m-%d}" for d in four) + "）")
    composite_counts = Counter()
    composite_ok = len(four) == 4
    all_high, all_low = [], []
    for d in four:
        p = day_profile(cache, d)
        h, l = day_high_low(cache, d, allow_fetch)
        if h:
            all_high.append(h)
            all_low.append(l)
        if p:
            lines.append(f"{d.isoformat()}：POC {fmt(p['poc'])}｜VAH {fmt(p['vah'])}｜"
                         f"VAL {fmt(p['val'])}｜高 {fmt(h)}｜低 {fmt(l)}")
        else:
            lines.append(f"{d.isoformat()}：POC 沒有｜VAH 沒有｜VAL 沒有｜"
                         f"高 {fmt(h)}｜低 {fmt(l)}")
        bars = cache["days"].get(d.isoformat(), {}).get("bars") or []
        if bars and cache["days"][d.isoformat()].get("complete"):
            composite_counts.update(tpo_counts(bars))
        else:
            composite_ok = False
    if composite_ok and composite_counts and all_high:
        comp = profile_from_counts(composite_counts, max(all_high), min(all_low))
        lines.append(f"4 日合成：POC {fmt(comp['poc'])}｜VAH {fmt(comp['vah'])}｜"
                     f"VAL {fmt(comp['val'])}｜4 日波幅 {fmt(min(all_low))}–"
                     f"{fmt(max(all_high))}（{max(all_high) - min(all_low)} 點）")
    elif all_high:
        lines.append(f"4 日合成 POC／VAH／VAL：沒有（未集齊 4 日完整 bars，不估數）｜"
                     f"4 日波幅 {fmt(min(all_low))}–{fmt(max(all_high))}"
                     f"（{max(all_high) - min(all_low)} 點）")
    else:
        lines.append("4 日合成：沒有")
    lines.append("")

    # ---- 3. 夜期 + 本周／本月
    night_start = d1  # 上一個交易日晚開始，至報告日凌晨 03:00
    night = night_figures(cache, night_start, allow_fetch)
    lines.append(f"3. 恒指夜期高低位（{night_start.isoformat()} 17:00 – "
                 f"{report_date.isoformat()} 03:00）")
    if night:
        rng = night["high"] - night["low"]
        lines.append(f"夜期高位 {fmt(night['high'])}｜夜期低位 {fmt(night['low'])}｜"
                     f"波幅 {rng} 點｜收市 {fmt(night.get('close'))}")
        lines.append(f"（來源：{night.get('source', '快取')}）")
    else:
        lines.append("夜期高位 沒有｜夜期低位 沒有｜波幅 沒有｜收市 沒有")

    monday = report_date - timedelta(days=report_date.weekday())
    month_start = report_date.replace(day=1)
    week = period_high_low(cache, monday, report_date, etnet, now, allow_fetch)
    month = period_high_low(cache, month_start, report_date, etnet, now, allow_fetch)
    if week and month:
        lines.append(f"本周：高 {week['high']} / 低 {week['low']} / 幅度 {week['range']} 點；"
                     f"本月：高 {month['high']} / 低 {month['low']} / 幅度 {month['range']}點")
        lines.append(f"（本周高位 {week['high_when']}、低位 {week['low_when']}；"
                     f"本月高位 {month['high_when']}、低位 {month['low_when']}；"
                     f"連夜期計，夜期以開始日期歸屬；報告日日市進行中則截至執行時。）")
        if week.get("incomplete") or month.get("incomplete"):
            missing = sorted(set(week.get("missing", []) + month.get("missing", [])))
            lines.append(f"⚠️ 數據可能不齊：HKEX 報告擷取失敗（{', '.join(missing)}），"
                         "本周／本月幅度可能偏細。")
    else:
        lines.append("本周：沒有；本月：沒有")
    for warning in hkex_warnings():
        if warning not in lines:
            lines.append(warning)
    return "\n".join(lines)


def get_report_data(report_date, cache_path=None, allow_fetch=True, now=None):
    """Streamlit / 程式呼叫入口：回傳結構化 dict + 純文字報告。"""
    now = now or datetime.now(HKT)
    reset_hkex_failures()
    cache_path = Path(cache_path) if cache_path else Path(__file__).resolve().parent / "hsi_cache.json"
    cache = load_cache(cache_path)
    if allow_fetch:
        start = min(report_date.replace(day=1), report_date - timedelta(days=45))
        prefetch_hkex(cache, start, report_date)
    etnet, notes, quote = None, [], None
    if allow_fetch and report_date == now.date():
        # 報價 Tencent 優先，etnet 後備；15 分鐘 bars 仍靠 etnet
        try:
            quote = fetch_tencent_quote()
        except (urllib.error.URLError, OSError, ValueError) as exc:
            notes.append(f"Tencent 擷取失敗：{exc}；報價改用 etnet 後備。")
        try:
            etnet = parse_etnet(fetch(ETNET_URL))
            notes.extend(ingest_etnet(cache, etnet, now, allow_fetch))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            notes.append(f"etnet 擷取失敗：{exc}；改用快取／HKEX。")
        if quote is None and etnet:
            # 後備報價跟時段揀：日市用 Today，夜期／開市前用 AT；
            # 唔好日間仲用舊夜期價扮現價。
            _day_session = now.weekday() < 5 and time(9, 15) <= now.time() <= time(16, 30)
            if _day_session:
                src, _session = etnet.get("today") or etnet.get("regular") or {}, "day"
                if not src.get("last"):
                    src, _session = etnet.get("at") or {}, "night"
            else:
                src, _session = etnet.get("at") or {}, "night"
                if not src.get("last"):
                    src, _session = etnet.get("today") or etnet.get("regular") or {}, "day"
            if src.get("last"):
                quote = {"price": src["last"], "high": src.get("high"),
                         "low": src.get("low"), "date": report_date.isoformat(),
                         "time": "", "session": _session,
                         "source": "etnet 期指（後備）"}
    elif allow_fetch:
        notes.append("報告日期不是今日，etnet 即日數據不適用，只用快取／HKEX。")
    text = build_report(report_date, cache, etnet, now, allow_fetch)
    try:
        save_cache(cache_path, cache)
    except OSError:
        pass  # Streamlit Cloud 檔案系統短暫存在，寫不到不影響顯示
    # 結構化數據（供 UI 卡片／表格）
    prev_days = previous_trading_days(cache, report_date, 4, allow_fetch)
    data = {"report_date": report_date.isoformat(),
            "generated_at": now.strftime("%Y-%m-%d %H:%M HKT"),
            "front_month": (etnet or {}).get("front_month"),
            "notes": notes, "text": text, "quote": quote,
            "section1": None, "section2": [], "composite": None,
            "section3": None, "week": None, "month": None}
    if prev_days:
        d1 = prev_days[0]
        prof = day_profile(cache, d1); high, low = day_high_low(cache, d1, allow_fetch)
        data["section1"] = {"date": d1.isoformat(),
            "poc": prof["poc"] if prof else None, "vah": prof["vah"] if prof else None,
            "val": prof["val"] if prof else None, "high": high, "low": low,
            "source": prof.get("source") if prof else "HKEX 每日報告（高低位）；bars 不在快取"}
        counts, ok, hs, ls = Counter(), len(prev_days)==4, [], []
        for d in reversed(prev_days):
            p = day_profile(cache, d); h, l = day_high_low(cache, d, allow_fetch)
            data["section2"].append({"date": d.isoformat(),
                "poc": p["poc"] if p else None, "vah": p["vah"] if p else None,
                "val": p["val"] if p else None, "high": h, "low": l})
            if h: hs.append(h); ls.append(l)
            bars = cache["days"].get(d.isoformat(), {}).get("bars") or []
            if bars and cache["days"][d.isoformat()].get("complete"):
                counts.update(tpo_counts(bars))
            else:
                ok = False
        if hs:
            comp = profile_from_counts(counts, max(hs), min(ls)) if ok and counts else None
            data["composite"] = {"poc": comp["poc"] if comp else None,
                "vah": comp["vah"] if comp else None, "val": comp["val"] if comp else None,
                "range_high": max(hs), "range_low": min(ls), "range": max(hs)-min(ls)}
        night = night_figures(cache, d1, allow_fetch)
        if quote and quote.get("source") == "Tencent hf_HSI" \
                and quote.get("date") == report_date.isoformat() \
                and (report_date.weekday() >= 5 or now.time() < time(9, 15)) \
                and quote.get("high") and quote.get("low"):
            night = {"high": int(quote["high"]), "low": int(quote["low"]),
                     "close": int(round(quote["price"])),
                     "source": f"Tencent hf_HSI {quote.get('date')} {quote.get('time')}"}
        data["section3"] = {"night_start": d1.isoformat(), "report_date": report_date.isoformat(),
            "high": night["high"] if night else None, "low": night["low"] if night else None,
            "close": night.get("close") if night else None,
            "range": (night["high"]-night["low"]) if night else None,
            "source": night.get("source") if night else None}
        monday = report_date - timedelta(days=report_date.weekday())
        data["week"] = period_high_low(cache, monday, report_date, etnet, now, allow_fetch)
        data["month"] = period_high_low(cache, report_date.replace(day=1), report_date, etnet, now, allow_fetch)
    header = f"恒指期貨每日報告（第 1、2、3 部分）— 報告日 {report_date.isoformat()}｜執行時間 {data['generated_at']}"
    if data["front_month"]: header += f"｜主力合約 {data['front_month']}"
    data["full_text"] = header + "\n" + "\n".join(notes + [text]) + "\n"
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="恒指期貨每日報告第 1、2、3 部分（獨立版）")
    parser.add_argument("--date", help="報告日期 YYYY-MM-DD（預設今日 HKT）")
    parser.add_argument("--cache", help="快取 JSON 路徑（預設：腳本旁 hsi_cache.json）")
    parser.add_argument("--offline", action="store_true",
                        help="不連網，只用快取（HKEX／etnet 均不擷取）")
    parser.add_argument("--tencent", action="store_true",
                        help="額外擷取 Tencent hf_HSI 作交叉核對（經常 timeout）")
    parser.add_argument("--output", help="同時把報告寫入此檔案")
    args = parser.parse_args(argv)

    now = datetime.now(HKT)
    reset_hkex_failures()
    report_date = (date.fromisoformat(args.date) if args.date else now.date())
    cache_path = (Path(args.cache) if args.cache
                  else Path(__file__).resolve().parent / "hsi_cache.json")
    cache = load_cache(cache_path)
    allow_fetch = not args.offline

    if allow_fetch:
        start = min(report_date.replace(day=1),
                    report_date - timedelta(days=45))
        prefetch_hkex(cache, start, report_date)

    etnet = None
    notes = []
    if allow_fetch and report_date == now.date():
        try:
            etnet = parse_etnet(fetch(ETNET_URL))
            notes.extend(ingest_etnet(cache, etnet, now, allow_fetch))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            notes.append(f"（etnet 擷取失敗：{exc}；改用快取／HKEX。）")
    elif allow_fetch:
        notes.append("（報告日期不是今日，etnet 即日數據不適用，只用快取／HKEX。）")

    report = build_report(report_date, cache, etnet, now, allow_fetch)
    save_cache(cache_path, cache)

    header = (f"恒指期貨每日報告（第 1、2、3 部分）— 報告日 {report_date.isoformat()}"
              f"｜執行時間 {now:%Y-%m-%d %H:%M} HKT")
    if etnet and etnet.get("front_month"):
        header += f"｜主力合約 {etnet['front_month']}"
    output = header + "\n" + "\n".join(notes + [report]) + "\n"

    if args.tencent and allow_fetch:
        try:
            raw = fetch(TENCENT_URL, timeout=6)
            output += f"（Tencent hf_HSI 交叉核對：{raw.strip()[:160]}）\n"
        except (urllib.error.URLError, OSError) as exc:
            output += f"（Tencent hf_HSI 擷取失敗：{exc}，不影響以上數字。）\n"

    sys.stdout.write(output)
    if args.output:
        Path(args.output).write_text(output, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
