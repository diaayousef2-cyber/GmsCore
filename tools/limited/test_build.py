# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import build


# Leading records from the official v0.3.19.252432 Limited Services APK,
# dumped with Android build-tools 34 (AAPT2 10229193) and AAPT2 12006047.
BADGING = ("package: name='org.microg.gms' versionCode='252432038' versionName='0.3.19.252432-user'"
           " platformBuildVersionName='15' platformBuildVersionCode='35' compileSdkVersion='35'"
           " compileSdkVersionCodename='15'\nsdkVersion:'19'\ntargetSdkVersion:'29'\n"
           "uses-permission: name='com.google.android.gms.locationsharingreporter.periodic.STATUS_UPDATE'\n")
MODERN_BADGING = BADGING.replace("\nsdkVersion:", "\nminSdkVersion:")
SIGNER = "12" * 32
SIGNERS = f"Signer #1 certificate SHA-256 digest: {SIGNER}\n"
TASK = "assembleMapboxUserDebug"


class PreviewTests(unittest.TestCase):
    def test_upstream_refs_are_explicit(self):
        self.assertEqual(build.revision("master"), "refs/remotes/origin/master")
        self.assertEqual(build.revision("v0.3.19.252432"), "refs/tags/v0.3.19.252432")
        self.assertEqual(build.revision("a" * 40), "a" * 40)
        for bad in ["--help", "refs/pull/99/head", "../x", "short-sha"]:
            with self.subTest(bad=bad), self.assertRaises(build.Error):
                build.revision(bad)

    def test_selection_avoids_aggregate_and_system_tasks(self):
        self.assertEqual(build.choose_task(f"assembleUserDebug - aggregate\n{TASK} - exact\nassembleMapboxDefaultDebug"), TASK)
        for s in ["assembleDebug", "assembleHmsUserDebug", "assembleMapboxUserDebugAndroidTest",
                  TASK + "\nassembleUserMapboxDebug"]:
            with self.subTest(s=s), self.assertRaises(build.Error):
                build.choose_task(s)

    def test_manifest_compatibility(self):
        info = build.manifest_info(BADGING)
        self.assertEqual((info["minSdk"], info["targetSdk"], info["versionCode"]), (19, 29, 252432038))
        for invalid in [BADGING.replace("org.microg.gms", "com.google.android.gms"),
                        BADGING.replace("'19'", "'32'"), BADGING.replace("'19'", "'0'"),
                        BADGING.replace("'29'", "'Q'"), BADGING + "maxSdkVersion:'30'\n",
                        BADGING * 2, BADGING.replace("versionName=", "other=")]:
            with self.subTest(invalid=invalid), self.assertRaises(build.Error):
                build.manifest_info(invalid)

    def test_aapt2_old_and_new_labels_report_identical_sdk_limits(self):
        expected = {"package": "org.microg.gms", "minSdk": 19, "targetSdk": 29,
                    "versionName": "0.3.19.252432-user", "versionCode": 252432038}
        for dump in [BADGING, MODERN_BADGING, MODERN_BADGING.replace("\n", "\r\n")]:
            with self.subTest(dump=dump):
                self.assertEqual(build.manifest_info(dump), expected)
        self.assertEqual(build.manifest_info(MODERN_BADGING + "maxSdkVersion:'31'")["minSdk"], 19)

    def test_aapt2_rejects_missing_conflicting_or_malformed_bounds(self):
        for bad in [MODERN_BADGING.replace("minSdkVersion:'19'\n", ""),
                    MODERN_BADGING.replace("targetSdkVersion:'29'\n", ""),
                    MODERN_BADGING.replace("minSdkVersion:'19'", "minSdkVersion:'32'"),
                    MODERN_BADGING.replace("targetSdkVersion:'29'", "targetSdkVersion:'18'"),
                    MODERN_BADGING.replace("minSdkVersion:'19'", "minSdkVersion:'Preview'"),
                    MODERN_BADGING + "sdkVersion:'19'", MODERN_BADGING + "sdkVersion:'32'",
                    MODERN_BADGING + "minSdkVersion:'19'", MODERN_BADGING + "targetSdkVersion:'29'",
                    MODERN_BADGING + "maxSdkVersion:'30'", MODERN_BADGING + "maxSdkVersion:''",
                    MODERN_BADGING + "maxSdkVersion:garbled", MODERN_BADGING + "maxSdkVersion '40'",
                    MODERN_BADGING + "maxSdkVersion:'35'\nmaxSdkVersion:'30'"]:
            with self.subTest(bad=bad), self.assertRaises(build.Error):
                build.manifest_info(bad)

    def test_signer_and_pin(self):
        self.assertEqual(build.signer_digest(SIGNERS, SIGNER), SIGNER)
        for log, pin in [("", None), (SIGNERS * 2, None), (SIGNERS, "ff" * 32), (SIGNERS, "garbage")]:
            with self.subTest(pin=pin), self.assertRaises(build.Error):
                build.signer_digest(log, pin)

    def test_gradle_metadata_must_be_exact_and_inside_build_dir(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            folder = root / "outputs/apk/mapboxUser/debug"
            folder.mkdir(parents=True)
            (folder / "preview.apk").write_bytes(b"test fixture")
            path = folder / "output-metadata.json"
            def metadata(package=build.PACKAGE, file="preview.apk", filters=None, variant="mapboxUserDebug"):
                path.write_text(json.dumps({"artifactType": {"type": "APK"}, "variantName": variant,
                    "applicationId": package, "elements": [{"type": "SINGLE", "filters": filters or [],
                    "versionCode": 123, "versionName": "1-user", "outputFile": file}]}))
            metadata()
            self.assertEqual(build.built_apk(root, TASK), ((folder / "preview.apk").resolve(), ("123", "1-user")))
            for invalid in [dict(package="wrong"), dict(file="../preview.apk"), dict(file="missing.apk"),
                            dict(filters=["ABI"]), dict(variant="mapboxDefaultDebug")]:
                metadata(**invalid)
                with self.subTest(invalid=invalid), self.assertRaises(build.Error):
                    build.built_apk(root, TASK)
            with self.assertRaises(build.Error):
                build.built_apk(root / "fresh-other-build", TASK)

    def test_changed_sdk_syntax_fails_instead_of_guessing(self):
        with tempfile.TemporaryDirectory() as work:
            f = Path(work) / "build.gradle"
            f.write_text("ext.androidCompileSdk = 35\next.androidBuildVersionTools = '35.0.0'\n")
            self.assertEqual(build.sdk_versions(f.parent), ("35", "35.0.0"))
            f.write_text("ext.androidCompileSdk = releaseSdk\next.androidBuildVersionTools = '35.0.0'\n")
            with self.assertRaises(build.Error):
                build.sdk_versions(f.parent)

    def test_nonzero_apksigner_is_fatal(self):
        with tempfile.TemporaryDirectory() as work:
            tools = Path(work)
            (tools / ("aapt2.exe" if build.os.name == "nt" else "aapt2")).touch()
            (tools / "lib").mkdir()
            (tools / "lib/apksigner.jar").touch()
            with patch.object(build, "cmd", side_effect=subprocess.CalledProcessError(1, "apksigner")), self.assertRaises(subprocess.CalledProcessError):
                build.verify(tools / "fixture.apk", tools, None)

    def test_content_hash(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "test"
            path.write_bytes(b"abc")
            self.assertEqual(build.sha256(path), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


if __name__ == "__main__":
    unittest.main()
