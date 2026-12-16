"""Design tokens: TikTok colours with an Apple-style (HIG) visual language. See docs/DASHBOARD.md -> Design system.

Pink and cyan are accents only (target 10% or less of a screen). Chart series order: pink, cyan, violet, amber;
at most 4 series per chart. Semantic colours: success green, warning amber, danger = pink. Grey stays the colour for
secondary, previous or healthy data. Values here are mode-neutral.
"""
from __future__ import annotations

# Brand accents (same hex in both modes, except the dark-mode pink).
PINK = "#FE2C55"
PINK_DARK = "#FF4D6D"
PINK_TEXT = "#D3123E"  # pink for text on light surfaces: #FE2C55 is 3.7:1 on white, below WCAG AA
CYAN = "#25F4EE"
VIOLET = "#8B5CF6"
AMBER = "#FFB02E"
SUCCESS = "#00C566"
WARNING = AMBER
DANGER = PINK
SERIES = [PINK, CYAN, VIOLET, AMBER]

# Light / dark surface colours live in .streamlit/config.toml and dashboard/styles/theme.css (light-dark()), which
# follow the theme the browser actually shows. Python never guesses the mode: chart text colours come from Streamlit's
# Plotly theme, and the colours below read on both white and near-black.
MUTED = "#8A8A94"


# Chart roles. Accent = the entity being counted; grey = secondary or previous; warm = a problem rule.
ACCENT = PINK
ACCENT_PALE = "rgba(254, 44, 85, 0.28)"
ACCENT_SOFT = "#FF8FA5"
SECOND = CYAN
GREY = "#9A9AA3"
GREY_PALE = "rgba(154, 154, 163, 0.35)"
MONEY = SUCCESS
WARN = AMBER
DOWN = PINK
TIP = "rgba(22, 24, 35, 0.86)"  # glass tooltip surface
GRID = "rgba(128, 128, 140, 0.18)"  # 1 px horizontal gridlines; reads as the border tone in both modes

# Risk ladder: calm for low, warm only for high and critical.
RISK = {"low": "#C3C3CA", "medium": VIOLET, "high": AMBER, "critical": PINK}
PRIORITY = {"P1": PINK, "P2": AMBER, "P3": VIOLET, "P4": "#C3C3CA"}

# Sequential scales for heatmaps: pale to full accent.
SEQ = [[0.0, "rgba(254, 44, 85, 0.04)"], [0.5, "rgba(254, 44, 85, 0.45)"], [1.0, PINK]]
# Stepped ramp for heatmaps where every non-zero cell must show: zero stays faint, the first count jumps to a visible
# tint, then deepens to full pink.
SEQ_STEPS = [[0.0, "rgba(254, 44, 85, 0.04)"], [0.001, "rgba(254, 44, 85, 0.16)"], [0.35, "rgba(254, 44, 85, 0.40)"],
             [0.7, "rgba(254, 44, 85, 0.70)"], [1.0, PINK]]
SEQ_WARN = [[0.0, "rgba(255, 176, 46, 0.04)"], [0.5, "rgba(255, 176, 46, 0.45)"], [1.0, AMBER]]

