"""Exact, small production-file overlays applied only inside an isolated build checkout."""
# SPDX-License-Identifier: Apache-2.0
from contextlib import contextmanager
import hashlib
from pathlib import Path
import subprocess
import tempfile


class ProfileError(ValueError):
    pass


# Relative path: (supported upstream SHA-256 or absence, reviewed local SHA-256).
# Hash canonical Git LF text, not the checkout's OS-specific line endings.
FILES = {
    "play-services-core/src/main/java/org/microg/gms/ui/AccountVisibilityChoice.java":
        (None, "f9d9a4bc112f9eae292bc492a169897d5761b2f5c13deacd80500e7697b68957"),
    "play-services-core/src/main/kotlin/org/microg/gms/ui/AccountDetailsFragment.kt":
        ("a96034aebba42758ee3cf56b444982fd7a882dd0189c6541afa59610e7f311bf", "58e315c0e6fa43b44478b5bd0d3326c8e3987df336acbea4d2e081f0bca9b3b2"),
    "play-services-core/src/main/kotlin/org/microg/gms/ui/AccountVisibilityDialog.kt":
        (None, "d9ef75612fc2d8a13df674113cac066fcf19caaf07d68c8dde912e55bdb6df3d"),
    "play-services-core/src/main/res/values/account_visibility.xml":
        (None, "20834718459ea74db4255cd24db3ea9aadb68fdd184af472982833ebce3c8bb7"),
    "play-services-core/src/main/res/xml/preferences_account_details.xml":
        ("1ca2c09b1438f84d0236c8ecd258669d5dcca1d5ec5757a0f5f47f489af14682", "e4ca6d53fbf0f1085222ed81b666cc41fa35b75eaef9484c27ececb6e433430c"),
    "play-services-location/core/src/main/kotlin/org/microg/gms/location/manager/LocationIntentRelay.kt":
        (None, "4ba13ab512fcb999f7c1e82bb39d4c1ab2a21ea860baf04484893a95745d2ae1"),
    "play-services-location/core/src/main/kotlin/org/microg/gms/location/manager/LocationManagerService.kt":
        ("4e035ae4beb0d60d8341ef0a194260e1ba1c232ee2e52007da6a4f419e941e2d", "e783d33dea6abcfd7c5a8c9a117bfcd0e075d9bae28432b99e6ea146d22e7af2"),
}


def regular_text(root, relative):
    root = root.resolve()
    path = root / relative
    if path.resolve() != path or not path.is_relative_to(root):
        raise ProfileError(f"Redirected feature input: {relative}")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 256 * 1024:
        raise ProfileError(f"Unexpected feature input type or size: {relative}")
    return path.read_bytes().replace(b"\r\n", b"\n")


def digest(data):
    return None if data is None else hashlib.sha256(data).hexdigest()


def inputs(upstream, local):
    """Fail closed if upstream changed or the checked-out fork no longer matches the review."""
    bodies = {}
    for path, (before, after) in FILES.items():
        if digest(regular_text(upstream, path)) not in (before, after):
            raise ProfileError(f"Upstream changed {path}; review it before publishing an update.")
        data = regular_text(local, path)
        if digest(data) != after:
            raise ProfileError(f"Local review fingerprint differs for {path}; no APK was published.")
        bodies[path] = data
    return bodies, {"schema": 1, "files": {path: after for path, (_, after) in FILES.items()}}


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, stdout=subprocess.PIPE).stdout


def state(source, wanted_commit, bodies):
    """Permit exactly the seven attested source contents, no other changes, including staged edits."""
    here = Path(git(source, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    actual = git(source, "rev-parse", "HEAD").decode().strip()
    if here != source.resolve() or actual != wanted_commit:
        raise ProfileError("The isolated profile checkout changed revision.")
    for field in git(source, "status", "--porcelain=v1", "-z", "--untracked-files=all").split(b"\0"):
        if not field:
            continue
        if field[:3] not in (b" M ", b"?? ") or field[3:].decode("utf-8") not in bodies:
            raise ProfileError("Unexpected changes in the isolated build checkout; no APK was published.")
    for path, body in bodies.items():
        if regular_text(source, path) != body:
            raise ProfileError(f"Reviewed feature input no longer matches: {path}")
    return actual


@contextmanager
def checkout(pristine, commit, bodies):
    # Git objects are borrowed locally; there is no second source download. The pristine cache
    # and owner's Git index are never edited. No synthetic branch, tag, or commit is created.
    # Only performed when the upstream commit or the exact local profile changed.
    with tempfile.TemporaryDirectory(prefix="mg-src-") as temp:
        source = Path(temp).resolve() / "s"
        git(pristine, "clone", "--quiet", "--shared", "--no-checkout", "-c", "core.longpaths=true", "--",
            str(pristine.resolve()), str(source))
        git(source, "switch", "--quiet", "--detach", commit)
        for path, body in bodies.items():
            before, after = FILES[path]
            current = digest(regular_text(source, path))
            if current == after:
                continue  # Upstream already contains the exact reviewed work.
            if current != before or digest(body) != after:
                raise ProfileError(f"Wrong upstream preimage or replacement at {path}; no files published.")
            target = source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        state(source, commit, bodies)
        yield source
