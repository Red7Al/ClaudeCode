"""P-160 independent re-review mutants (test specialist 2026-12-17, on 150d4ab): gaps not in mutants/email_record.py.
Run: ./.venv/Scripts/python.exe mutation_check.py mutants/email_record_rereview.py  -- 18 of 18 killed on 150d4ab."""
T = ["test_email_record.py", "test_email_record_specialist.py", "test_email_claim_release.py",
     "test_system_alert_email.py", "test_alerts_are_emailed.py", "test_cron_watch.py",
     "test_email_record_rereview.py"]


def m(id_, file, find, replace, tests=None):
    return {"id": id_, "file": file, "find": find, "replace": replace, "tests": tests or T}


MUTANTS = [
    m('x_ordinary_off_by_one', 'notify.py', 'if len(used) >= limit:', 'if len(used) > limit:'),
    m('x_bucket_cap_off_by_one', 'notify.py', 'for e in used) >= cap:', 'for e in used) > cap:'),
    m('x_no_sender_not_recorded', 'notify.py',
      'return withheld("no-sender", "alert not emailed -- no email sender configured")',
      'return False'),
    m('x_refused_alert_not_recorded', 'notify.py',
      'return withheld("refused", "alert not emailed -- live access refused")', 'return False'),
    m('x_outage_flag_not_cleared', 'notify.py', '        _ALERTED_NO_DB.discard((key, entry))\n', ''),
    m('x_cause_not_truncated', 'trade_email.py', '"cause": str(cause)[:1000]', '"cause": str(cause)'),
    m('x_trade_no_rcpt_not_recorded', 'trade_email.py',
      '            record_email("trade", subject, recipients, "refused", "no recipients")\n', ''),
    m('x_trade_raise_not_recorded', 'trade_email.py',
      '        record_email("trade", subject, recipients, "failed", f"{type(e).__name__}: {e}")\n', ''),
    m('x_failed_logged_as_info', 'trade_email.py',
      '(log.info if outcome == "sent" else log.warning)', 'log.info'),
    m('x_pwd_kind_lost', 'hvf_web/web_users.py', 'recipients=[email], kind="password_changed")',
      'recipients=[email])'),
    m('x_reset_kind_lost', 'hvf_web/web_users.py', 'recipients=[email], kind="reset_code")', 'recipients=[email])'),
    m('x_scanner_kind_lost', 'run_scanner_report_email.py', 'recipients=[email], kind="scanner_report")',
      'recipients=[email])'),
    m('x_dq_kind_lost', 'run_data_quality_audit.py', 'text="\\n".join(lines), kind="data_quality")',
      'text="\\n".join(lines))'),
    m('x_bounce_kind_lost', 'bounce_monitor.py', 'send_simple_email(subject, text, kind="bounce")',
      'send_simple_email(subject, text)'),
    m('x_subject_boundary', 'run_cron_watch.py', 'if len(text) <= 200:', 'if len(text) < 200:'),
    m('x_owner_fallback_empty', 'trade_email.py', '        return ["eahind@yahoo.co.uk"]', '        return []'),
    m('x_job_name_fixed', 'trade_email.py', 'job = os.environ.get("GITHUB_WORKFLOW") or "website"', 'job = "website"'),
    m('x_ref_constant', 'trade_email.py', 'ref = secrets.token_hex(4)', 'ref = "00000000"'),
]
