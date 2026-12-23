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
#     beside BUY/SELL or at the start of the message;
#   * in the yfinance library's OWN lines (logger "yfinance"), the symbol wherever that library writes one: "$X:",
#     "symbol: X", "['X', 'Y']:", "ticker 'X'", a leading "X:" and a chart or quoteSummary URL (P-308). The reason
#     Yahoo gave is kept. A symbol written some other way is not recognised.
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


# The yfinance library names its symbol in these forms (read from run logs and yfinance 1.5.2's source, 2026-12-22).
_YF_SYMBOL = r"[\w^.=&-]+"
YAHOO_SHAPES = (
    (re.compile(rf"\${_YF_SYMBOL}(?=:)"), "<instrument>"),                         # $X: possibly delisted
    (re.compile(rf"(\bsymbols?(?:: |=)){_YF_SYMBOL}"), r"\1<instrument>"),          # ... for symbol: X
    (re.compile(r"\[(?:'[^']*'(?:, )?)+\](?=:)"), "['<instrument>']"),             # ['X', 'Y']: (failed download)
    (re.compile(r"(\bticker ')[^']+(?=')"), r"\1<instrument>"),                     # Failed to get ticker 'X'
    (re.compile(rf"(/(?:quoteSummary|chart|timeseries|quote)/){_YF_SYMBOL}"), r"\1<instrument>"),
    # "X: ..." at the start: capitals, digits and ^ . = & - only, so "YFRateLimitError:" and "1d:" stay.
    (re.compile(r"^(?=[^:\s]*[A-Z^=.])[A-Z0-9^][A-Z0-9^.=&-]*(?=: )", re.M), "<instrument>"),
)


def mask_yahoo(message: str) -> str:
    """A yfinance library message with its symbols hidden."""
    for shape, replacement in YAHOO_SHAPES:
        message = shape.sub(replacement, message)
    return message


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


# ---- an error's words for the account holder's email BODY only (P-145, owner 2026-12-15 "B") --------------------------
# Never a subject, never a log line. Masked on the WHOLE text, then cut, so a secret cannot survive as a fragment.
DIAGNOSTIC_CAP = 200
MASK_INPUT_CAP = 1000     # the patterns slow down with the square of the length; this runs before the abort is logged
DIAGNOSTIC_LABEL = "Diagnostic (masked, at most 200 characters)"
# After one of these keys the REST OF THE LINE goes: a password may hold quotes, braces or spaces.
_SECRET_KV = re.compile(r"(?i)((?<![A-Za-z0-9])(?:[\w-]*(?:password|passwd|pwd|secret|api[_-]?key|cookie)[\w-]*|pass|key)"
                        r"(?![A-Za-z0-9])['\"]?(?:\s*[:=]|\s+is\b)\s*).+")
_TOKEN_KV = re.compile(r"(?i)(?<![\w-])([\w-]*(?:token|authorization|cst|identifier|username|user|account[_-]?id"
                       r"|client[_-]?id|session[_-]?id|session|host|dbname)[\w-]*)(['\"]?\s*[:=]\s*['\"]?)[^\s'\",;}]+")
_URL_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s'\"]*@")       # a password may hold "/"
_URL_HOST = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^\s/:?#]+")
_AUTH_SCHEME = re.compile(r"(?i)\b(Bearer\s+|Basic\s+(?=[A-Za-z0-9+/_-]{8}))[A-Za-z0-9+/=._~-]+")
_FOR_USER = re.compile(r"(?i)\b(for user\s+)(\"[^\"]*\"|'[^']*'|\S+)")
_HOSTNAME = re.compile(r"(?i)\b(?:[a-z0-9-]+\.)+(?:supabase\.(?:com|co)|ig\.com|resend\.com|yahoo\.com)\b")
_IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_LONG_TOKEN = re.compile(r"(?<![\w.-])(?:[A-Za-z0-9_-]{32,}|[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
                         r"|re_[A-Za-z0-9_]{12,})(?![\w-])")


def diagnostic(exc, cap: int = DIAGNOSTIC_CAP) -> str:
    """"<ExceptionType>: <its words>" on one line, with credentials, cookies, hosts, user names, tokens, emails, deal ids
    and epics masked, cut to `cap` characters AFTER masking. "" for None."""
    if exc is None:
        return ""
    text = str(exc)
    if len(text) > MASK_INPUT_CAP:
        # Whole words only: a secret cut in two (a URL before its "@") is not recognised and its first half would stay.
        head = text[:MASK_INPUT_CAP]
        text = head[:max(head.rfind(space) for space in " \t\r\n") + 1] + "(long text cut)"
    for rx, repl in ((_URL_USERINFO, r"\1<credentials>@"), (_URL_HOST, r"\1<host>"), (_AUTH_SCHEME, r"\1<token>"),
                     (_SECRET_KV, r"\1<secret>"), (_TOKEN_KV, r"\1\2<secret>"), (_FOR_USER, r"\1<user>"),
                     (_HOSTNAME, "<host>"), (_IPV4, "<ip>"), (_LONG_TOKEN, "<token>"), (EPIC, "<epic>"),
                     (DEAL, "<deal>"), (EMAIL, "<email>")):
        text = rx.sub(repl, text)
    text, name = " ".join(text.split()), type(exc).__name__
    return (f"{name}: {text}" if text else name)[:cap]


def without_diagnostic(body: str) -> str:
    """An email body on its way to a log: the diagnostic line is left out (P-145: never in a log, private ones too)."""
    return "\n".join(line for line in body.split("\n") if not line.startswith(DIAGNOSTIC_LABEL))


def install() -> None:
    """Mask everything any logging handler writes from here on. Safe to call twice."""
    if getattr(logging.Formatter.format, "_masks", False):
        return
    unmasked = logging.Formatter.format

    def format(self, record):
        out = unmasked(self, record)
        if record.name == "yfinance" or record.name.startswith("yfinance."):
            message = record.getMessage()
            out = out.replace(message, mask_yahoo(message))
        return mask(out)

    format._masks = True
    logging.Formatter.format = format


def install_if_actions() -> None:
    if in_actions() and "pytest" not in sys.modules:
        install()
