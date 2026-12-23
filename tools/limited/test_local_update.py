# SPDX-License-Identifier: Apache-2.0
import argparse
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import build


PIN = "12" * 32
COMMIT = "12" * 20
TREE = '''E: PreferenceScreen (line=2)
  E: intent (line=20)
    A: http://schemas.android.com/apk/res/android:targetPackage(0x01010021)=@0x7f12027a
    A: http://schemas.android.com/apk/res/android:targetClass(0x0101002f)="org.microg.gms.auth.login.LoginActivity" (Raw: "org.microg.gms.auth.login.LoginActivity")'''
TABLE = '''Package name=org.microg.gms id=7f
    resource 0x7f12027a string/package_id
      () "org.microg.gms"
    resource 0x7f12027b string/password_toggle_content_description
      () "Show password"'''


def receipt(data=b"apk", version=1):
    h = hashlib.sha256(data).hexdigest()
    return {"apkSha256": h, "versionCode": version, "versionName": "v", "signerSha256": PIN,
            "sourceCommit": COMMIT, "upstream": build.UPSTREAM, "channel": "limited-local-v1",
            "artifact": build.digest_name(h), "package": build.PACKAGE, "minSdk": 19, "targetSdk": 29,
            "buildTools": "35.0.0"}


class LocalUpdateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.output = self.root / "output"
        self.state = self.root / "state"
        self.state.mkdir()
        self.output.mkdir()

    def account_fixture(self):
        for file in (build.ACCOUNT_XML, Path(build.MODULE) / "build.gradle",
                     Path(build.MODULE) / "src/main/AndroidManifest.xml"):
            dst = self.root / file
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(build.ROOT / file, dst)
        return self.root / build.ACCOUNT_XML

    def test_fix_is_exact_and_not_reapplied_to_fixed_upstream(self):
        path = self.account_fixture()
        fixed = path.read_bytes().replace(b"\r\n", b"\n")
        overlay, already = build.account_inputs(self.root)
        self.assertIsNone(overlay)
        self.assertEqual(already["mode"], "already-upstream")
        before = fixed.replace(b'android:targetPackage="@string/package_id"',
                               b'android:targetPackage="com.google.android.gms"').replace(b"\n", b"\r\n")
        path.write_bytes(before)
        overlay, trace = build.account_inputs(self.root)
        self.assertEqual(overlay, fixed)
        self.assertEqual(path.read_bytes(), before)  # worktree stays byte-for-byte unchanged
        self.assertEqual(trace["effectiveXmlSha256"], already["effectiveXmlSha256"])
        self.assertEqual(trace["upstreamXmlSha256"], build.ACCOUNT_ORIGINAL)

    def test_changed_xml_flavor_activity_and_qualified_overrides_fail_closed(self):
        path = self.account_fixture()
        for path_to_change in (path, self.root / build.MODULE / "build.gradle",
                               self.root / build.MODULE / "src/main/AndroidManifest.xml"):
            before = path_to_change.read_bytes()
            after = (before.replace(b'="@string/package_id"', b'="org.microg.gms"') if path_to_change == path
                     else before.replace(b'"org.microg.gms', b'"org.changed'))
            self.assertNotEqual(before, after)
            path_to_change.write_bytes(after)
            with self.subTest(path=path_to_change), self.assertRaises(build.Error):
                build.account_inputs(self.root)
            path_to_change.write_bytes(before)
        variant = self.root / build.MODULE / "src/debug/res/xml-fr/preferences_accounts.xml"
        variant.parent.mkdir(parents=True)
        variant.write_bytes(path.read_bytes())
        with self.assertRaises(build.Error):
            build.account_inputs(self.root)

    def test_compiled_xml_verifier_rejects_wrong_route_id_value_or_ambiguity(self):
        build.verify_account_route(TREE, TABLE)
        for xml, table in [
            (TREE.replace("=@0x7f12027a", '="org.microg.gms"'), TABLE),
            (TREE.replace("=@0x7f12027a", "=@0x7f12027b"), TABLE),
            (TREE.replace("LoginActivity", "OtherActivity"), TABLE),
            (TREE + "\n" + TREE, TABLE),
            (TREE, TABLE.replace('() "org.microg.gms"', '() "com.google.android.gms"')),
            (TREE, TABLE.replace('() "org.microg.gms"', '() "org.microg.gms"\n      (de) "elsewhere"')),
            (TREE, TABLE + "\n" + TABLE),
        ]:
            with self.subTest(xml=xml, table=table), self.assertRaises(build.Error):
                build.verify_account_route(xml, table)

    def test_kernel_lock_is_exclusive_and_recovers_after_exception(self):
        with self.assertRaisesRegex(RuntimeError, "stop"):
            with build.channel_lock(self.state):
                with self.assertRaises(build.Error), build.channel_lock(self.state):
                    self.fail("second process must not acquire lock")
                raise RuntimeError("stop")
        with build.channel_lock(self.state):
            pass

    def test_ignored_gradle_overrides_are_not_part_of_an_official_update(self):
        nested = self.root / "some/module"
        nested.mkdir(parents=True)
        with mock.patch.object(build, "cmd", return_value="build.gradle\nsome/module/build.gradle"):
            build.no_local_overrides(self.root)
            (nested / "user.gradle").touch()
            with self.assertRaises(build.Error):
                build.no_local_overrides(self.root)
            (nested / "user.gradle").unlink()
            (self.root / "local.properties").touch()
            with self.assertRaises(build.Error):
                build.no_local_overrides(self.root)

    def test_jdk_fallback_is_local_to_this_process_and_rejects_ambiguous_jdks(self):
        project = self.root / "folder"
        supplied = self.root / "Dependencies/jdk17"
        one = supplied / "jdk-17.0.20"
        one.mkdir(parents=True)
        with mock.patch.object(build, "ROOT", project), mock.patch.dict(os.environ, {"JAVA_HOME": "jdk25"}), \
                mock.patch.object(build, "is_jdk17", side_effect=lambda path: path.name.startswith("jdk-17.")):
            with build.update_java(None):
                self.assertEqual(os.environ["JAVA_HOME"], str(one))
            self.assertEqual(os.environ["JAVA_HOME"], "jdk25")
            (supplied / "jdk-17.0.21").mkdir()
            with self.assertRaises(build.Error), build.update_java(None):
                pass
            with self.assertRaises(build.Error), build.update_java(self.root / "wrong"):
                pass
            self.assertEqual(os.environ["JAVA_HOME"], "jdk25")

    def test_check_prior_uses_pinned_signer_and_verifies_actual_apk_bytes(self):
        prior = receipt()
        apk = self.output / prior["artifact"]
        apk.write_bytes(b"apk")
        build.json_replace(self.state / "current.json", prior)
        def verify(actual, tools, expected):
            self.assertEqual(actual, apk)
            self.assertEqual(expected, PIN)
            return {"apkSha256": build.sha256(actual), "signerSha256": PIN, "versionCode": 1}
        with mock.patch.object(build, "verify", side_effect=verify):
            self.assertEqual(build.read_prior(self.output, self.state, self.root, None), prior)
            apk.write_bytes(b"changed")
            with self.assertRaises(build.Error):
                build.read_prior(self.output, self.state, self.root, None)
        apk.unlink()
        with self.assertRaisesRegex(build.Error, "Restore that exact APK"):
            build.read_prior(self.output, self.state, self.root, None)

    def test_surviving_output_prevents_silent_first_use_or_path_escape(self):
        self.assertIsNone(build.read_prior(self.output, self.state, self.root, None))
        prior = receipt()
        (self.output / prior["artifact"]).write_bytes(b"apk")
        with self.assertRaises(build.Error):
            build.read_prior(self.output, self.state, self.root, None)
        prior["artifact"] = "../unrelated.apk"
        build.json_replace(self.state / "current.json", prior)
        with mock.patch.object(build, "verify") as verify, self.assertRaises(build.Error):
            build.read_prior(self.output, self.state, self.root, None)
        verify.assert_not_called()

    def test_same_version_has_no_fake_bump_downgrade_and_changed_signer_rejected(self):
        old = receipt(version=8)
        build.validate_advance(old, receipt(version=8))
        build.validate_advance(old, receipt(version=9))
        for candidate in (receipt(version=7), {**receipt(version=9), "signerSha256": "ef" * 32}):
            with self.assertRaises(build.Error):
                build.validate_advance(old, candidate)

    def test_publish_retains_current_if_pointer_commit_fails(self):
        old = receipt()
        oldapk = self.output / old["artifact"]
        oldapk.write_bytes(b"apk")
        statefile = self.state / "current.json"
        build.json_replace(statefile, old)
        build.json_replace(self.output / "build-info.json", old)
        other = self.output / "my.apk"
        other.write_bytes(b"owner's file")
        candidate = self.output / "candidate"
        candidate.write_bytes(b"new")
        new = receipt(b"new", 2)
        with mock.patch.object(build, "json_replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            build.publish_local(candidate, new, self.output, self.state, old)
        self.assertEqual(oldapk.read_bytes(), b"apk")
        self.assertEqual(json.loads(statefile.read_text()), old)
        candidate.write_bytes(b"new")
        published = build.publish_local(candidate, new, self.output, self.state, old)
        self.assertEqual(published.read_bytes(), b"new")
        self.assertFalse(oldapk.exists())
        self.assertEqual(other.read_bytes(), b"owner's file")
        self.assertEqual(json.loads(statefile.read_text()), json.loads((self.output / "build-info.json").read_text()))

    def test_interrupted_receipt_mirror_repairs_without_replacing_new_apk(self):
        old = receipt()
        oldapk = self.output / old["artifact"]
        oldapk.write_bytes(b"apk")
        statefile = self.state / "current.json"
        build.json_replace(statefile, old)
        candidate = self.output / "candidate"
        candidate.write_bytes(b"new")
        new = receipt(b"new", 2)
        real_write = build.json_replace
        def fail_mirror(path, value):
            if path == self.output / "build-info.json":
                raise OSError("simulated interrupted mirror write")
            real_write(path, value)
        with mock.patch.object(build, "json_replace", side_effect=fail_mirror), self.assertRaises(OSError):
            build.publish_local(candidate, new, self.output, self.state, old)
        current = json.loads(statefile.read_text())
        self.assertEqual(current["apkSha256"], new["apkSha256"])
        self.assertEqual((self.output / current["artifact"]).read_bytes(), b"new")
        self.assertTrue(oldapk.is_file())
        # The no-op path performs these repairs using the verified durable state.
        build.cleanup_previous(self.output, current)
        build.json_replace(self.output / "build-info.json", current)
        self.assertFalse(oldapk.exists())
        self.assertEqual(json.loads((self.output / "build-info.json").read_text()), current)

    def test_up_to_date_skip_and_old_upstream_ref_rejected_before_build(self):
        source = self.root / "source"
        source.mkdir()
        profile = {"schema": 1, "files": {"one.kt": "34" * 32}}
        prior = {**receipt(), "accountSettings": {"mode": "already-upstream"}, "sourceProfile": profile}
        args = argparse.Namespace(sdk=self.root, jdk=None, ref="master", expected_cert_sha256=None)
        with mock.patch.object(build, "ROOT", self.root), mock.patch.dict(os.environ, {
                "LOCALAPPDATA": str(self.state), "XDG_STATE_HOME": str(self.state)}), \
                mock.patch.object(build, "upstream_source", return_value=source), \
                mock.patch.object(build, "update_java", return_value=nullcontext()), \
                mock.patch.object(build, "no_local_overrides"), \
                mock.patch.object(build, "git_state", return_value=prior["sourceCommit"]), \
                mock.patch.object(build, "android_sdk", return_value=(self.root, self.root)), \
                mock.patch.object(build, "read_prior", return_value=prior), \
                mock.patch.object(build, "account_inputs", return_value=(None, prior["accountSettings"])), \
                mock.patch.object(build.feature_profile, "inputs", return_value=({}, profile)), \
                mock.patch.object(build, "build") as compile_apk:
            with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(["git"], 0)):
                build.update_local(args)
                # An authentic older receipt or a different reviewed profile cannot suppress the update.
                for old in (None, {"schema": 1, "files": {}}):
                    if old is None:
                        prior.pop("sourceProfile", None)
                    else:
                        prior["sourceProfile"] = old
                    with mock.patch.object(build.feature_profile, "checkout", side_effect=build.Error("rebuild requested")), \
                            self.assertRaisesRegex(build.Error, "rebuild requested"):
                        build.update_local(args)
            with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(["git"], 1)), \
                    self.assertRaisesRegex(build.Error, "predates or diverges"):
                build.update_local(args)
        compile_apk.assert_not_called()


if __name__ == "__main__":
    unittest.main()
