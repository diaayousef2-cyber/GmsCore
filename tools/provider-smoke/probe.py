"""Build or run the permissionless Android provider and Settings routing smoke test."""
# SPDX-License-Identifier: Apache-2.0
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "build" / "provider-smoke"
APP = "io.github.diaayousef2.gmsprobe"
PROVIDER = "org.microg.gms"
ACCOUNT_SCREEN = PROVIDER + "/.auth.login.LoginActivity"
APK = OUT / "provider-smoke.apk"


def call(args, *, capture=False, timeout=90):
    proc = subprocess.run([str(a) for a in args], check=True, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None, text=True, errors="replace")
    return proc.stdout if capture else ""


def required(path):
    if not path.is_file():
        raise ValueError(f"Tool or file missing: {path}")
    return path


def file_sha(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(128 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def run(args):
    # Run only against the explicit serial; never choose among user devices.
    suffix = ".exe" if os.name == "nt" else ""
    sdk = Path(args.sdk) if args.sdk else None
    if not sdk:
        raise ValueError("Set ANDROID_HOME or pass --sdk.")
    bt_root = sdk / "build-tools"
    if args.build_tools:
        tools = bt_root / args.build_tools
    else:
        versions = [(tuple(map(int, p.name.split("."))), p) for p in bt_root.iterdir()
                    if p.is_dir() and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", p.name)]
        if not versions:
            raise ValueError(f"No stable SDK Build-Tools installed in {bt_root}")
        tools = max(versions)[1]

    def java(name):
        loc = Path(args.jdk) / "bin" / (name + suffix) if args.jdk else None
        return required(loc) if loc else (shutil.which(name) or required(Path(name)))

    signer = [java("java"), "-jar", required(tools / "lib" / "apksigner.jar")]
    aapt = required(tools / ("aapt2" + suffix))
    if args.action == "build":
        android = required(sdk / "platforms" / "android-35" / "android.jar")
        d8 = required(tools / "lib" / "d8.jar")
        align = required(tools / ("zipalign" + suffix))
        OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="testapk-", dir=OUT) as tmp:
            d = Path(tmp)
            classes, dex = d / "classes", d / "dex"
            classes.mkdir(); dex.mkdir()
            call([java("javac"), "--release", "8", "-classpath", android, "-d", classes, HERE / "Probe.java"])
            call([java("jar"), "cf", d / "src.jar", "-C", classes, "."])
            call([java("java"), "-cp", d8, "com.android.tools.r8.D8", "--min-api", "28",
                  "--lib", android, "--output", dex, d / "src.jar"])
            call([aapt, "link", "-I", android, "--manifest", HERE / "AndroidManifest.xml",
                  "-o", d / "base.apk"])
            with zipfile.ZipFile(d / "base.apk", "a", compression=zipfile.ZIP_DEFLATED) as apk:
                apk.write(dex / "classes.dex", "classes.dex")
            call([align, "-f", "4", d / "base.apk", d / "aligned.apk"])
            # Deliberately *not* the provider/release key. No reading any pre-existing user keystore.
            key = OUT / "probe-test-only.p12"
            if not key.exists():
                call([java("keytool"), "-genkeypair", "-alias", "probe", "-keystore", d / "test.p12",
                      "-storetype", "PKCS12", "-storepass", "testonly", "-keypass", "testonly",
                      "-keyalg", "RSA", "-keysize", "2048", "-validity", "3650", "-noprompt",
                      "-dname", "CN=Local smoke test only"])
                with (d / "test.p12").open("rb") as src, key.open("xb") as dst:
                    shutil.copyfileobj(src, dst)
            call(signer + ["sign", "--ks", key, "--ks-key-alias", "probe", "--ks-pass", "pass:testonly",
                            "--v4-signing-enabled", "false", "--out", d / "signed.apk", d / "aligned.apk"])
            call(signer + ["verify", d / "signed.apk"])
            meta = call([aapt, "dump", "badging", d / "signed.apk"], capture=True)
            if f"package: name='{APP}'" not in meta or "uses-permission:" in meta:
                raise ValueError("Unexpected package or permissions in the probe")
            os.replace(d / "signed.apk", APK)
        print(f"Built {APK}  SHA256={file_sha(APK)}")
        return

    provider = required(Path(args.provider_apk))
    certs = re.findall(r"^Signer #\d+ certificate SHA-256 digest:\s*([0-9a-fA-F]{64})\s*$",
                       call(signer + ["verify", "--print-certs", provider], capture=True), re.M)
    meta = call([aapt, "dump", "badging", provider], capture=True)
    if len(certs) != 1 or f"package: name='{PROVIDER}'" not in meta:
        raise ValueError(f"Expected one verified signer and package {PROVIDER} in supplied APK")
    adb_path = Path(args.adb) if args.adb else sdk / "platform-tools" / ("adb" + suffix)
    adb = [required(adb_path), "-s", args.serial]
    if args.install_probe:
        call(adb + ["install", "-t", "-r", required(APK)])
    verdict = call(adb + ["shell", "am", "instrument", "-w", "-r", "-e", "cert", certs[0],
                          "-e", "apk", file_sha(provider), APP + "/.Probe"], capture=True, timeout=45)
    print(verdict)
    if not {"INSTRUMENTATION_RESULT: verdict=PASS", "INSTRUMENTATION_CODE: -1",
            "INSTRUMENTATION_RESULT: accountScreen=" + ACCOUNT_SCREEN}.issubset(verdict.splitlines()):
        raise ValueError("Provider binding and Add account routing were not both verified. "
                         "If the installed probe predates the routing check, build it and pass --install-probe.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for action in ("build", "run"):
        sub = subs.add_parser(action)
        sub.add_argument("--sdk", default=os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT"),
                         help="Android SDK directory (default: ANDROID_HOME)")
        sub.add_argument("--jdk", default=os.getenv("JAVA_HOME"), help="JDK directory (default: JAVA_HOME/PATH)")
        sub.add_argument("--build-tools", help="installed SDK Build-Tools version; default: highest stable")
        if action == "run":
            sub.add_argument("--serial", required=True, help="explicit permitted adb device serial")
            sub.add_argument("--provider-apk", required=True, help="trusted local copy of the installed provider APK")
            sub.add_argument("--adb", help="adb executable if outside the SDK")
            sub.add_argument("--install-probe", action="store_true", help="install only the test app; never the provider")
    try:
        run(parser.parse_args())
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
