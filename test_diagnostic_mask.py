"""P-145 (owner 2026-12-15, answer B), Security's condition: BEFORE the Order Bridge abort email carries a diagnostic, real
credentialed exception strings go through the mask and no secret survives. The strings below have the shapes pg8000 and
psycopg-style drivers, Supabase's pooler, IG's API and the mail senders produce; every value is made up.
Runs without an agent."""
import pytest

import log_mask

DSN_PW, DB_USER = "S3cr3t-Pw!9", "postgres.abcdefghijklmn"
HOST = "aws-0-eu-west-2.pooler.supabase.com"
CST, XST = "9f8e7d6c5b4a39281706f5e4d3c2b1a0", "0a1b2c3d4e5f60718293a4b5c6d7e8f9"
# APIKEY and JWT are put together at run time: written whole, the secret scan (gitleaks) rejects the file.
APIKEY = "".join(f"{n % 16:x}" for n in range(40))
JWT = ".".join("eyJ" + part for part in ("hbGciOiJIUzI1NiJ9", "zdWIiOiIxMjM0NTY3ODkwIn0")) + "." + "dBjftJeZ4CVP" * 2
RESEND = "re_AbCdEf12_GhIjKlMnOpQrStUvWx"

# (error text as a driver or IG would raise it, [the secrets that must not appear in the diagnostic])
CASES = {
    "pg8000_dsn": (f"could not connect: postgresql://{DB_USER}:{DSN_PW}@{HOST}:5432/postgres", [DSN_PW, DB_USER, HOST]),
    "pg8000_fatal": ("{'S': 'FATAL', 'V': 'FATAL', 'C': '28P01', 'M': 'password authentication failed for user "
                     f"\"{DB_USER}\"', 'F': 'auth.c'}}", [DB_USER]),
    "libpq_host": (f"connection to server at \"{HOST}\" (3.8.1.2), port 5432 failed: FATAL: password authentication failed "
                   f"for user \"{DB_USER}\"", [HOST, DB_USER, "3.8.1.2"]),
    "kwargs": (f"connect() failed: user={DB_USER} password={DSN_PW} host={HOST} port=5432", [DB_USER, DSN_PW, HOST]),
    "ig_body": ('{"errorCode":"error.security.invalid-details","accountId":"ABC12","CST":"%s","X-SECURITY-TOKEN":"%s",'
                '"clientId":"123456789"}' % (CST, XST), [CST, XST, "ABC12", "123456789"]),
    "ig_headers": (f"401 Client Error for url https://api.ig.com/gateway/deal/session; headers X-IG-API-KEY: {APIKEY} "
                   f"Authorization: Bearer {JWT} CST: {CST}", [APIKEY, JWT, CST]),
    "ig_login": ("login failed identifier=alex.trader password=Hunter2! api_key=" + APIKEY, ["alex.trader", "Hunter2!", APIKEY]),
    "mail": (f"smtp auth failed YAHOO_APP_PASSWORD=abcd efgh ijkl mnop user=alex@example.com key {RESEND}",
             ["abcd efgh", "ijkl mnop", "alex@example.com", RESEND]),
    "bare_bearer": ("IG replied 401 after we sent Bearer abc123def", ["abc123def"]),
    "bare_long_token": (f"unexpected value {XST} in the reply body", [XST]),
    "identifiers": ("IG said: deal DIAAAAZZQXTEST01 on KA.D.ZZQX.DAILY.IP refused for owner holder@example.invalid",
                    ["DIAAAAZZQXTEST01", "KA.D.ZZQX.DAILY.IP", "holder@example.invalid"]),
    # Security, 2026-12-22 (P-288): shapes the first version of the mask let through.
    "quoted_password_with_brace": ("connect failed {'password': 'ab}CDEFGH12'}", ["CDEFGH12"]),
    "password_with_quote": ("connect failed password=ab'cdEFGH", ["cdEFGH"]),
    "url_password_with_slash": ("bad dsn postgresql://dbuser:pa/ss9WORD@dbhost:5432/x", ["ss9WORD", "dbuser"]),
    "basic_auth": ("401 after we sent Basic dXNlcjpodW50ZXIyMg==", ["dXNlcjpodW50ZXIyMg"]),
    "authorization_basic": ("headers Authorization: Basic dXNlcjpodW50ZXIyMg==", ["dXNlcjpodW50ZXIyMg"]),
    "cookie": ("request failed Cookie: session=s3ss10nVALUE; other=zz9Value", ["s3ss10nVALUE", "zz9Value"]),
    "api_key_is": ("IG refused: apiKey is Qx7ShortKey", ["Qx7ShortKey"]),
    "key_kv": ("config error key=Qx7ShortKey", ["Qx7ShortKey"]),
    "pass_kv": ("smtp login failed pass=Qx7Short", ["Qx7Short"]),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_no_secret_survives_the_diagnostic(name):
    text, secrets = CASES[name]
    out = log_mask.diagnostic(RuntimeError(text))
    assert out.startswith("RuntimeError: "), out
    for s in secrets:
        assert s not in out, (name, s, out)
    assert len(out) <= 200


def test_the_cause_words_a_human_needs_are_kept():
    out = log_mask.diagnostic(RuntimeError(CASES["libpq_host"][0]))
    assert "password authentication failed" in out and "port 5432" in out, out
    out = log_mask.diagnostic(TimeoutError("IG read timed out after 30 s"))
    assert out == "TimeoutError: IG read timed out after 30 s"


def test_the_cap_is_200_and_a_secret_across_the_cut_leaves_no_fragment():
    text = "x" * 160 + f" password={DSN_PW} " + "y" * 500
    out = log_mask.diagnostic(RuntimeError(text))
    assert len(out) <= 200
    assert not any(DSN_PW[:n] in out for n in (4, 5, 6)), out
    text = "z" * 180 + f" token {APIKEY}"
    out = log_mask.diagnostic(RuntimeError(text))
    assert len(out) <= 200 and APIKEY[:8] not in out, out


def test_cutting_the_input_leaves_no_part_of_a_secret():
    """Only the first MASK_INPUT_CAP characters are masked. A long token before shrinks to "<token>", which would bring
    whatever sits at the cut into the 200 characters that are sent."""
    url = " postgresql://dbuser:s3cretPASSWORD@dbhost/x"
    lead = "t" * (log_mask.MASK_INPUT_CAP - url.index("PASSWORD"))
    out = log_mask.diagnostic(RuntimeError(lead + url))
    assert out == "RuntimeError: <token> (long text cut)", out
    out = log_mask.diagnostic(RuntimeError("a-" * log_mask.MASK_INPUT_CAP))
    assert out == "RuntimeError: (long text cut)", out


def test_an_error_with_no_text_still_names_its_type():
    assert log_mask.diagnostic(KeyError()) == "KeyError"
    assert log_mask.diagnostic(None) == ""


def test_the_diagnostic_is_one_line_so_it_can_be_left_out_of_a_logged_body():
    out = log_mask.diagnostic(RuntimeError("first\nsecond\r\nthird"))
    assert out == "RuntimeError: first second third"
    body = f"Cause: x\n\n{log_mask.DIAGNOSTIC_LABEL}: {out}\ntail"
    assert log_mask.without_diagnostic(body) == "Cause: x\n\ntail"


def test_the_existing_line_mask_alone_is_not_enough():
    """Why a second mask: mask_line leaves a password and a DSN user alone (it masks trade details and email)."""
    assert DSN_PW in log_mask.mask(CASES["kwargs"][0])
