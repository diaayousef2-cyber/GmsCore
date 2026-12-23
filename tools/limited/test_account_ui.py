# SPDX-License-Identifier: Apache-2.0
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
ANDROID = "{http://schemas.android.com/apk/res/android}"


class AccountPreferenceTests(unittest.TestCase):
    def test_account_screen_uses_flavor_package(self):
        module = ROOT / "play-services-core"
        preference = ET.parse(module / "src/main/res/xml/preferences_accounts.xml")
        intents = [i for i in preference.iter("intent")
                   if i.attrib.get(ANDROID + "targetClass") == "org.microg.gms.auth.login.LoginActivity"]
        self.assertEqual(len(intents), 1)
        self.assertEqual(intents[0].attrib[ANDROID + "targetPackage"], "@string/package_id")
        manifest = ET.parse(module / "src/main/AndroidManifest.xml")
        self.assertTrue(any(a.attrib.get(ANDROID + "name") == "org.microg.gms.auth.login.LoginActivity"
                            for a in manifest.iter("activity")))
        gradle = (module / "build.gradle").read_text(encoding="utf-8")
        for package in ("com.google.android.gms", "org.microg.gms"):
            self.assertIn(f'resValue "string", "package_id", "{package}"', gradle)
