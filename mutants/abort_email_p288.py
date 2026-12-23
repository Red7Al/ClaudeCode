"""Mutants for the ABORTED Order Bridge pass email (P-288; P-143, P-144, P-145; reliability and security, 2026-12-22).
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/abort_email_p288.py"""
T = ["test_bridge_accounting.py", "test_diagnostic_mask.py", "test_order_bridge_positions_fail_closed.py",
     "test_bridge_abort_specialist.py"]
OB, LM = "hvf_web/order_bridge.py", "log_mask.py"


def m(id_, file, find, replace):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": T}


MUTANTS = [
    # ---- what is sent ----
    m("own_bucket_lost", OB, 'bucket="bridge_abort_emails", cap=3,', 'bucket="alert_emails", cap=3,'),
    m("cap_dropped", OB, 'bucket="bridge_abort_emails", cap=3,', 'bucket="bridge_abort_emails",'),
    m("not_reserved", OB, "cap=3, reserved=True,", "cap=3,"),
    m("not_retried_kind", OB, 'kind="order_not_placed", recipients', "recipients"),
    m("not_to_holder", OB, "recipients=recipients):", "recipients=None):"),
    m("ready_setups_listed", OB, 'if (r.get("_sig") or {}).get("trig_date")]', "if r]"),
    m("ready_count_dropped", OB, "if len(cands) > len(trig):", "if False:"),
    m("no_set_hash", OB, "subject = subject[:200 - len(tag)] + tag", "subject = subject[:200]"),
    m("hash_ignores_direction", OB, "f\"{s['ticker']}|{s.get('direction')}\"", "s['ticker']"),
    m("hash_cut_off", OB, "subject = subject[:200 - len(tag)] + tag", "subject = (subject + tag)[:200]"),
    m("pause_class_lost", OB, 'cls = "IG logins paused"', "pass"),
    m("sqlstate_lost", OB, "self.sqlstate = code if", "self.sqlstate = None if"),
    m("withheld_silent", OB, 'log.error(f"bridge: the ABORTED-pass email was not sent', 'log.debug(f"bridge: the ABORTED-pass email was not sent'),
    m("unexpected_error_escapes", OB, "    except Exception as exc:\n        return {", "    except IdentityUnresolved as exc:\n        return {"),
    m("report_cause_dropped", OB, 'no pass without it", report_error)', 'no pass without it")'),
    # ---- what must stay out of the log and the subject ----
    m("error_text_in_message", OB, 'f"{message} [{self.cause_type}]"', 'f"{message} [{self.cause_type}: {cause}]"'),
    m("diagnostic_without_holder", OB, "if recipients else\n", "if True else\n"),
    m("diagnostic_logged", OB, 'log.error(f"bridge: ABORTED before placing any order - {label}")',
      'log.error(f"bridge: ABORTED before placing any order - {label} {exc.diagnostic}")'),
    m("snapshot_text_logged", OB, "store unavailable ({type(e).__name__}); trying", "store unavailable ({e}); trying"),
    m("report_text_logged", OB, 'triggers unavailable ({type(e).__name__})")', 'triggers unavailable ({e})")'),
    m("email_error_text_logged", OB, "email failed ({type(e).__name__})", "email failed ({type(e).__name__}: {e})"),
    m("withheld_body_prints_diagnostic", "notify.py", "{log_mask.without_diagnostic(text)}", "{text}"),
    # ---- the mask ----
    m("mask_input_unbounded", LM, "if len(text) > MASK_INPUT_CAP:", "if False:"),
    m("mask_cut_splits_a_word", LM, 'text = head[:max(head.rfind(space) for space in " \\t\\r\\n") + 1] + "(long text cut)"',
      'text = head + "(long text cut)"'),
    m("sent_to_ig_overclaimed", OB, "was sent to IG this pass.", "was sent to IG."),
    m("mask_uncapped", LM, "[:cap]\n\n\ndef without", "\n\n\ndef without"),
    m("mask_multiline", LM, 'text, name = " ".join(text.split()), type', "text, name = text, type"),
    m("mask_no_userinfo", LM, '(_URL_USERINFO, r"\\1<credentials>@"), ', ""),
    m("mask_no_auth_scheme", LM, '(_AUTH_SCHEME, r"\\1<token>"),', ""),
    m("mask_no_secret_kv", LM, '(_SECRET_KV, r"\\1<secret>"), ', ""),
    m("mask_no_token_kv", LM, '(_TOKEN_KV, r"\\1\\2<secret>"), ', ""),
    m("mask_no_for_user", LM, '(_FOR_USER, r"\\1<user>"),', ""),
    m("mask_no_hostname", LM, '(_HOSTNAME, "<host>"), ', ""),
    m("mask_no_long_token", LM, '(_LONG_TOKEN, "<token>"), ', ""),
    m("mask_no_epic", LM, '(EPIC, "<epic>"),\n                     (DEAL', "(DEAL"),
    m("mask_no_email", LM, '(DEAL, "<deal>"), (EMAIL, "<email>")', '(DEAL, "<deal>")'),
]
