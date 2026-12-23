# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import feature_profile as fp
import build


class FeatureProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.upstream, self.local = self.root / "upstream", self.root / "fork"
        self.upstream.mkdir()
        self.local.mkdir()
        self.files = {"main.kt": (fp.digest(b"before\n"), fp.digest(b"after\n")),
                      "new.kt": (None, fp.digest(b"new\n"))}
        self.upstream.joinpath("main.kt").write_bytes(b"before\r\n")
        self.local.joinpath("main.kt").write_bytes(b"after\r\n")
        self.local.joinpath("new.kt").write_bytes(b"new\n")
        p = mock.patch.object(fp, "FILES", self.files)
        p.start()
        self.addCleanup(p.stop)

    def test_reviewed_inputs_exact_bytes_and_unchanged_upstream(self):
        bodies, receipt = fp.inputs(self.upstream, self.local)
        self.assertEqual(bodies, {"main.kt": b"after\n", "new.kt": b"new\n"})
        self.assertEqual(receipt["files"], {p: a for p, (_, a) in self.files.items()})
        self.assertFalse(self.upstream.joinpath("new.kt").exists())
        self.assertEqual(self.upstream.joinpath("main.kt").read_bytes(), b"before\r\n")
        self.upstream.joinpath("main.kt").write_bytes(b"after\n")
        self.upstream.joinpath("new.kt").write_bytes(b"new\n")
        self.assertEqual(fp.inputs(self.upstream, self.local), (bodies, receipt))

    def test_unknown_upstream_collision_tampered_fork_and_absent_source(self):
        for which, relative, tamper in [(self.upstream, "main.kt", b"new upstream"),
                                        (self.upstream, "new.kt", b"collision"),
                                        (self.local, "main.kt", b"other local content"),
                                        (self.local, "new.kt", None)]:
            with self.subTest(relative=relative, which=which):
                path = which / relative
                original = path.read_bytes() if path.exists() else None
                if tamper is None:
                    path.unlink()
                else:
                    path.write_bytes(tamper)
                with self.assertRaises(fp.ProfileError):
                    fp.inputs(self.upstream, self.local)
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    def test_state_rejects_extra_staged_removed_and_changed_reviewed_files(self):
        bodies, _ = fp.inputs(self.upstream, self.local)
        sha = "A" * 40
        def run(status):
            with mock.patch.object(fp, "git", side_effect=[str(self.local.resolve()).encode(), sha.encode(), status]):
                return fp.state(self.local, sha, bodies)
        self.assertEqual(run(b" M main.kt\0?? new.kt\0"), sha)
        for status in (b"?? unwanted.kt\0", b"?? .kotlin/arbitrary.kt\0", b"M  main.kt\0", b" D main.kt\0", b"R  main.kt\0new.kt\0"):
            with self.subTest(status=status), self.assertRaises(fp.ProfileError):
                run(status)
        self.local.joinpath("main.kt").write_bytes(b"changed after validation")
        with self.assertRaisesRegex(fp.ProfileError, "no longer matches"):
            run(b" M main.kt\0")

    def test_both_gradle_invocations_redirect_only_the_kotlin_project_store(self):
        expected = "-Pkotlin.project.persistent.dir=" + (self.local.resolve() / "build/kotlin-project-state").as_posix()
        for args in ([":play-services-core:tasks", "--all"], [":play-services-core:assembleMapboxUserDebug"]):
            with mock.patch.object(build, "cmd") as runner:
                build.gradle(self.local, args, {}, False)
                argv = runner.call_args.args[0]
                self.assertEqual([a for a in argv if a.startswith("-P")], [expected])
                self.assertEqual(argv[-len(args):], args)


if __name__ == "__main__":
    unittest.main()
