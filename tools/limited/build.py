#!/usr/bin/env python3
"""Build the upstream microG Limited Services development preview; no source patches."""
# SPDX-License-Identifier: Apache-2.0
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


PACKAGE = "org.microg.gms"
DEVICE_API = 31  # Android 12
MODULE = "play-services-core"
UPSTREAM = "https://github.com/microg/GmsCore.git"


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
    return cmd([wrapper, "--console=plain", *args], cwd=source, env=env, capture=capture)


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


def upstream_build(args):
    spec = revision(args.ref)
    work = Path(__file__).resolve().parents[2] / "build"
    work.mkdir(exist_ok=True)
    source = work / "limited-upstream"
    if not source.exists():
        cmd(["git", "clone", UPSTREAM, str(source)], capture=False)
    initial = git_state(source)
    if cmd(["git", "remote", "get-url", "origin"], cwd=source) != UPSTREAM:
        raise Error(f"Not the expected upstream clone: {source}. It was not changed.")
    cmd(["git", "fetch", "--tags", "origin", "refs/heads/master:refs/remotes/origin/master"], cwd=source)
    commit = cmd(["git", "rev-parse", "--verify", spec + "^{commit}"], cwd=source)
    for sha in (initial, commit):
        cmd(["git", "merge-base", "--is-ancestor", sha, "refs/remotes/origin/master"], cwd=source)
    # Never reset, force checkout, or operate on the user's main worktree.
    cmd(["git", "switch", "--no-overwrite-ignore", "--detach", commit], cwd=source)
    args.source = source
    args.output = args.output or work / "limited-preview"
    build(args)


def build(args):
    source = args.source.resolve()
    commit = git_state(source)
    tag = cmd(["git", "describe", "--tags", "--abbrev=0", "--match=v[0-9]*"], cwd=source)
    api, version = sdk_versions(source)
    sdk = args.sdk or os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if not sdk:
        raise Error("Set ANDROID_HOME or pass --sdk.")
    sdk = Path(sdk).resolve()
    tools = sdk / "build-tools" / version
    if not (sdk / "platforms" / f"android-{api}" / "android.jar").is_file() or not (tools / "lib/apksigner.jar").is_file():
        raise Error(f'Missing Android SDK packages. Install "platforms;android-{api}" and "build-tools;{version}" under {sdk}.')
    env = dict(os.environ, ANDROID_HOME=str(sdk), ANDROID_SDK_ROOT=str(sdk),
               GRADLE_MICROG_VERSION_WITHOUT_GIT="0")
    task = choose_task(gradle(source, [f":{MODULE}:tasks", "--all"], env, True))
    print(f"Building {commit} with :{MODULE}:{task}", flush=True)
    output = (args.output or source / "build/limited-preview").resolve()
    output.mkdir(parents=True, exist_ok=True)
    # Fresh app-module build directory: never mistake an APK left by a previous
    # checkout/task for this result. Other modules and Gradle's task cache are reused.
    with tempfile.TemporaryDirectory(prefix="mg-app-") as work, tempfile.TemporaryDirectory(dir=output) as temp:
        build_dir = Path(work) / "core"
        env["MICROG_LIMITED_BUILD_DIR"] = str(build_dir)
        init = Path(__file__).resolve().with_name("app-output.init.gradle")
        gradle(source, ["--init-script", str(init), f":{MODULE}:{task}"], env, False)
        apk, gradle_version = built_apk(build_dir, task)
        # Validate a private snapshot of the exact bytes to be published. Update receipt last.
        staged = Path(temp) / "org.microg.gms-user-debug.apk"
        shutil.copyfile(apk, staged)
        receipt = verify(staged, tools, args.expected_cert_sha256)
        if (str(receipt["versionCode"]), receipt["versionName"]) != gradle_version:
            raise Error("Compiled APK version differs from Gradle output metadata.")
        if git_state(source) != commit:
            raise Error("The source checkout changed while building.")
        receipt.update({"sourceCommit": commit, "baseTag": tag, "gradleTask": f":{MODULE}:{task}",
                        "buildTools": version, "buildType": "debug", "artifact": staged.name})
        info = Path(temp) / "build-info.json"
        info.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        os.replace(staged, output / staged.name)
        os.replace(info, output / info.name)
    print(f"Verified {output / staged.name}\n{json.dumps(receipt, indent=2)}")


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
    elif args.action == "sdk-packages":
        api, version = sdk_versions(args.source)
        print(f"platforms;android-{api}\nbuild-tools;{version}")
    else:
        print(json.dumps(verify(args.apk.resolve(), args.build_tools.resolve(), args.expected_cert_sha256), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (Error, OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Limited Services: {exc}")
