# SPDX-License-Identifier: Apache-2.0
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

import build
import manager
from test_local_update import receipt


class ManagerTests(unittest.TestCase):
    def test_action_arguments_preserve_spaces_and_do_not_launch_a_shell(self):
        with tempfile.TemporaryDirectory(prefix="microg space & ") as tmp:
            args = manager.command("update-local", pinned=True, ref=" v0.3.19.252432 ", jdk=tmp, sdk=tmp,
                                   executable=Path(tmp) / "pythonw.exe")
            self.assertEqual(args[:5], [str(Path(tmp) / "python.exe"), "-B", "-u",
                                        str(build.ROOT / "tools/limited/build.py"), "update-local"])
            self.assertIn("--ref=v0.3.19.252432", args)
            self.assertIn("--jdk=" + str(Path(tmp).resolve()), args)
            self.assertIn("--sdk=" + str(Path(tmp).resolve()), args)
        for bad in ("--help", "main | whoami", "master", "abc"):
            with self.subTest(ref=bad), self.assertRaises((ValueError, build.Error)):
                manager.command("update-local", pinned=True, ref=bad)
        with self.assertRaises(ValueError):
            manager.command("install")
        self.assertNotIn("--ref=", " ".join(manager.command("verify-local", pinned=True, ref="unused")))
        self.assertNotIn("--ref=", " ".join(manager.command("update-local", ref="stale draft")))

    def test_saved_receipt_is_not_verification_and_a_repeat_click_doesnt_start_work(self):
        r = receipt()
        s = manager.Session()
        self.assertEqual(s.verified, "")
        self.assertTrue(s.begin("verify-local"))
        self.assertFalse(s.begin("update-local"))
        self.assertFalse(s.finish(1, r["apkSha256"], r))
        self.assertTrue(s.begin("update-local"))
        self.assertFalse(s.finish(0, "fe"*32, r))
        self.assertTrue(s.begin("verify-local"))
        self.assertFalse(s.finish(0, r["apkSha256"], None))
        self.assertTrue(s.begin("verify-local"))
        self.assertTrue(s.finish(0, r["apkSha256"], r))
        self.assertFalse(s.begin("unknown"))
        self.assertEqual(s.verified, r["apkSha256"])

    def test_finishing_while_close_dialog_is_open_never_strands_an_idle_window(self):
        r = receipt()
        for success in (False, True):
            view = manager.Manager.__new__(manager.Manager)
            view.root, view.session, view.close_after = mock.Mock(), manager.Session(), False
            view.session.begin("verify-local")
            def finish_during_dialog(*args, **kwargs):
                view.session.finish(0 if success else 1, r["apkSha256"], r)
                return True
            with mock.patch.object(manager, "messagebox", create=True) as dialog:
                dialog.askyesno.side_effect = finish_during_dialog
                view.close()
            view.root.iconify.assert_not_called()
            self.assertEqual(view.root.destroy.called, success)

    def test_untrusted_receipt_fields_cannot_select_arbitrary_apks_or_build_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state, out = root / "state", root / "out"
            state.mkdir()
            out.mkdir()
            r = receipt()
            (out / r["artifact"]).write_bytes(b"apk")
            for field, value in (("artifact", "../other.apk"), ("buildTools", "../../elsewhere"),
                                 ("signerSha256", 123), ("sourceCommit", int("2"*40)),
                                 ("channel", "other"), ("versionCode", True),
                                 ("versionName", "\nmisleading"), ("package", "another.package")):
                (state / "current.json").write_text(json.dumps({**r, field: value}), encoding="utf-8")
                with self.subTest(field=field), self.assertRaises(build.Error):
                    build.recorded_local(out, state)
            (state / "current.json").write_bytes(b"x"*65537)
            with self.assertRaisesRegex(build.Error, "large"):
                build.recorded_local(out, state)
            (state / "current.json").write_text(json.dumps(r), encoding="utf-8")
            self.assertEqual(build.recorded_local(out, state), r)
            self.assertIn(r["signerSha256"], manager.details(r))

    def test_pipe_reader_bounds_backlog_and_preserves_verified_digest_and_exit_code(self):
        r = receipt()
        code = ("import sys; [print('x'*100) for _ in range(700)]; "
                f"print('{build.VERIFIED_MARKER}{r['apkSha256']}'); sys.exit(7)")
        job = manager.Job([sys.executable, "-c", code])
        job.run()
        lines, done = job.drain()
        self.assertEqual(len(lines), manager.MAX_LINES + 1)
        self.assertIn("200 earlier lines omitted", lines[0])
        self.assertEqual(done[:2], (7, r["apkSha256"]))
        self.assertFalse(job.drain()[0])
        job.line("y"*90000)
        self.assertEqual(len(job.drain()[0][0]), manager.MAX_LINE)

    def test_offline_verify_uses_recorded_tools_and_never_fetches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state, out = root / "state", root / "out"
            state.mkdir()
            out.mkdir()
            r = receipt()
            (state / "current.json").write_text(json.dumps(r), encoding="utf-8")
            (out / r["artifact"]).write_bytes(b"apk")
            args = mock.Mock(sdk=root, jdk=None, expected_cert_sha256=None)
            with mock.patch.object(build, "local_paths", return_value=(out,state)), \
                    mock.patch.dict(os.environ, {"JAVA_HOME": tmp}), \
                    mock.patch.object(build, "update_java", return_value=nullcontext()), \
                    mock.patch.object(build, "verify", return_value={"apkSha256": r["apkSha256"]}) as apkcheck, \
                    mock.patch.object(build, "check_packaged_account") as route, \
                    mock.patch.object(build, "upstream_source") as git:
                actual = build.verify_local(args)
            self.assertEqual(actual, r)
            tools = root.resolve() / "build-tools" / r["buildTools"]
            apkcheck.assert_called_once_with(out / r["artifact"], tools, r["signerSha256"])
            route.assert_called_once_with(out / r["artifact"], tools)
            git.assert_not_called()


@unittest.skipUnless(os.name == "nt" and os.environ.get("MICROG_MANAGER_UI_SMOKE") == "1",
                     "opt-in native Windows smoke using an existing published local build")
class NativeSmoke(unittest.TestCase):
    def test_real_verify_then_already_current_through_tk(self):
        root = manager.tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        app = manager.Manager(root)
        self.assertIsNotNone(app.receipt, "the opt-in smoke requires an existing verified local build")
        original = app.receipt.copy()
        out, state = build.local_paths()
        paths = [out / original["artifact"], out / "build-info.json", state / "current.json"]
        times = [p.stat().st_mtime_ns for p in paths]
        self.assertEqual(app.badge.get(), "RECORDED")
        self.assertIn("·", app.codes.get())
        self.assertEqual(app.verify_btn.cget("text"), "Verify APK")
        self.assertFalse(app.ref_entry.instate(["!disabled"]))
        app.pin.invoke()
        self.assertTrue(app.ref_entry.instate(["!disabled"]))
        app.ref.set(original["sourceCommit"])  # no changing to a newer release in this smoke
        for button in (app.verify_btn, app.build_btn):
            button.invoke()
            self.assertEqual(app.badge.get(), "WORKING")
            self.assertTrue(app.verify_btn.instate(["disabled"]))
            self.assertTrue(app.build_btn.instate(["disabled"]))
            deadline = time.monotonic() + 120
            while app.session.action and time.monotonic() < deadline:
                root.update()
                time.sleep(.03)
            self.assertFalse(app.session.action, "the real local command did not finish")
            self.assertEqual(app.badge.get(), "VERIFIED", app.log.get("1.0", "end"))
            self.assertEqual(app.session.verified, original["apkSha256"])
            self.assertTrue(app.verify_btn.instate(["!disabled"]))
        self.assertIn("Already current", app.log.get("1.0", "end"))
        self.assertEqual(times, [p.stat().st_mtime_ns for p in paths])
