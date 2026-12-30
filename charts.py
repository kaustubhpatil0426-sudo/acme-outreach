"""
Charts for the Dashboard tab. Horizontal bars only: easy to read, labels never collide.
Colors follow a validated palette (blue for data, quiet gray for "everything else").
"""
import json
import re
from collections import Counter

import altair as alt
import pandas as pd
import streamlit as st

LIGHT = {"blue": "#2a78d6", "gray": "#c3c2b7", "text": "#0b0b0b", "muted": "#52514e"}
DARK = {"blue": "#3987e5", "gray": "#55544f", "text": "#f0efec", "muted": "#c3c2b7"}


def colors() -> dict:
    try:
        return DARK if st.context.theme.type == "dark" else LIGHT
    except Exception:
        return LIGHT


def hbar(data: pd.DataFrame, label: str, value: str, title_value: str,
         highlight: str | None = None, sort: list | None = None, height_per_bar: int = 34):
    """Horizontal bar chart with the number written at the end of each bar and hover tooltips."""
    c = colors()
    y_sort = sort if sort is not None else "-x"
    if highlight is None:
        color = alt.value(c["blue"])
    else:
        color = alt.condition(alt.datum[label] == highlight, alt.value(c["blue"]), alt.value(c["gray"]))
    base = alt.Chart(data).encode(
        y=alt.Y(f"{label}:N", sort=y_sort, title=None,
                axis=alt.Axis(labelLimit=260, labelColor=c["text"], ticks=False, domain=False, labelPadding=8)),
        x=alt.X(f"{value}:Q", title=None, axis=None),
        tooltip=[alt.Tooltip(f"{label}:N", title=" "), alt.Tooltip(f"{value}:Q", title=title_value)],
    )
    bars = base.mark_bar(size=18, cornerRadiusEnd=4).encode(color=color)
    text = base.mark_text(align="left", dx=6, color=c["text"], fontSize=13).encode(text=f"{value}:Q")
    return (bars + text).properties(height=max(80, height_per_bar * len(data))).configure_view(strokeWidth=0)


# ---------- data helpers ----------
def funnel_data(df: pd.DataFrame) -> pd.DataFrame:
    s = df["status"]
    written = (df["subject"].astype(str).str.strip() != "") | s.isin(["drafted", "approved", "sent"])
    rows = [
        ("1. Imported", len(df)),
        ("2. Website checked", int((df["audit"].astype(str) != "").sum())),
        ("3. Email written", int(written.sum())),
        ("4. Approved", int(s.isin(["approved", "sent"]).sum())),
        ("5. Sent", int((s == "sent").sum())),
    ]
    return pd.DataFrame(rows, columns=["Stage", "Leads"])


def problems_data(df: pd.DataFrame, top: int = 10) -> pd.DataFrame:
    cnt = Counter()
    for a in df["audit"]:
        if not a:
            continue
        titles = {re.sub(r"\s*\(.*\)$", "", i["title"]) for i in json.loads(a).get("issues", [])}
        cnt.update(titles)  # each problem counted once per lead
    return pd.DataFrame(cnt.most_common(top), columns=["Problem", "Leads"])
