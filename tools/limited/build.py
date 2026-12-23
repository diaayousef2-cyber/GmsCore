#!/usr/bin/env python3
"""Build and verify microG Limited Services as an ordinary user-installed application."""
# SPDX-License-Identifier: Apache-2.0
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import feature_profile


PACKAGE = "org.microg.gms"
DEVICE_API = 31  # Android 12
MODULE = "play-services-core"
UPSTREAM = "https://github.com/microg/GmsCore.git"
ROOT = Path(__file__).resolve().parents[2]
ACCOUNT_XML = Path(MODULE) / "src/main/res/xml/preferences_accounts.xml"
LOGIN = "org.microg.gms.auth.login.LoginActivity"
# Reviewed upstream and fork XML, respectively. Normalize checkout CRLF to Git's LF.
ACCOUNT_ORIGINAL = "2ae9ef4106f697200515cfbbb56603f57306f3f5400556acad8884428678f12a"
ACCOUNT_FIXED = "981cb461610ef4d858b8daca8c8d72ed8696f71e4f7e892d8fd6c0b9bdaab2e5"
ACCOUNT_CHANGE = "98d936832a7058a37f885d11964c59249e29c367"
VERIFIED_MARKER = "MICROG_VERIFIED_LOCAL_SHA256="


class Error(Exception):
    pass


def cmd(argv, cwd=None, env=None, capture=True):
    result = subprocess.run(argv, cwd=cwd, env=env, check=True,
                            stdout=subprocess.PIPE if capture else None,
                            text=True, encoding="utf-8", errors="replace")
    return result.stdout.strip() if capture else None


def sdk_versions(source):
    config = (source / "build.gradle").read_text(encoding="utf-8")
    def exactly_one(pattern, label):
        matches = re.findall(pattern, config, re.MULTILINE)
        if len(matches) != 1:
            raise Error(f"Unrecognized upstream {label} declaration; review this helper.")
        return matches[0]
    api = exactly_one(r"^\s*ext\.androidCompileSdk\s*=\s*(\d+)\s*$", "compile SDK")
    tools = exactly_one(r"""^\s*ext\.androidBuildVersionTools\s*=\s*["'](\d+\.\d+\.\d+)["']\s*$""",
                        "build-tools")
    return api, tools


def choose_task(task_output):
    # Never fall back to an aggregate, system, HMS, or release task.
    candidates = {"assembleMapboxUserDebug", "assembleUserMapboxDebug"}
    names = set(re.findall(r"^(assemble\w+)(?:\s+-[^\n]*)?$", task_output, re.MULTILINE))
    found = candidates & names
    if len(found) != 1:
        raise Error(f"Expected one Mapbox + user + debug task in :{MODULE}; found {sorted(found)}.")
    return found.pop()


def gradle(source, args, env, capture):
    # Fixed batch file and fixed task names, never a user-provided shell expression.
    wrapper = ".\\gradlew.bat" if os.name == "nt" else "./gradlew"
    # KGP normally puts compiler session markers at .kotlin/sessions in the tracked root.
    # Redirect its documented project store, rather than exempting arbitrary .kotlin files
    # from the pre-/post-build provenance check. Apply this to discovery as well as assembly.
    kotlin_state = (Path(source).resolve() / "build" / "kotlin-project-state").as_posix()
    return cmd([wrapper, "--console=plain", f"-Pkotlin.project.persistent.dir={kotlin_state}", *args],
               cwd=source, env=env, capture=capture)


def built_apk(build_dir, task):
    variant = task.removeprefix("assemble")
    variant = variant[:1].lower() + variant[1:]
    output = (build_dir / "outputs" / "apk").resolve()
    matches = []
    for path in output.rglob("output-metadata.json"):
        meta = json.loads(path.read_text(encoding="utf-8"))
        if meta.get("variantName") != variant:
            continue
        elements = meta.get("elements", [])
        if (meta.get("applicationId") != PACKAGE or meta.get("artifactType", {}).get("type") != "APK"
                or len(elements) != 1 or elements[0].get("filters") or elements[0].get("type") != "SINGLE"):
            raise Error("Unexpected package or split output for the requested preview variant.")
        el = elements[0]
        name = el.get("outputFile", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.apk", name):
            raise Error("Unexpected APK filename in Gradle metadata.")
        apk = (path.parent / name).resolve()
        if not apk.is_relative_to(output) or not apk.is_file():
            raise Error("APK missing or outside Gradle output directory.")
        matches.append((apk, (str(el["versionCode"]), el["versionName"])))
    if len(matches) != 1:
        raise Error(f"Expected one {variant} output-metadata.json, found {len(matches)}.")
    return matches[0]


def manifest_info(text):
    package = re.findall(r"^package: (.*)$", text, re.MULTILINE)
    if len(package) != 1:
        raise Error("Missing or ambiguous APK package metadata.")
    attrs = dict(re.findall(r"(\w+)='([^']*)'", package[0]))
    if attrs.get("name") != PACKAGE:
        raise Error(f"Expected {PACKAGE}, got {attrs.get('name')!r}.")
    # AAPT2 renamed sdkVersion to minSdkVersion (AOSP d228691c8c4e).
    # Either spelling is valid, never two declarations, even if they agree.
    levels = {}
    for line in text.splitlines():
        name = re.match(r"^(sdkVersion|minSdkVersion|targetSdkVersion|maxSdkVersion)\b", line)
        if not name:
            continue
        field = name[1] if name[1] != "sdkVersion" else "minSdkVersion"
        value = re.fullmatch(r":'([0-9]+)'", line[name.end():])
        if not value:
            raise Error(f"Invalid aapt2 SDK declaration: {line[:100]!r}; expected a numeric API level.")
        if field in levels:
            raise Error(f"Duplicate aapt2 {field} declaration; refusing ambiguous metadata.")
        levels[field] = int(value[1])
    for field in ("minSdkVersion", "targetSdkVersion"):
        if field not in levels:
            raise Error(f"Missing aapt2 {field}; recognized SDK fields: {', '.join(levels) or 'none'}.")
    minimum, target = levels["minSdkVersion"], levels["targetSdkVersion"]
    if not 1 <= minimum <= DEVICE_API or target < minimum:
        raise Error(f"Incompatible APK: minSdk={minimum}, targetSdk={target}; need Android 12.")
    if "maxSdkVersion" in levels and levels["maxSdkVersion"] < DEVICE_API:
        raise Error(f"Incompatible maxSdkVersion: {levels['maxSdkVersion']}; need Android 12.")
    if not attrs.get("versionName") or not attrs.get("versionCode", "").isdigit():
        raise Error("Missing or invalid APK version metadata.")
    return {"package": PACKAGE, "minSdk": minimum, "targetSdk": target,
            "versionName": attrs["versionName"], "versionCode": int(attrs["versionCode"])}


def signer_digest(text, expected):
    signers = re.findall(r"^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})$", text, re.MULTILINE)
    if len(signers) != 1:
        raise Error("Expected exactly one APK signing certificate.")
    actual = signers[0].lower()
    if expected is not None and (not re.fullmatch(r"[a-fA-F0-9]{64}", expected) or actual != expected.lower()):
        raise Error("Signing certificate does not match the supplied SHA-256 pin.")
    return actual


def sha256(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def verify(apk, tools_dir, expected):
    aapt = tools_dir / ("aapt2.exe" if os.name == "nt" else "aapt2")
    jar = tools_dir / "lib" / "apksigner.jar"
    if not aapt.is_file() or not jar.is_file():
        raise Error(f"Missing aapt2 or apksigner.jar under Android SDK Build Tools: {tools_dir}")
    home = os.environ.get("JAVA_HOME")
    java = str(Path(home) / "bin" / ("java.exe" if os.name == "nt" else "java")) if home else "java"
    # A zero status from the official verifier is mandatory, not just a printed digest.
    report = cmd([java, "-jar", str(jar), "verify", "--verbose", "--print-certs", str(apk)])
    signer = signer_digest(report, expected)
    info = manifest_info(cmd([str(aapt), "dump", "badging", str(apk)]))
    return {**info, "apkSha256": sha256(apk), "signerSha256": signer}


def git_state(source):
    if Path(cmd(["git", "rev-parse", "--show-toplevel"], cwd=source)).resolve() != source:
        raise Error("--source must be the root of the GmsCore checkout.")
    if cmd(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=source):
        raise Error("Source checkout is not clean. Use a clean clone/worktree; no files were reset.")
    return cmd(["git", "rev-parse", "HEAD"], cwd=source)


def revision(ref):
    if ref == "master":
        return "refs/remotes/origin/master"
    if re.fullmatch(r"v\d+(?:\.\d+){3}", ref):
        return "refs/tags/" + ref
    if re.fullmatch(r"[0-9a-fA-F]{40}", ref):
        return ref
    raise Error("Choose master, an upstream vX.Y.Z.N tag, or a full 40-character commit SHA.")


def upstream_source(source, ref):
    spec = revision(ref)
    if source.resolve() != source:
        raise Error(f"Refusing redirected upstream checkout cache: {source}")
    source.parent.mkdir(parents=True, exist_ok=True)
    if not source.exists():
        cmd(["git", "clone", "-c", "core.longpaths=true", UPSTREAM, str(source)], capture=False)
    initial = git_state(source)
    if cmd(["git", "remote", "get-url", "origin"], cwd=source) != UPSTREAM:
        raise Error(f"Not the expected upstream clone: {source}. It was not changed.")
    refs = ["refs/heads/master:refs/remotes/origin/master"]
    if spec.startswith("refs/tags/"):
        # Require the requested tag on origin today, not a stale/local-only tag.
        refs.append(f"{spec}:{spec}")
    cmd(["git", "fetch", "--tags", "origin", *refs], cwd=source)
    commit = cmd(["git", "rev-parse", "--verify", spec + "^{commit}"], cwd=source)
    for sha in (initial, commit):
        cmd(["git", "merge-base", "--is-ancestor", sha, "refs/remotes/origin/master"], cwd=source)
    # Never reset, force checkout, or operate on the user's main worktree.
    cmd(["git", "switch", "--no-overwrite-ignore", "--detach", commit], cwd=source)
    return source


def upstream_build(args):
    work = ROOT / "build"
    args.source = upstream_source(work / "limited-upstream", args.ref)
    args.output = args.output or work / "limited-preview"
    build(args)


def android_sdk(source, configured):
    api, version = sdk_versions(source)
    sdk = configured or os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if not sdk:
        raise Error("Set ANDROID_HOME or pass --sdk.")
    sdk = Path(sdk).resolve()
    tools = sdk / "build-tools" / version
    if not (sdk / "platforms" / f"android-{api}" / "android.jar").is_file() or not (tools / "lib/apksigner.jar").is_file():
        raise Error(f'Missing Android SDK packages. Install "platforms;android-{api}" and "build-tools;{version}" under {sdk}.')
    return sdk, tools


def build(args, account_overlay=None, show_result=True, reviewed=None):
    source = args.source.resolve()
    def checked_state():
        return git_state(source) if reviewed is None else feature_profile.state(source, *reviewed)
    commit = checked_state()
    tag = cmd(["git", "describe", "--tags", "--abbrev=0", "--match=v[0-9]*"], cwd=source)
    sdk, tools = android_sdk(source, args.sdk)
    version = tools.name
    env = dict(os.environ, ANDROID_HOME=str(sdk), ANDROID_SDK_ROOT=str(sdk),
               GRADLE_MICROG_VERSION_WITHOUT_GIT="0")
    env.pop("MICROG_LIMITED_ACCOUNT_RES", None)
    task = choose_task(gradle(source, [f":{MODULE}:tasks", "--all"], env, True))
    print(f"Building {commit} with :{MODULE}:{task}", flush=True)
    output = (args.output or source / "build/limited-preview").resolve()
    output.mkdir(parents=True, exist_ok=True)
    # Fresh app-module build directory: never mistake an APK left by a previous
    # checkout/task for this result. Other modules and Gradle's task cache are reused.
    with tempfile.TemporaryDirectory(prefix="mg-app-") as work, tempfile.TemporaryDirectory(dir=output) as temp:
        build_dir = Path(work) / "core"
        env["MICROG_LIMITED_BUILD_DIR"] = str(build_dir)
        if account_overlay is not None:
            res = Path(work) / "account-res"
            (res / "xml").mkdir(parents=True)
            (res / "xml/preferences_accounts.xml").write_bytes(account_overlay)
            env["MICROG_LIMITED_ACCOUNT_RES"] = str(res)
        init = Path(__file__).resolve().with_name("app-output.init.gradle")
        gradle(source, ["--init-script", str(init), f":{MODULE}:{task}"], env, False)
        apk, gradle_version = built_apk(build_dir, task)
        # Validate a private snapshot of the exact bytes to be published. Update receipt last.
        staged = Path(temp) / "org.microg.gms-user-debug.apk"
        shutil.copyfile(apk, staged)
        receipt = verify(staged, tools, args.expected_cert_sha256)
        if (str(receipt["versionCode"]), receipt["versionName"]) != gradle_version:
            raise Error("Compiled APK version differs from Gradle output metadata.")
        if checked_state() != commit:
            raise Error("The source checkout changed while building.")
        receipt.update({"sourceCommit": commit, "baseTag": tag, "gradleTask": f":{MODULE}:{task}",
                        "buildTools": version, "buildType": "debug", "artifact": staged.name})
        info = Path(temp) / "build-info.json"
        info.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        os.replace(staged, output / staged.name)
        os.replace(info, output / info.name)
    if show_result:
        print(f"Verified {output / staged.name}\n{json.dumps(receipt, indent=2)}")
    return receipt


def account_inputs(source):
    """Recognize the reviewed account route, not arbitrary similar-looking XML."""
    module = source / MODULE
    if list(module.glob("src/*/res/xml*/preferences_accounts.xml")) != [source / ACCOUNT_XML]:
        raise Error("Account settings resource was moved, removed or overridden. Review upstream first.")
    manifest = ET.parse(module / "src/main/AndroidManifest.xml")
    attr = "{http://schemas.android.com/apk/res/android}name"
    gradle_text = (module / "build.gradle").read_text(encoding="utf-8")
    user = re.findall(r'(?m)^\s*"user"\s*\{([^{}]*)\}', gradle_text)
    if (sum(a.get(attr) == LOGIN for a in manifest.findall("./application/activity")) != 1
            or len(user) != 1 or user[0].count(f'applicationId = "{PACKAGE}"') != 1
            or user[0].count(f'resValue "string", "package_id", "{PACKAGE}"') != 1):
        raise Error("Upstream LoginActivity or the user flavor package resource changed. Review upstream first.")
    xml = (source / ACCOUNT_XML).read_bytes().replace(b"\r\n", b"\n")
    digest = hashlib.sha256(xml).hexdigest()
    if digest == ACCOUNT_FIXED:
        overlay = None
    elif digest == ACCOUNT_ORIGINAL:
        old = b'android:targetPackage="com.google.android.gms"'
        overlay = xml.replace(old, b'android:targetPackage="@string/package_id"')
        if xml.count(old) != 1 or hashlib.sha256(overlay).hexdigest() != ACCOUNT_FIXED:
            raise Error("Cannot apply the exact reviewed account-screen change.")
    else:
        raise Error(f"Unreviewed account-screen XML ({digest}); no overlay or APK was published.")
    return overlay, {"path": ACCOUNT_XML.as_posix(), "upstreamXmlSha256": digest,
                     "effectiveXmlSha256": ACCOUNT_FIXED, "reviewedFixCommit": ACCOUNT_CHANGE,
                     "mode": "user-resource-overlay" if overlay is not None else "already-upstream"}


def no_local_overrides(source):
    # Git's "clean" status ignores these upstream-supported customization hooks.
    # Only inspect their existence; never read local keys or credentials.
    if (source / "local.properties").exists() or any(
            (source / path).with_name("user.gradle").exists()
            for path in cmd(["git", "ls-files", "--", "*build.gradle", "*build.gradle.kts"], cwd=source).splitlines()):
        raise Error("The dedicated upstream cache contains local Gradle overrides. Move them aside; "
                    "the updater will not build unrecorded source or signing changes.")


def verify_account_route(xml_tree, resource_table):
    # Check the compiled output, not just the source: a higher-priority Android
    # resource or an upstream variant-layout change must not quietly defeat the fix.
    resources = []
    for entry in re.split(r"(?m)^[ \t]*resource ", resource_table)[1:]:
        first, _, rest = entry.partition("\n")
        match = re.fullmatch(r"(0x[0-9a-fA-F]{8}) string/package_id", first.strip())
        if match:
            values = [line.strip() for line in rest.splitlines() if line.lstrip().startswith("(")]
            resources.append((match[1].lower(), values))
    if len(resources) != 1 or resources[0][1] != [f'() "{PACKAGE}"']:
        raise Error("Compiled APK does not have one unambiguous user-flavor package_id.")
    attr = "http://schemas.android.com/apk/res/android:"
    intents = [block for block in re.split(r"(?m)^[ \t]*E: ", xml_tree)[1:]
               if block.startswith("intent ") and re.search(
                   re.escape(attr + "targetClass") + r'\(0x[0-9a-f]+\)="' + re.escape(LOGIN) + '"', block)]
    target = (re.findall(re.escape(attr + "targetPackage") + r"\(0x[0-9a-f]+\)=(@0x[0-9a-f]+)\s*$",
                         intents[0], re.MULTILINE) if len(intents) == 1 else [])
    if target != ["@" + resources[0][0]]:
        raise Error("Compiled account settings do not route Add account to this APK's own LoginActivity.")


def check_packaged_account(apk, tools):
    aapt = str(tools / ("aapt2.exe" if os.name == "nt" else "aapt2"))
    verify_account_route(cmd([aapt, "dump", "xmltree", "--file", "res/xml/preferences_accounts.xml", str(apk)]),
                         cmd([aapt, "dump", "resources", str(apk)]))


@contextmanager
def channel_lock(state):
    # Kernel lock; exiting or killing the process unlocks it. Never unlink this
    # inode, since another process could otherwise acquire a different lock.
    state.mkdir(parents=True, exist_ok=True)
    with (state / "update.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Error(f"Cannot lock the local channel ({exc}); another update may be running.") from exc
        yield


def is_jdk17(home):
    suffix = ".exe" if os.name == "nt" else ""
    java, javac = (home / "bin" / (name + suffix) for name in ("java", "javac"))
    if not java.is_file() or not javac.is_file():
        return False
    try:
        version = subprocess.run([str(java), "-version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, encoding="utf-8", errors="replace", timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return version.returncode == 0 and re.search(
        r'(?m)^(?:openjdk|java) version "17(?:[.+-][^"]*)?"', version.stdout) is not None


@contextmanager
def update_java(override):
    old = os.environ.get("JAVA_HOME")
    if override:
        home = Path(override).resolve()
        if not is_jdk17(home):
            raise Error(f"--jdk is not a working JDK 17: {home}")
    elif old and is_jdk17(Path(old)):
        home = Path(old)
    else:
        supplied = ROOT.parent / "Dependencies/jdk17"
        candidates = [supplied, *sorted(supplied.glob("jdk-17.*"))]
        matches = [p for p in candidates if is_jdk17(p)]
        path_javac = shutil.which("javac") if not matches else None
        if path_javac:
            candidate = Path(path_javac).resolve().parent.parent
            if is_jdk17(candidate):
                matches = [candidate]
        if len(matches) != 1:
            raise Error("Set JAVA_HOME to JDK 17 or pass --jdk <JDK 17 home>; no unique JDK 17 was found.")
        home = matches[0]
    # Process-local only: the official Gradle wrapper and apksigner both read JAVA_HOME.
    os.environ["JAVA_HOME"] = str(home)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("JAVA_HOME", None)
        else:
            os.environ["JAVA_HOME"] = old


def digest_name(digest):
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise Error("Invalid APK digest in local update receipt.")
    return f"{PACKAGE}-{digest}.apk"


def cleanup_previous(output, receipt):
    obsolete = receipt.get("supersedesApkSha256")
    if obsolete is not None and obsolete != receipt["apkSha256"]:
        path = output / digest_name(obsolete)
        if path.exists() and not path.is_symlink() and sha256(path) == obsolete:
            path.unlink()


def json_replace(path, data):
    contents = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    if path.is_file() and path.read_bytes() == contents:
        return
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".receipt-")
    pending = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contents)
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending, path)
    except BaseException:
        pending.unlink(missing_ok=True)
        raise


def recorded_local(output, state):
    """Read a bounded local receipt without treating it as fresh APK verification."""
    current = state / "current.json"  # authoritative across clean and reclone
    if not current.exists():
        if (output / "build-info.json").exists() or any(output.glob(f"{PACKAGE}-*.apk")):
            raise Error("Local APKs exist without their durable signer/version receipt. Restore current.json "
                        "from backup or move those APKs aside and start with your known --expected-cert-sha256.")
        return None
    if current.is_symlink() or not current.is_file():
        raise Error("The durable receipt is not a regular local file.")
    with current.open("rb") as f:
        raw = f.read(65537)
    if len(raw) > 65536:
        raise Error("The durable receipt is unexpectedly large. Restore the known receipt.")
    prior = json.loads(raw.decode("utf-8"))
    if (not isinstance(prior, dict) or prior.get("channel") != "limited-local-v1"
            or prior.get("upstream") != UPSTREAM or not isinstance(prior.get("sourceCommit"), str)
            or not re.fullmatch("[0-9a-f]{40}", prior["sourceCommit"])
            or not isinstance(prior.get("signerSha256"), str) or not re.fullmatch("[0-9a-f]{64}", prior["signerSha256"])
            or prior.get("package") != PACKAGE or type(prior.get("versionCode")) is not int
            or not 0 < prior["versionCode"] <= 2147483647
            or not isinstance(prior.get("versionName"), str) or not 1 <= len(prior["versionName"]) <= 256
            or any(not c.isprintable() for c in prior["versionName"])
            or not isinstance(prior.get("buildTools"), str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", prior["buildTools"])
            or prior.get("artifact") != digest_name(prior.get("apkSha256"))):
        raise Error("Malformed durable local update receipt. Restore the receipt; the channel was not reset.")
    apk = output / prior["artifact"]
    if not apk.is_file() or apk.is_symlink():
        raise Error(f"Prior verified APK missing: {apk}. Restore that exact APK from backup; "
                    "the existing signer pin and version were not reset.")
    return prior


def verify_record(prior, output, tools, pin):
    checked = verify(output / prior["artifact"], tools, pin or prior["signerSha256"])
    if any(prior.get(k) != v for k, v in checked.items()):
        raise Error("Prior APK does not match the durable receipt. No update was built or installed.")
    return prior


def read_prior(output, state, tools, pin):
    prior = recorded_local(output, state)
    return verify_record(prior, output, tools, pin) if prior is not None else None


def validate_advance(previous, candidate):
    if previous is not None:
        if candidate["signerSha256"] != previous["signerSha256"]:
            raise Error("New local build uses a different signing certificate. No update was published.")
        if candidate["versionCode"] < previous["versionCode"]:
            raise Error("New local build has a lower Android versionCode. No update was published.")


def publish_local(candidate, receipt, output, state, previous):
    name = digest_name(receipt["apkSha256"])
    artifact = output / name
    already_present = artifact.exists()
    if already_present:
        if artifact.is_symlink() or sha256(artifact) != receipt["apkSha256"]:
            raise Error(f"Unexpected existing file at {artifact}; no files were replaced.")
    else:
        # Candidate was built on the same filesystem; do not overwrite the old
        # artifact. A crash until the pointer commit still leaves the old APK valid.
        with candidate.open("r+b") as ready:
            os.fsync(ready.fileno())
        os.replace(candidate, artifact)
    receipt["artifact"] = name
    if previous is not None:
        receipt["supersedesApkSha256"] = previous["apkSha256"]
    try:
        json_replace(state / "current.json", receipt)
    except OSError:
        if not already_present:
            artifact.unlink(missing_ok=True)
        raise
    json_replace(output / "build-info.json", receipt)  # convenience copy only
    cleanup_previous(output, receipt)
    return artifact


def local_paths():
    output = ROOT / "build/limited-local"
    if output.resolve() != output:
        raise Error(f"Refusing redirected local output directory: {output}")
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    state = base / "microG/LimitedServices/local-updates"
    return output, state


def local_sdk(configured):
    prepared = ROOT / "build/local-sdk"
    return (configured or (prepared if prepared.is_dir() else None)
            or os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT"))


def verify_local(args):
    output, state = local_paths()
    if not state.is_dir():
        recorded_local(output, state)  # diagnose orphaned output without creating a new channel
        raise Error("No locally published build yet. Build an update first.")
    with update_java(args.jdk), channel_lock(state):
        prior = recorded_local(output, state)
        if prior is None:
            raise Error("No locally published build yet. Build an update first.")
        sdk = local_sdk(args.sdk)
        if not sdk:
            raise Error("Choose an Android SDK or set ANDROID_HOME to verify the current APK.")
        tools = Path(sdk).resolve() / "build-tools" / prior["buildTools"]
        print(f"JDK: {os.environ['JAVA_HOME']}\nBuild Tools: {tools}", flush=True)
        print("Verifying APK signature, package, version and SHA-256...", flush=True)
        verify_record(prior, output, tools, args.expected_cert_sha256)
        print("Checking the compiled Add account route...", flush=True)
        check_packaged_account(output / prior["artifact"], tools)
        print(f"Verified local APK: {output / prior['artifact']}")
        return prior


def update_local(args):
    cache = ROOT / "build"
    output, state = local_paths()
    output.mkdir(parents=True, exist_ok=True)
    with update_java(args.jdk), channel_lock(state):
        print("Checking official microG upstream...", flush=True)
        source = upstream_source(cache / "limited-local-source", args.ref)
        commit = git_state(source)
        no_local_overrides(source)
        sdk, tools = android_sdk(source, local_sdk(args.sdk))
        print(f"JDK: {os.environ.get('JAVA_HOME', 'PATH')}\nAndroid SDK: {sdk}", flush=True)
        prior = read_prior(output, state, tools, args.expected_cert_sha256)
        overlay, account = account_inputs(source)
        bodies, profile = feature_profile.inputs(source, ROOT)
        if prior:
            cleanup_previous(output, prior)  # complete cleanup after a previously interrupted mirror write
            if subprocess.run(["git", "merge-base", "--is-ancestor", prior["sourceCommit"], commit],
                              cwd=source, check=False).returncode != 0:
                raise Error("Requested upstream commit predates or diverges from the previous delivery.")
            if (prior["sourceCommit"] == commit and prior.get("accountSettings") == account
                    and prior.get("sourceProfile") == profile):
                json_replace(output / "build-info.json", prior)
                print(f"Already current; verified prior APK and signer: {output / prior['artifact']}")
                return prior
        with tempfile.TemporaryDirectory(prefix=".candidate-", dir=output) as dest:
            pin = prior["signerSha256"] if prior else args.expected_cert_sha256
            with feature_profile.checkout(source, commit, bodies) as profiled_source:
                opts = argparse.Namespace(source=profiled_source, sdk=sdk, output=Path(dest), expected_cert_sha256=pin)
                receipt = build(opts, account_overlay=overlay, show_result=False, reviewed=(commit, bodies))
            if receipt["sourceCommit"] != commit:
                raise Error("Upstream checkout moved during the local update; no APK was published.")
            apk = Path(dest) / receipt["artifact"]
            check_packaged_account(apk, tools)
            validate_advance(prior, receipt)
            receipt.update(channel="limited-local-v1", upstream=UPSTREAM, accountSettings=account, sourceProfile=profile)
            artifact = publish_local(apk, receipt, output, state, prior)
            print(f"Verified local update: {artifact}\nSigner: {receipt['signerSha256']}\nReceipt: {state / 'current.json'}")
            return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for name, help_text in [("build", "build the present checkout"),
                            ("build-upstream", "fetch official upstream in a dedicated cache and build it")]:
        p = subs.add_parser(name, help=help_text)
        if name == "build":
            p.add_argument("--source", type=Path, default=Path.cwd())
        else:
            p.add_argument("--ref", default="master", help="master, release tag, or full SHA on upstream master")
        p.add_argument("--sdk", type=Path)
        p.add_argument("--output", type=Path, help="dedicated artifact directory (default: build/limited-preview)")
        p.add_argument("--expected-cert-sha256", help="optional known signer digest (64 hex digits)")
    for name, help_text in (("update-local", "build a verified update from official upstream, retaining the local signer"),
                            ("verify-local", "verify the published local APK and account route offline")):
        p = subs.add_parser(name, help=help_text)
        if name == "update-local":
            p.add_argument("--ref", default="master", help="master, upstream release tag, or full upstream commit")
        p.add_argument("--jdk", type=Path, help="JDK 17 home for this command only")
        p.add_argument("--sdk", type=Path, help="Android SDK (default: build/local-sdk when present, else ANDROID_HOME)")
        p.add_argument("--expected-cert-sha256", help="optional out-of-band pin; cannot replace an existing signer")
        p.add_argument("--report-digest", action="store_true", help="also emit a machine-readable verified APK SHA-256")
    p = subs.add_parser("sdk-packages", help="print the exact SDK packages required by the source checkout")
    p.add_argument("--source", type=Path, default=Path.cwd())
    p = subs.add_parser("verify", help="check an existing Limited Services APK, without source attribution")
    p.add_argument("apk", type=Path)
    p.add_argument("--build-tools", type=Path, required=True, help="one installed Android SDK Build Tools version directory")
    p.add_argument("--expected-cert-sha256")
    args = parser.parse_args()
    if args.action == "build":
        build(args)
    elif args.action == "build-upstream":
        upstream_build(args)
    elif args.action in ("update-local", "verify-local"):
        receipt = update_local(args) if args.action == "update-local" else verify_local(args)
        if args.report_digest:
            print(VERIFIED_MARKER + receipt["apkSha256"])
    elif args.action == "sdk-packages":
        api, version = sdk_versions(args.source)
        print(f"platforms;android-{api}\nbuild-tools;{version}")
    else:
        print(json.dumps(verify(args.apk.resolve(), args.build_tools.resolve(), args.expected_cert_sha256), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (Error, OSError, ValueError, KeyError, ET.ParseError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Limited Services: {exc}")
