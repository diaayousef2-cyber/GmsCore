# Android 12: ordinary provider-binding and Settings routing smoke test

This optional test is for upstream **Limited Services** (`org.microg.gms`). It uses a separate, permissionless Android test app. No source or binary changes to GmsCore or a client app are involved. The probe is *not* a converter or a Google app.

It checks that the installed, user-space provider is the exact monolithic APK you supply: Android's current signing certificate and the installed base APK's SHA-256 must match. It resolves the published Places GeoData action in that package and binds explicitly to `org.microg.gms.places.GeoDataService` from a different app UID. It verifies that the Binder responds and identifies the expected `IGmsServiceBroker` interface, then unbinds. The manifest contains an exact package visibility query, not a broad package-list permission. It does not request a location, contact Google, access accounts, perform a Places query, or change platform authorization.

The probe also reads the installed provider's accounts preference XML. It locates the Add account row by its title resource (not its translated text), uses Android's own preference intent parser to resolve the compiled target, and checks that PackageManager resolves it to an enabled `org.microg.gms/.auth.login.LoginActivity` owned by that provider's UID. Hard-coding another package is a failure even if that package is also installed. The probe does **not** launch the activity or read account data.

**PASS means the Add account row resolves to the provider's activity and discovery and binding succeeded for this one service.** It does not establish that the screen renders or login succeeds, data-plane API behavior, compatibility with an existing Google/ReVanced client, or feature parity with another distribution. If a particular APK expects a different package or authority it may not see this provider.

## Windows / PowerShell

Requires Python 3.8+, JDK 17, Android SDK Platform 35 and Build-Tools 34+; Platform-Tools (adb) are needed only to run. Set `ANDROID_HOME` and `JAVA_HOME`, or pass `--sdk` / `--jdk` after the subcommand. SDKs in paths with spaces are supported. No Gradle project, Maven downloads, special ADB permissions, root or Google account needed.

From the repository root:

```powershell
py -3 tools/provider-smoke/probe.py build
```

Result: `build/provider-smoke/provider-smoke.apk`. This produces a test-only APK locally, checks its package, lack of requested permissions and Android signature, and prints its hash. A distinct, disposable test key stays under that ignored build folder so *this probe only* can receive a repeat install on the same development setup. Do not use it for signing the provider or a release. If you remove this test key later, Android may refuse a test-app update; the script never uninstalls anything.

## Run on a chosen test device

1. Use an Android 12 test device/emulator you control. The supplied provider APK must already be installed as a normal user app there. Keep a trusted local copy of that same APK. Do not uninstall a working provider just to run this probe.
2. Find the permitted test serial using `adb devices`, not a device IP guessed from the network. The script requires an explicit serial and does not search or pair with devices.
3. Replace the example serial and APK path. `--install-probe` installs only the test APK built above. Omit it on subsequent runs when the probe is already installed. No permission grants, uninstall, or provider installation are performed.

```powershell
py -3 tools/provider-smoke/probe.py run --serial "emulator-5554" --provider-apk "C:\path\to\org.microg.gms-user.apk" --install-probe
if ($LASTEXITCODE -ne 0) { throw "Provider and account-screen checks did not pass." }
```

If adb is not under the SDK's `platform-tools`, pass `--adb "C:\path\to\adb.exe"`. Pass `--build-tools 34.0.0` to select a specific installed version. Do **not** supply an APK from an untrusted source as your identity reference. The tool verifies its APK signature but does not decide whose key you should trust.

A pass requires explicit `verdict=PASS` and successful instrumentation completion. Unavailable provider, mismatched signer or bytes, more than one matching service, different component or Binder interface, missing test app, denied access and timeouts all fail; no fallback or permission changes are attempted. On a disposable emulator, run once with the provider absent (keep the trusted reference APK on the host): the test must fail. Installing the exact provider there and rerunning must pass before claiming runtime support. For version mismatch, supply a different trusted build while leaving the original installed; the test must fail, even if the signer is identical.

The test app can be removed explicitly from the selected test device: `adb -s emulator-5554 uninstall io.github.diaayousef2.gmsprobe`. This is never automatic and does not touch provider data.

## GitHub Actions Android 12 device test

After **Build upstream Limited Services preview** verifies its APK, its **Android 12 AOSP / ordinary service binding** job downloads that same run's artifact, verifies the APK against its build receipt and starts a fresh API 31 AOSP x86_64 emulator with hardware acceleration. No Google services, store, or provider may be present at baseline. It first requires the probe to fail specifically because the provider is absent. It then installs the exact APK as an ordinary user app, with no elevated Android permissions, and requires a successful connection through the same probe.

Open the run's **android12-binding-evidence** artifact for the build receipt, image fingerprint, expected negative control, install output, resolved `accountScreen` component, and positive Binder result with caller and provider UIDs. Earlier runs without an `accountScreen` result tested only the Binder, not the Settings regression. A green build without a green Android job is not runtime verification. No user device, proprietary app, Google account or sign-in is used.

## Protocol references

- [Upstream GeoData service declaration](https://github.com/microg/GmsCore/blob/998388eba3cc2e09deae4a5387c962e3fc6770e4/play-services-core/src/main/AndroidManifest.xml#L251-L256)
- [Implementation and base class](https://github.com/microg/GmsCore/blob/998388eba3cc2e09deae4a5387c962e3fc6770e4/play-services-core/src/main/java/org/microg/gms/places/GeoDataService.java), [Binder returned by onBind](https://github.com/microg/GmsCore/blob/998388eba3cc2e09deae4a5387c962e3fc6770e4/play-services-base/core/src/main/java/org/microg/gms/BaseService.java#L60-L65)

If upstream changes its service contract, investigate a failure and review these references before changing the test. Do not loosen identity checks merely to get a pass.

### Actual Android 12 runtime result (2026-12-23)

The exact APK from public GitHub [run 51279176267](https://github.com/diaayousef2-cyber/GmsCore/actions/runs/51279176267) (`61372f2e91e9317a739999bdb583829864637b0ea78ad7fd9e5eef7c71119be4`, version 252432038) passed the ordinary service-binding smoke test on a fresh official AOSP API 31 x86_64 emulator on Windows. Shell UID was 2000 (not root); airplane mode and Wi-Fi off. Google Play packages and both microG provider IDs were absent at baseline. Negative control reported `provider_not_visible`, `FAIL`, code 0. After installing the exact APK the separate permissionless client UID 10105 successfully bound provider UID 10106, `org.microg.gms/.places.GeoDataService`, and the live Binder returned `com.google.android.gms.common.internal.IGmsServiceBroker`; positive verdict `PASS`, code -1. No Google login, proprietary app execution, car or existing AVD changes. This proves ordinary discovery and binding for this endpoint only, not Google Maps or other clients. The hosted emulator rerun remains separate and may have infrastructure limitations.

The combined routing/binding probe also passed on the existing root-capable Android 12L/API 32 emulator (ADB shell UID 2000, no elevated commands). For the corrected `org.microg.gms` version 252432039, APK SHA-256 `b2f3b6c03780628250fb97bdccaf38e630024229d2da9227e9a729953ef507f1`, the Add account row resolved to `org.microg.gms/.auth.login.LoginActivity`. The ordinary client (UID 10065) bound the same provider (UID 10235) and obtained the expected GeoData broker descriptor. Only the test client was installed and removed. Another provider was already present on this emulator; this result deliberately checks the selected package, not its absence or successful account sign-in. Inspection of the earlier uncorrected APK showed the same preference hard-coded to `com.google.android.gms`.

A separate clean run on that API 32 emulator tested the Windows `update-local` output from upstream `998388eba3cc2e09deae4a5387c962e3fc6770e4` (`v0.3.19.252432`, version code 252432038; APK SHA-256 `2f43878dd63aa04268788b7199ca3fe3bee88b631d1cebd64f7141929c5f3673`). Neither provider nor stock Google Play services, GSF, Google Login Service or Play Store was installed for user 0 at baseline. The absent control failed specifically with `provider_not_visible`. After an ordinary install of only this provider, its own Add account target resolved and an unprivileged test client (UID 10236) bound its GeoData broker (provider UID 10237), with no ReVanced provider present. Instrumentation returned `PASS`, code `-1`. The test client was removed; the local provider stayed installed. No credentials were used and no third-party client was tested.
