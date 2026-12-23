"""Focused no-emulator tests for the account visibility UI policy and its Android entry point."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
MAIN = HERE.parents[1] / "play-services-core/src/main"


class AccountVisibilityTest(unittest.TestCase):
    def test_policy(self):
        java, javac = shutil.which("java"), shutil.which("javac")
        self.assertTrue(java and javac, "A JDK is required for account visibility host tests.")
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run([javac, "-d", temp, str(MAIN / "java/org/microg/gms/ui/AccountVisibilityChoice.java"),
                            str(HERE / "AccountVisibilityChoiceTest.java")], check=True)
            subprocess.run([java, "-cp", temp, "AccountVisibilityChoiceTest"], check=True)

    def test_preference_has_no_automatic_persisted_grant(self):
        attrs = "{http://schemas.android.com/apk/res-auto}"
        tree = ET.parse(MAIN / "res/xml/preferences_account_details.xml")
        pref, = [node for node in tree.iter() if node.get(attrs + "key") == "pref_account_app_visibility"]
        self.assertEqual(pref.tag, "Preference")
        self.assertEqual(pref.get(attrs + "persistent"), "false")
        self.assertEqual(pref.get(attrs + "isPreferenceVisible"), "false")
        self.assertIsNone(pref.find("intent"))

if __name__ == "__main__":
    unittest.main()
