"""Test-specialist additions for P-257 / P-308 (2026-12-22): the edges of the epic mask, and the mask as a job installs it.
Every epic is CONSTRUCTED in IG's form."""
import os
import subprocess
import sys

import pytest

import log_mask


@pytest.mark.parametrize("line, expected", [
    ("cached KA.D.ZZZ_A.DAILY.IP today", "cached <epic> today"),            # an underscore in the name
    ("cached KA.C.ZZZ.DAILY.IP today", "cached <epic> today"),              # a market letter other than D
    ("(KA.D.ZZZ.DAILY.IP, KA.D.ZZZ.CASH.IP)", "(<epic>, <epic>)"),          # two on a line, each on its own
    ("XKA.D.ZZZ.DAILY.IP", "XKA.D.ZZZ.DAILY.IP"),                           # starts inside a longer word
    ("KA.D.ZZZ.DAILY.IPX", "KA.D.ZZZ.DAILY.IPX"),                           # ends inside a longer word
])
def test_the_edges_of_an_epic(line, expected):
    assert log_mask.mask_line(line) == expected


@pytest.mark.parametrize("flag, shown", [("true", False), ("", True)])
def test_a_real_job_process_masks_an_epic_in_the_message_and_the_traceback(flag, shown):
    """Outside pytest, through install_if_actions and a real handler: the message, and an error's own words in a traceback."""
    code = ("import logging, log_mask; log_mask.install_if_actions(); logging.basicConfig(format='%(levelname)s %(message)s')\n"
            "try: raise RuntimeError('refused KA.D.ZZZ.DAILY.IP')\n"
            "except RuntimeError: logging.exception('fetch of KA.D.ZZZ.DAILY.IP failed')\n")
    done = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.abspath(log_mask.__file__)),
                          env={**os.environ, "GITHUB_ACTIONS": flag}, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert ("KA.D.ZZZ" in done.stderr) is shown and ("<epic>" in done.stderr) is not shown, done.stderr
    assert "RuntimeError" in done.stderr
