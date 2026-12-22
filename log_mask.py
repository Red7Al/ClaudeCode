#!/usr/bin/env python3
# ======================================================================================================================
# File:         log_mask.py
# Created:      2026-12-07
#
# THE ONE MASK for what a GitHub Actions run writes to its log. The repository is PUBLIC, so every run log is too
# (security, P-78): IG deal ids, email addresses and trade details had been readable there since June.
#
# db_pool calls install_if_actions() when it is imported, so every job that uses the database has it. It wraps
# logging.Formatter.format, which every handler (basicConfig's included, and tracebacks) goes through.
#
# What it masks:
#   * email addresses, IG epics, IG deal ids (and WATCH- placeholders), and an instrument written before an order state
#     (PENDING, FILLED ...), wherever they appear;
#   * on a TRADE LINE (one with a deal id, BUY or SELL, an entry/stop/limit/level/size/pnl value, "@ number", a
#     pound sign, or a balance/available/equity/positions/deposit figure): every number, and the instrument written
#     beside BUY/SELL or at the start of the message.
# What it cannot do: recognise an instrument named elsewhere in a sentence, or anything written with print().
# A line that carries those must not put them in the log in the first place.
#
# Not installed outside GitHub Actions (the website and a hand run keep full logs), nor inside pytest (CI sets
# GITHUB_ACTIONS=true, and tests read what was logged).
# ======================================================================================================================

import logging
import os
import re
import sys

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# An IG epic names its instrument: XX.D.NAME[.PART].IP, wherever it appears, an IG error's URL included (P-257).
EPIC = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\.[A-Z]\.(?:[A-Za-z0-9_&-]+\.)+IP(?![A-Za-z0-9])")
DEAL = re.compile(r"\bDIA[A-Z0-9]{9,}\b|\bWATCH-[\w.^=-]+")
# The account-figure words are a backstop (P-129): the lines that logged them were changed at source.
TRADE_LINE = re.compile(r"<deal>|\b(?:BUY|SELL)\b|\b(?:entry|stop|limit|level|size|pnl)\b\s*[=:]?\s*-?\d"
                        r"|\b(?:balance|available(?:\s+funds)?|equity|positions|deposit)\b[\s=:(]*-?\d|@ ?\d|£", re.I)
_TICKER = r"(?=[A-Z0-9.^=-]*[A-Z^=.])[A-Z0-9^][A-Z0-9.^=-]{0,11}"
BEFORE_SIDE = re.compile(rf"(?<![\w.]){_TICKER}(?=\s+(?:BUY|SELL)\b)")
AFTER_SIDE = re.compile(rf"(\b(?:BUY|SELL)\s+(?:(?:STOP|LIMIT)\s+)?(?:\d+(?:\.\d+)?\s+x\s+)?){_TICKER}(?![\w])")
# An order's state written after its instrument ("keeping XYZ.L PENDING").
BEFORE_STATE = re.compile(rf"(?<![\w./]){_TICKER}(?=\s+(?:PENDING|WATCHING|FILLED|EXPIRED|CANCELLED)\b)")
AT_START = re.compile(rf"^(\s*){_TICKER}(?=:\s)")
NUMBER = re.compile(r"(?<![\w.])-?\d+(?:[.,]\d+)*(?![\w])")
# "2026-12-07 09:31:44,123 [INFO] " -- the log's own stamp is not a trade detail.
STAMP = re.compile(r"^(\d{4}-\d\d-\d\d[ T][\d:,.]+\s+(?:\[?[A-Z]+\]?\s+)?)?(.*)$", re.S)


def mask_line(line: str) -> str:
    stamp, text = STAMP.match(line).groups()
    text = EPIC.sub("<epic>", DEAL.sub("<deal>", EMAIL.sub("<email>", text)))
    text = BEFORE_STATE.sub("<instrument>", text)
    if TRADE_LINE.search(text):
        text = AT_START.sub(r"\1<instrument>", text)
        text = BEFORE_SIDE.sub("<instrument>", text)
        text = AFTER_SIDE.sub(r"\1<instrument>", text)
        text = NUMBER.sub("#", text)
    return (stamp or "") + text


def in_actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true"


def hide(value):
    """An instrument, epic or deal id on its way to a log: "<instrument>" in a GitHub Actions run, else itself."""
    return "<instrument>" if in_actions() else value


def hide_in(text, *values) -> str:
    """str(text) with each of `values` hidden -- for an error's own words, which can quote the instrument or deal id."""
    out = str(text)
    for value in sorted({str(v) for v in values if v}, key=len, reverse=True):
        out = re.sub(rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])", lambda _m: hide(value), out)
    return out


def mask(text: str) -> str:
    return "\n".join(mask_line(line) for line in text.split("\n"))


def install() -> None:
    """Mask everything any logging handler writes from here on. Safe to call twice."""
    if getattr(logging.Formatter.format, "_masks", False):
        return
    unmasked = logging.Formatter.format

    def format(self, record):
        return mask(unmasked(self, record))

    format._masks = True
    logging.Formatter.format = format


def install_if_actions() -> None:
    if in_actions() and "pytest" not in sys.modules:
        install()
