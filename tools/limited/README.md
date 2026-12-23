# Build upstream microG Limited Services

This helper builds the **existing upstream user flavor**, `org.microg.gms`. It does not edit upstream source, change any client package name, patch APKs, or relax signing or permission checks. It is **not** a replacement for `app.revanced.android.gms`: clients already configured for ReVanced do not automatically discover this different package. Upstream calls Limited Services a development preview for cooperating clients using microG libraries, not a universal provider for Google apps. Some client libraries still don't discover this flavor. [Upstream releases](https://github.com/microg/GmsCore/releases) · [Client-library limitation](https://github.com/microg/GmsCore/issues/3367#issuecomment-4226713267).

## Windows (PowerShell)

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

Pushing to the fork's `reviewer/limited-preview` branch runs **Build upstream Limited Services preview** against the then-current official upstream master. It records the resolved commit, not just the moving branch name. Manual **Run workflow** also accepts a release tag or a full commit from upstream master history once the workflow is available on the default branch. It uses read-only repository permissions. The downloadable artifact contains the APK and receipt. No scheduled sync, releases, or changes to upstream.

```powershell
python -B -m unittest discover -s tools/limited -v
python tools/limited/build.py verify "D:\downloads\org.microg.gms-user.apk" --build-tools "$env:ANDROID_HOME\build-tools\35.0.0"
```

`verify` checks the supplied APK only; it does not claim it was built from a particular source commit. Compare its digest to the relevant release or build receipt. For an optional on-device test of ordinary service discovery and binding from a separate app, see the [provider smoke test](../provider-smoke/README.md). Neither test establishes that proprietary clients work.

## Validation on Windows (2026-12-23)

- Source baseline: upstream master `998388eba3cc2e09deae4a5387c962e3fc6770e4`, release `v0.3.19.252432`.
- Eight helper unit tests passed. Actual Gradle task enumeration selected `:play-services-core:assembleMapboxUserDebug`; isolated output directory was verified with the actual Gradle init hook.
- Verified upstream's existing `org.microg.gms-252432038-user.apk` using Android SDK apksigner and aapt2; API 19 minimum, target 29, version code 252432038. SHA-256 `bfe4eac26cd3c470bfe798a262a1011d8a7124c4da9574abda04be55db246d2d` matches the official release digest.
- On Windows, `build-upstream` cloned and resolved the exact upstream tag but stopped before compilation because Build-Tools 35.0.0 was not installed and its SDK license was not accepted. No newly compiled provider APK or runtime compatibility is claimed.
- The optional separate provider-binding smoke-test APK compiled and passed signature checks on Windows. Its wrong-provider fixture was rejected before ADB access. No Android 12 emulator was attached, so ordinary service binding remains unverified. No physical device was changed.

The first GitHub run (51276777658) successfully compiled the APK; its subsequent validator failed because newer AAPT2 emits `minSdkVersion` rather than `sdkVersion`. Both real AAPT2 forms are now recognized, with conflicting, duplicate and incompatible bounds still rejected. All ten helper unit tests pass on Windows. The new dependent Android 12 AOSP job uses the same run's verified APK and the permissionless probe; runtime test results are pending.

GitHub run 51279176267 completed the provider build. The exact APK was saved locally after validating the archive digest, embedded receipt, APK SHA-256 (`61372f2e91e9317a739999bdb583829864637b0ea78ad7fd9e5eef7c71119be4`), signature and package/SDK metadata. The Android test runner stopped before device installation because `sdkmanager` was not on PATH. The workflow now locates the SDK explicitly under the documented runner locations and preserves a setup-failure receipt. A fresh ordinary service-binding test is still required; no Google app compatibility is established.
