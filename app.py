#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""恒指期貨每日報告 — Streamlit app（第 1、2、3 部分）。"""
from datetime import date, datetime

import streamlit as st

from hsi_core import HKT, breakout_score, get_report_data

st.set_page_config(page_title="恒指期貨每日報告", page_icon="📈", layout="wide")


def fmt(v):
    return "沒有" if v is None else f"{v:,}"


@st.cache_data(ttl=300, show_spinner=False)
def load(report_date_iso: str, refresh_token: int):
    return get_report_data(date.fromisoformat(report_date_iso))


st.markdown(
    "<h1 style='white-space:nowrap;font-size:clamp(24px,6vw,44px);margin:0'>"
    "恒指期貨每日報告</h1>", unsafe_allow_html=True)

st.markdown("""<style>
h2{font-size:clamp(20px,5vw,28px)!important;line-height:1.25!important;overflow-wrap:anywhere}
h3{font-size:clamp(16px,4vw,20px)!important;line-height:1.3!important}
[data-testid="stMetricValue"]{font-size:clamp(18px,5vw,32px);white-space:normal;overflow-wrap:anywhere}
[data-testid="stHorizontalBlock"]{flex-wrap:wrap}
[data-testid="stHorizontalBlock"]>[data-testid="stColumn"]{min-width:min(150px,100%)!important;flex:1 1 150px!important}
</style>""", unsafe_allow_html=True)
today_hkt = datetime.now(HKT).date()
col_date, col_btn = st.columns([2, 1])
with col_date:
    report_date = st.date_input("報告日期", value=today_hkt, max_value=today_hkt)
with col_btn:
    st.write("")
    if st.button("🔄 重新擷取", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

with st.spinner("擷取 etnet／HKEX 數據中（首次約 30–45 秒）…"):
    data = load(report_date.isoformat(), 0)

meta = f"報告日 {data['report_date']}｜產生時間 {data['generated_at']}"
if data.get("front_month"):
    meta += f"｜主力合約 {data['front_month']}"
st.caption(meta)
for note in data["notes"]:
    st.warning(note)

# ---- 1. 前一日市四度空間
s1 = data["section1"]
st.header("1. 前一日市四度空間圖參數")
st.subheader(f"（{s1['date'] if s1 else '沒有'}，09:15–16:30）")
if s1:
    _cells = "".join(
        f"<div style='min-width:0'><div style='color:#808495;font-size:clamp(11px,3vw,14px);white-space:nowrap'>{label}</div>"
        f"<div style='font-size:clamp(15px,4.5vw,30px);white-space:nowrap'>{fmt(s1[key])}</div></div>"
        for label, key in zip(["POC", "VAH", "VAL", "日市高位", "日市低位"],
                              ["poc", "vah", "val", "high", "low"]))
    st.markdown(f"<div style='display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:8px'>{_cells}</div>",
                unsafe_allow_html=True)
    st.caption(f"POC = 成交最集中的價位；VAH／VAL = 約 70% 價值區上下緣。來源：{s1['source']}")
else:
    st.info("沒有")

# ---- 2. 4 日市四度空間
st.header("2. 4 日市四度空間圖參數")
if data["section2"]:
    _head = "".join(f"<th style='text-align:left;padding:6px 8px;white-space:nowrap'>{h}</th>"
                    for h in ["日期", "POC", "VAH", "VAL", "高", "低"])
    _rows = "".join(
        "<tr>" + "".join(
            f"<td style='padding:6px 8px;white-space:nowrap'>{v}</td>"
            for v in [r["date"], fmt(r["poc"]), fmt(r["vah"]), fmt(r["val"]),
                      fmt(r["high"]), fmt(r["low"])]) + "</tr>"
        for r in data["section2"])
    st.markdown(
        "<div style='overflow-x:auto'><table style='width:100%;border-collapse:collapse;"
        f"font-size:clamp(13px,3.5vw,16px)'><tr>{_head}</tr>{_rows}</table></div>",
        unsafe_allow_html=True)
    comp = data["composite"]
    if comp:
        if comp["poc"] is not None:
            st.write(f"4 日合成：POC {fmt(comp['poc'])}｜VAH {fmt(comp['vah'])}｜"
                     f"VAL {fmt(comp['val'])}｜4 日波幅 {fmt(comp['range_low'])}–"
                     f"{fmt(comp['range_high'])}（{comp['range']} 點）")
        else:
            st.write(f"4 日合成 POC／VAH／VAL：沒有（未集齊 4 日完整 bars，不估數）｜"
                     f"4 日波幅 {fmt(comp['range_low'])}–{fmt(comp['range_high'])}"
                     f"（{comp['range']} 點）")
else:
    st.info("沒有")

# ---- 3. 夜期 + 本周／本月
s3 = data["section3"]
st.header("3. 恒指夜期高低位 + 本周／本月")
if s3:
    st.write(f"夜期：高 {fmt(s3['high'])} / 低 {fmt(s3['low'])}")
    if s3.get("source"):
        st.caption(f"來源：{s3['source']}")
else:
    st.info("沒有")

week, month = data["week"], data["month"]
if week and month:
    st.write(f"本周：高 {week['high']} / 低 {week['low']} / 幅度 {week['range']} 點")
    st.write(f"本月：高 {month['high']} / 低 {month['low']} / 幅度 {month['range']} 點")
    st.caption(f"本周高位 {week['high_when']}、低位 {week['low_when']}；"
               f"本月高位 {month['high_when']}、低位 {month['low_when']}；"
               "連夜期計，夜期以開始日期歸屬；報告日日市進行中則截至擷取時。")
    if week.get("incomplete") or month.get("incomplete"):
        missing = sorted(set(week.get("missing", []) + month.get("missing", [])))
        st.warning(f"⚠️ 數據可能不齊：HKEX 報告擷取失敗（{', '.join(missing)}），"
                   "本周／本月幅度可能偏細。")
else:
    st.write("本周：沒有")
    st.write("本月：沒有")

# ---- 4. 突破評分（試版，效果圖版式）
st.header("4. 恒指期貨突破量化評分")
quote = data.get("quote") or {}
default_price = quote.get("price") or (s3 or {}).get("close") or (s1 or {}).get("poc") or 22000
comp = data.get("composite") or {}
default_vah = comp.get("vah") or (s1 or {}).get("vah")
default_val = comp.get("val") or (s1 or {}).get("val")
c1, c2, c3 = st.columns(3)
# Widget key 跟報價／報告日走：重新擷取到新價、新一日預設 VAH／VAL 同外圍中性
# 先會更新，唔會畀舊 session 嘅輸入值靜靜蓋住新預設；同一報價下手改仍然保留。
_quote_key = f"{quote.get('date', '')}_{quote.get('time', '')}_{default_price}"
price = c1.number_input("現價／夜收", value=float(default_price), step=1.0,
                        key=f"price_{_quote_key}")
resistance = c2.number_input("阻力位", value=float(default_vah or price + 100), step=10.0,
                             key=f"resistance_{data['report_date']}_{default_vah}")
support = c3.number_input("支持位", value=float(default_val or price - 100), step=10.0,
                          key=f"support_{data['report_date']}_{default_val}")
external_label = st.radio("外圍方向", ["升", "中性", "跌"], index=1, horizontal=True,
                          key=f"external_{data['report_date']}")
external = {"升": 1, "中性": 0, "跌": -1}[external_label]
score = breakout_score(price, resistance, support, vah=default_vah, val=default_val,
                       night_range=(s3 or {}).get("range"), external=external)
_now = datetime.now(HKT)
# 用報價本身嘅時間分日市／夜期，唔用開 app 嘅時間：16:30 後開 app，
# 日市收市價仍然係「現價收」，唔會誤寫「夜期收」；報價冇時間先用而家時間。
_qtime = str(quote.get("time") or "")
try:
    _qh, _qm = int(_qtime[:2]), int(_qtime[3:5])
    _quote_hm = (_qh, _qm)
except (ValueError, IndexError):
    _quote_hm = (_now.hour, _now.minute)
_has_day_price = bool(quote.get("price")) and (
    quote.get("session") == "day" or (
        quote.get("session") != "night"
        and quote.get("date") == _now.date().isoformat()
        and _now.weekday() < 5
        and (9, 15) <= _quote_hm <= (16, 30)))
price_label = "現價收" if _has_day_price else "夜期收"
# 結論跟評分走：邊邊夠 70 先講確認，唔好寫死「兩邊未夠」
if score["up"] >= 70:
    _held = (f"向上 {score['up']} 分已確認。企穩 {resistance:.0f}＋回踩守住，走淡倉。")
    _flat = (f"向上 {score['up']} 分已確認。回踩 {resistance:.0f} 守住先 LC，中間唔追。")
elif score["down"] >= 70:
    _held = (f"向下 {score['down']} 分已確認。跌穿 {support:.0f} 守淡倉睇 {support - 200:.0f}。")
    _flat = (f"向下 {score['down']} 分已確認。反彈 {support:.0f} 唔返先 LP，中間唔追。")
else:
    _held = (f"兩邊未夠 70 分，唔追。企穩 {resistance:.0f}＋回踩守住，走淡倉；"
             f"跌穿 {support:.0f} 守淡倉睇 {support - 200:.0f}。")
    _flat = (f"空倉唔入，企穩 {resistance:.0f} 回踩先 LC，"
             f"跌穿 {support:.0f} 先 LP，中間唔追。")

def _card(title, val, color):
    note = "已確認" if val >= 70 else "未確認，唔追"
    return (f"<div style='flex:1 1 220px;min-width:min(220px,100%);background:#16213a;border-radius:16px;padding:20px'>"
            f"<div style='color:#fff;font-size:20px'>{title}</div>"
            f"<div style='color:{color};font-size:clamp(40px,12vw,56px);line-height:1.1'>{val}"
            f"<span style='color:#9fb3c8;font-size:20px'> / 100</span></div>"
            f"<div style='background:#2a3a5c;border-radius:8px;height:14px'>"
            f"<div style='background:{color};width:{val}%;height:14px;border-radius:8px'></div></div>"
            f"<div style='color:#9fb3c8;margin-top:8px'>{note}　確認線 70</div></div>")

rows_html = ""
for (n, v, m, note), (_, dv, _, _) in zip(score["up_parts"], score["down_parts"]):
    pct = int(v / m * 100) if m else 0
    rows_html += (
        f"<div style='display:flex;flex-wrap:wrap;align-items:center;gap:8px 16px;margin:10px 0'>"
        f"<div style='flex:1 1 140px;color:#fff'>{n}</div>"
        f"<div style='flex:0 1 110px;color:#f5c518;white-space:nowrap'>上 {v}/{m}　下 {dv}/{m}</div>"
        f"<div style='flex:1 1 120px;background:#2a3a5c;border-radius:8px;height:14px'>"
        f"<div style='background:#2ecc71;width:{pct}%;height:14px;border-radius:8px'></div></div>"
        f"<div style='flex:1 1 160px;color:#9fb3c8'>{note}</div></div>")

target = support - 200
st.markdown(
    f"<div style='background:#0b1220;border-radius:16px;padding:clamp(14px,4vw,24px)'>"
    f"<div style='text-align:center;color:#f5c518;font-size:clamp(24px,6vw,34px)'>恒指期貨突破量化評分</div>"
    f"<div style='text-align:center;color:#9fb3c8;margin:6px 0 20px'>"
    f"{data['report_date']} {price_label} {price:.0f}</div>"
    f"<div style='display:flex;flex-wrap:wrap;gap:20px'>"
    + _card(f"向上突破 {resistance:.0f}", score["up"], "#2ecc71")
    + _card(f"向下跌穿 {support:.0f}", score["down"], "#e74c3c")
    + f"</div>"
    f"<div style='color:#f5c518;font-size:24px;margin:24px 0 6px'>評分明細</div>"
    + rows_html
    + f"<div style='color:#f5c518;font-size:24px;margin:24px 0 6px'>關鍵位</div>"
    f"<div style='color:#fff'>阻力：{resistance:.0f}／VAH {fmt(default_vah)}　"
    f"支持：{support:.0f}／VAL {fmt(default_val)}　POC {fmt(comp.get('poc') or (s1 or {}).get('poc'))}</div>"
    f"<div style='background:#16213a;border-radius:16px;padding:18px;margin-top:20px'>"
    f"<p style='color:#f5c518;font-size:18px;margin:4px 0'>持貨結論：{_held}</p>"
    f"<p style='color:#f5c518;font-size:18px;margin:4px 0'>未持貨結論：{_flat}</p></div></div>",
    unsafe_allow_html=True)
if quote:
    st.caption(f"報價來源：{quote.get('source')} {quote.get('date','')} {quote.get('time','')}")

st.divider()
st.download_button("⬇️ 下載報告（.txt）", data["full_text"],
                   file_name=f"hsi-report-{data['report_date']}.txt",
                   mime="text/plain")
with st.expander("純文字報告"):
    st.code(data["full_text"], language=None)
