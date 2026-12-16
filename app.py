#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""恒指期貨每日報告 — Streamlit app（第 1、2、3 部分）。"""
from datetime import date, datetime

import streamlit as st

from hsi_core import HKT, get_report_data

st.set_page_config(page_title="恒指期貨每日報告", page_icon="📈", layout="wide")


def fmt(v):
    return "沒有" if v is None else f"{v:,}"


@st.cache_data(ttl=300, show_spinner=False)
def load(report_date_iso: str, refresh_token: int):
    return get_report_data(date.fromisoformat(report_date_iso))


st.title("恒指期貨每日報告")
st.caption("第 1、2、3 部分｜資料：etnet 期指分時／夜期 AT + HKEX 每日報告｜取不到寫「沒有」，不估數")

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
st.header(f"1. 前一日市四度空間圖參數（{s1['date'] if s1 else '沒有'}，09:15–16:30）")
if s1:
    cols = st.columns(5)
    for col, label, key in zip(cols, ["POC", "VAH", "VAL", "日市高位", "日市低位"],
                               ["poc", "vah", "val", "high", "low"]):
        col.metric(label, fmt(s1[key]))
    st.caption(f"POC = 成交最集中的價位；VAH／VAL = 約 70% 價值區上下緣。來源：{s1['source']}")
else:
    st.info("沒有")

# ---- 2. 4 日市四度空間
st.header("2. 4 日市四度空間圖參數")
if data["section2"]:
    st.dataframe(
        [{"日期": r["date"], "POC": fmt(r["poc"]), "VAH": fmt(r["vah"]),
          "VAL": fmt(r["val"]), "高": fmt(r["high"]), "低": fmt(r["low"])}
         for r in data["section2"]],
        use_container_width=True, hide_index=True)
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
st.header("3. 恒指夜期高低位 + 本周／本月"
          + (f"（{s3['night_start']} 17:00 – {s3['report_date']} 03:00）" if s3 else ""))
if s3:
    cols = st.columns(4)
    for col, label, key in zip(cols, ["夜期高位", "夜期低位", "波幅（點）", "收市"],
                               ["high", "low", "range", "close"]):
        col.metric(label, fmt(s3[key]))
    if s3.get("source"):
        st.caption(f"來源：{s3['source']}")
else:
    st.info("沒有")

week, month = data["week"], data["month"]
if week and month:
    st.subheader(f"本周：高 {week['high']} / 低 {week['low']} / 幅度 {week['range']} 點；"
                 f"本月：高 {month['high']} / 低 {month['low']} / 幅度 {month['range']}點")
    st.caption(f"本周高位 {week['high_when']}、低位 {week['low_when']}；"
               f"本月高位 {month['high_when']}、低位 {month['low_when']}；"
               "連夜期計，夜期以開始日期歸屬；報告日日市進行中則截至擷取時。")
    if week.get("incomplete") or month.get("incomplete"):
        missing = sorted(set(week.get("missing", []) + month.get("missing", [])))
        st.warning(f"⚠️ 數據可能不齊：HKEX 報告擷取失敗（{', '.join(missing)}），"
                   "本周／本月幅度可能偏細。")
else:
    st.write("本周：沒有；本月：沒有")

st.divider()
st.download_button("⬇️ 下載報告（.txt）", data["full_text"],
                   file_name=f"hsi-report-{data['report_date']}.txt",
                   mime="text/plain")
with st.expander("純文字報告"):
    st.code(data["full_text"], language=None)
