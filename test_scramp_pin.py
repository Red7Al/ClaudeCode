"""scramp 1.5.0 (PyPI 2026-10-25 17:43Z) dropped make_channel_binding, which pg8000 1.31.5 calls on login: every GitHub
job failed to connect to the database from Sunday 18:30 (100+ failures). The cause underneath: requirements.txt held
only minimums, so every job installed whatever was newest that minute. Now every package -- direct and indirect --
is pinned in constraints.txt, which requirements.txt applies, and every direct pip install applies it too."""
import glob
import re


def _pins():
    return {l.split("==")[0].lower().replace("_", "-"): l.split("==")[1].strip()
            for l in open("constraints.txt", encoding="utf-8") if "==" in l and not l.startswith("#")}


def test_requirements_apply_the_constraints():
    req = open("requirements.txt", encoding="utf-8").read()
    assert re.search(r"^-c constraints\.txt", req, re.M)
    assert re.search(r"^scramp[^\n#]*<1\.5", req, re.M)


def test_every_requirement_and_the_login_library_are_pinned_exactly():
    pins = _pins()
    names = [re.split(r"[<>=~ ;#\[]", l.strip())[0].lower().replace("_", "-")
             for l in open("requirements.txt", encoding="utf-8") if l.strip() and not l.lstrip().startswith(("#", "-"))]
    assert names and not [n for n in names if n not in pins]
    assert pins["scramp"] == "1.4.18" and pins["pg8000"] == "1.31.5"


def test_every_direct_pip_install_applies_the_constraints():
    bad = []
    for path in glob.glob(".github/workflows/*.yml"):
        for line in open(path, encoding="utf-8"):
            m = re.search(r"pip install (.*)", line)
            if m and "-r requirements" not in m.group(1) and "--upgrade pip" not in m.group(1) \
                    and "-c constraints.txt" not in m.group(1):
                bad.append(f"{path}: {line.strip()}")
    assert not bad, bad


# ---- P-187 (2026-12-18): the test tools CI installs were not pinned ----------------------------------------------------
# requirements-dev.txt said pytest>=8.0,<10 and constraints.txt had no pytest line, so push CI run 50055153936 took
# pytest 9.2.0 while the shared venv had 9.1.1, and a pytest release broke two tests. The two tests above read
# requirements.txt only, so they could not see it. Now every requirements*.txt file is read, and every package those
# requirements pull in (as installed here, markers applied) must be pinned too.

def _norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_lines(path):
    lines = (re.sub(r"\s+#.*", "", l).strip() for l in open(path, encoding="utf-8"))
    return [l for l in lines if l and not l.startswith(("#", "-"))]


def _requirement_files():
    files = sorted(glob.glob("requirements*.txt"))
    assert "requirements.txt" in files and "requirements-dev.txt" in files, files
    return files


def test_every_requirements_file_applies_the_constraints():
    """A requirements file reaches constraints.txt directly (-c) or through requirements.txt (-r), which applies it."""
    bad = [f for f in _requirement_files()
           if not re.search(r"^-c constraints\.txt|^-r requirements\.txt", open(f, encoding="utf-8").read(), re.M)]
    assert not bad, f"these install without constraints.txt: {bad}"


def test_every_package_in_every_requirements_file_is_pinned_exactly():
    pins = {_norm(k): v for k, v in _pins().items()}
    unpinned = [f"{f}: {l}" for f in _requirement_files() for l in _requirement_lines(f)
                if _norm(re.split(r"[<>=~!; #\[]", l)[0]) not in pins]
    assert not unpinned, f"not pinned exactly in constraints.txt: {unpinned}"
    assert pins["pytest"] and pins["pre-commit"]


def _walk(pins):
    """(followed, unpinned, not installed): Requires-Dist from each requirement through the installed packages, markers
    evaluated here."""
    from importlib import metadata
    from packaging.requirements import Requirement
    todo = [Requirement(l).name for f in _requirement_files() for l in _requirement_lines(f)]
    seen, unpinned, missing = set(), [], []
    while todo:
        name = _norm(todo.pop())
        if name in seen:
            continue
        seen.add(name)
        if name not in pins:
            unpinned.append(name)
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            missing.append(name)
            continue
        for spec in dist.requires or []:
            req = Requirement(spec)
            if req.marker is None or req.marker.evaluate({"extra": ""}):
                todo.append(req.name)
    return seen, sorted(unpinned), sorted(missing)


def test_every_installed_dependency_of_a_requirement_is_pinned():
    """So a new indirect dependency -- pluggy, iniconfig, virtualenv -- fails here instead of floating. A requirement
    not installed in this environment cannot be followed and is listed, not failed: CI installs requirements-dev.txt,
    so it follows all of them there."""
    seen, unpinned, missing = _walk({_norm(k): v for k, v in _pins().items()})
    assert len(seen) > 20, f"followed only {sorted(seen)}: the walk is not reading the installed metadata"
    assert not unpinned, f"installed as a dependency of a requirement but not pinned in constraints.txt: " \
                         f"{unpinned} (not installed here, not followed: {missing})"


def test_the_walk_reports_an_unpinned_indirect_dependency():
    """The walk's own failing step: pluggy is no requirements file's line, only pytest's dependency."""
    pins = {_norm(k): v for k, v in _pins().items()}
    del pins["pluggy"]
    assert _walk(pins)[1] == ["pluggy"]
