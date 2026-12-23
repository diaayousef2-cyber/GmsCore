# Build upstream microG Limited Services

This helper builds microG's existing **Limited Services** user flavor, `org.microg.gms`. The provider is a normal app: it needs neither root nor ReVanced. This does **not** make it a universal Play Services replacement. Clients must support this package; a client configured for `app.revanced.android.gms` does not automatically discover it. No client APK, system package, permission, or signature check is changed. [Upstream releases](https://github.com/microg/GmsCore/releases) · [Client-library limitation](https://github.com/microg/GmsCore/issues/3367#issuecomment-4226713267).

## Maintain the local, rootless build on Windows

**Double-click `microG Manager.pyw` in the root of the checkout.** The manager opens without a console and uses the same updater as the command below. It needs Python 3.9+ with Tcl/Tk (included in the standard Windows installer). If Windows hasn't associated `.pyw` files, choose **Open with → Python (windowed)**, or run `pyw -3 "microG Manager.pyw"`.

- **Build / update** fetches the latest official source, or the release tag/full commit you select. **Toolchain** lets you override the detected JDK and Android SDK folders for the current session. **Activity** shows live output and elapsed time; only the latest 500 lines are kept in memory.
- **Verify APK** works offline. It checks the actual APK against the durable receipt (signer, SHA-256, package, version and SDK), then checks the compiled Add account route. **Recorded** means that a receipt was found, not that the APK was just checked. A successful check changes it to **Verified**. **Open folder** opens the published APK's directory; **Copy details** includes both full SHA-256 fingerprints.
- **Refresh** rereads the saved receipt after an external command or a repair. Closing during work offers to close once it finishes. The manager does not install, uninstall, contact a device, change Windows settings, or write a persistent log.

From this fork, with Git, Python 3.9+, JDK 17 and the Android SDK available:

```powershell
python -B tools/limited/build.py update-local
```

For the same offline verification from a terminal, use `python -B tools/limited/build.py verify-local`.

The command fetches the latest **official microG master**, not this fork's moving branch. It uses the prepared SDK at `build\local-sdk` when present; use `--sdk "D:\Android SDK"` to override. Without that directory it uses `ANDROID_HOME` or `ANDROID_SDK_ROOT`. To choose a release or full official commit, add e.g. `--ref v0.3.19.252432`. No device, sign-in, ADB, ReVanced installation, or uninstall is part of the updater.

The updater checks Java's actual major version. If `JAVA_HOME` isn't JDK 17, it looks for exactly one supplied JDK under the neighboring `Dependencies\jdk17` folder, then tries the JDK on PATH. Use `--jdk "D:\path\to\jdk-17"` to select one explicitly. The selection affects only the running command and its children, never Windows settings or other apps.

**What it changes:** The existing user-flavor Add account resource targets the provider’s own package. AAPT2 checks this in the compiled app. The updater also carries two reviewed local features: per-app account visibility and recovery from a failed location-service connection. It checks seven source inputs against their expected upstream and local contents and builds in a temporary local checkout. If upstream already contains an exact fix, it is not written again. Unrecognized changes stop publication for review. The cached official checkout, package identities, token permissions and signing rules do not change.

**Choose account visibility:** On Android 8 or newer, open microG Settings → Accounts → your account → **Account visibility by app**. Select an app, check its package name and confirm **Show account** or **Hide account**. This controls whether Android lists that one email address for that one app. It does not sign an app in, grant tokens, erase what an app previously learned, or override visibility fixed by Android. Nothing is granted when opening the list.

**Result:** `build\limited-local\org.microg.gms-<APK SHA-256>.apk` with `build-info.json` in that directory. The receipt records the official commit and tag, Add account resource provenance, reviewed effective file SHA-256 values in `sourceProfile`, and the APK version, digest and signer. Only an unchanged upstream **and** profile skip compilation after verifying the saved APK. Older receipts remain verifiable and trigger a rebuild on the next update. A new commit must descend from the last one and cannot reduce Android's version code; equal codes are valid for a same-signer Android update.

**Signing and recovery:** Gradle uses its normal persistent local debug key. The first verified local APK establishes the channel's signer. To pin a separately known certificate on first use, add `--expected-cert-sha256 <64-hex-digits>`. The updater never exports a key or uses a hosted runner's signing key. On Windows, `%LOCALAPPDATA%\microG\LimitedServices\local-updates\current.json` holds the authoritative receipt outside Gradle's cleanable build tree. Keep the local signing key, receipt and current APK in your normal backups. Subsequent runs verify the prior APK against that receipt before publishing anything. A new APK is staged before switching the receipt, then only its superseded verified predecessor is removed. A failed build never replaces the prior APK. If an interrupted first publication leaves an orphan or a clean removes the published APK, follow the exact restoration path printed by the tool; do not delete the signer receipt to bypass a mismatch.

The existing GitHub-built APK under `build\limited-account-ui` is a **different signer/channel** and is never overwritten. A local artifact is not an in-place update for a different-signer installation. Do not uninstall an existing signed-in app to try the local build; leave that installation intact and test separately.

## Raw, unmodified upstream comparison build

Use Git, Python 3.9 or newer, JDK 17, and the Android SDK. Run the following from the root of this fork. Set `JAVA_HOME` to the actual JDK installation and `ANDROID_HOME` to the Android SDK root. The build script changes neither system settings nor SDK licenses.

```powershell
# List the SDK packages required for the checked-out source. For v0.3.19.252432:
# platforms;android-35 and build-tools;35.0.0
python tools/limited/build.py sdk-packages
# Install missing packages with Android Studio's SDK Manager, or run:
& "$env:ANDROID_HOME\cmdline-tools\latest\bin\sdkmanager.bat" "platforms;android-35" "build-tools;35.0.0"

# Build the current official upstream master, without updating this fork:
python tools/limited/build.py build-upstream
# Or pin a specific upstream release / full commit:
python tools/limited/build.py build-upstream --ref v0.3.19.252432
```

`build-upstream` fetches into a dedicated `build/limited-upstream` clone, verifies the chosen commit is in upstream master history and refuses to overwrite uncommitted source changes. It never pushes, resets, uninstalls, or changes the main worktree. Use `--sdk "D:\Android SDK"` if needed. On Linux/macOS the same Python commands work with `python3`; use `sdkmanager` in place of the Windows batch file. For a different clean, trusted source checkout with its tags already present, run `python tools/limited/build.py build --source "path/to/GmsCore"`.

The script discovers the Mapbox/user/debug Gradle task, builds into a fresh app-module output directory, and checks the APK using the Android SDK's own `apksigner` and `aapt2`. It requires package `org.microg.gms`, one signer, Android 12 (API 31) within the declared SDK range, and agreement between Gradle's metadata and the APK's package/version. It does **not** certify runtime behavior. Unrecognized upstream changes stop the build rather than choosing a different package.

**Outputs:** `build/limited-preview/org.microg.gms-user-debug.apk` and `build-info.json` alongside it. The receipt records the exact source commit, base tag, build task, version, SDK levels, APK SHA-256 and signing-certificate SHA-256. `--output` may point to a different dedicated directory outside the source tree. Successful runs replace the previous artifact and then its receipt. A failed run is not a new delivery: check the exit code, source commit and digest, not file existence.

**Signing:** This is a locally debug-signed preview, not an official upstream-signed release. Keep the same signing key for Android updates. A fresh hosted runner normally uses a different debug signer on every build; use hosted artifacts for testing, not an update channel. No private keys are uploaded, and the helper never removes an existing app to work around a signer mismatch. To require a known signer, pass `--expected-cert-sha256` followed by its 64 hex digits.

## GitHub or verification only

On `reviewer/limited-account-ui`, the GitHub workflow builds the **exact fork commit** and uploads its preview APK and receipt. A separate Android 12 job tests that artifact using the ordinary-client probe. These hosted runs do not publish to the locally pinned channel. Use `update-local` for a local build against the newest official upstream commit.

```powershell
python -B -m unittest discover -s tools/limited -v
python tools/limited/build.py verify "D:\downloads\org.microg.gms-user.apk" --build-tools "$env:ANDROID_HOME\build-tools\35.0.0"
```

`verify` checks the supplied APK only; it does not claim it was built from a particular source commit. Compare its digest to the relevant release or build receipt. For an optional on-device test of ordinary service discovery and binding from a separate app, see the [provider smoke test](../provider-smoke/README.md). Neither test establishes that proprietary clients work.

## Reference artifacts (2026-12-23)

- Official upstream baseline: `998388eba3cc2e09deae4a5387c962e3fc6770e4`, tag `v0.3.19.252432`. The unmodified upstream release APK is version `252432038`, min SDK 19, target SDK 29, SHA-256 `bfe4eac26cd3c470bfe798a262a1011d8a7124c4da9574abda04be55db246d2d`.
- Account-UI fork build at `98d936832a7058a37f885d11964c59249e29c367`: version `252432039`, SHA-256 `b2f3b6c03780628250fb97bdccaf38e630024229d2da9227e9a729953ef507f1`. AAPT2 confirms that Add account references `org.microg.gms`, rather than the original system package. This APK and its hosted signing certificate are **not** the first release of the local update channel.
- [Runtime smoke-test scope and results](../provider-smoke/README.md) distinguish ordinary service binding and account-screen routing from end-to-end account sign-in or support for a specific third-party app.

### Local updater verification (2026-12-23)

- Windows JDK 17 and the prepared SDK 35 compiled the official upstream commit `998388eba3cc2e09deae4a5387c962e3fc6770e4` plus the reviewed account settings overlay using `update-local`. The resulting APK is `org.microg.gms`, version 252432038, SHA-256 `2f43878dd63aa04268788b7199ca3fe3bee88b631d1cebd64f7141929c5f3673`; its signer matches the independent Windows build. A second update command verified the receipt and APK and skipped compilation without changing their timestamps. All 23 helper tests passed.
- The exact local APK passed ordinary service binding and compiled Add account routing on Android 12L with both ReVanced and stock Google services absent. A negative control before installation failed for the expected reason. The application and test client ran as separate normal app UIDs. No root was used for these tests.
- [Independent GitHub Android 12 run](https://github.com/diaayousef2-cyber/GmsCore/actions/runs/51322828769) passed the same routing and binding checks on a clean AOSP emulator. Neither test proves account sign-in, Maps or other proprietary client compatibility.
