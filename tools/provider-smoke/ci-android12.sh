#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Ephemeral GitHub-hosted Linux runner ONLY. No privileged Android operations.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_OS:-} == Linux && -n ${RUNNER_TEMP:-} ]]
cd "$(git rev-parse --show-toplevel)"
results="$PWD/smoke-results"
mkdir -p "$results"
provider="dist/org.microg.gms-user-debug.apk"
receipt="dist/build-info.json"
serial=emulator-5554
image='system-images;android-31;default;x86_64'
tools="$ANDROID_HOME/platform-tools"
emulator="$ANDROID_HOME/emulator/emulator"
adb="$tools/adb"
avd=limited-aosp31
device() { timeout 60s "$adb" -s "$serial" "$@"; }
fail() { echo "FAIL: $*" >&2; exit 1; }

# Verify repository build output, not a release APK of the same name/version.
hash=$(jq -er 'select(.package=="org.microg.gms" and .buildType=="debug" and .artifact=="org.microg.gms-user-debug.apk") | .apkSha256 | select(test("^[0-9a-f]{64}$"))' "$receipt")
printf '%s  %s\n' "$hash" "$provider" | sha256sum --check
cp "$receipt" "$results/build-info.json"
[[ -c /dev/kvm ]] || fail 'No KVM device on CI host'
# Narrow access to this fresh runner user, not world-writable KVM.
if ! [[ -r /dev/kvm && -w /dev/kvm ]]; then sudo chown "$(id -u)" /dev/kvm; fi
export ANDROID_AVD_HOME
ANDROID_AVD_HOME=$(mktemp -d "$RUNNER_TEMP/limited-avd.XXXXXX")
timeout 20s "$adb" start-server
timeout 10s "$adb" devices > "$ANDROID_AVD_HOME/devices"
if grep -q "^$serial[[:space:]]" "$ANDROID_AVD_HOME/devices"; then fail "Serial already in use"; fi
timeout 60s avdmanager create avd -n "$avd" -k "$image" <<<no
"$emulator" -avd "$avd" -port 5554 -accel on -gpu software -no-audio -no-window \
    -no-boot-anim -no-snapshot -cores 2 -memory 2048 >"$ANDROID_AVD_HOME/emulator.log" 2>&1 &
pid=$!
cleanup() {
    status=$?
    if ((status != 0)); then
        # This fresh device contains only the probe and upstream provider. Do not dump credentials/logcat broadly.
        timeout 5s "$adb" -s "$serial" logcat -d -b crash -t 120 >"$results/crash.txt" 2>/dev/null || :
        tail -n 25 "$ANDROID_AVD_HOME/emulator.log" >&2 || :
    fi
    kill "$pid" 2>/dev/null || :
}
trap cleanup EXIT
deadline=$((SECONDS+240))
boot=
while (( SECONDS < deadline )); do
    kill -0 "$pid" 2>/dev/null || fail "Emulator exited before boot"
    boot=$(timeout 4s "$adb" -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r') || :
    [[ $boot == 1 ]] && break
    sleep 2
done
[[ $boot == 1 ]] || fail "Android did not boot in time"
device emu avd name | tr -d '\r' > "$ANDROID_AVD_HOME/avd-name"
grep -Fxq "$avd" "$ANDROID_AVD_HOME/avd-name" || fail "Unexpected AVD"
api=$(device shell getprop ro.build.version.sdk | tr -d '\r')
abi=$(device shell getprop ro.product.cpu.abi | tr -d '\r')
fingerprint=$(device shell getprop ro.build.fingerprint | tr -d '\r')
[[ $api == 31 && $abi == x86_64 && -n $fingerprint ]] || fail "Not Android 12 / x86_64"
device shell pm list packages -u --user 0 | tr -d '\r' > "$ANDROID_AVD_HOME/packages"
grep -Fxq 'package:android' "$ANDROID_AVD_HOME/packages" || fail "Package manager not ready"
if grep -Eq '^package:(com\.google\.android\.(gms|gsf|gsf\.login)|com\.android\.vending|org\.microg\.gms|app\.revanced\.android\.gms)$' "$ANDROID_AVD_HOME/packages"; then
    fail "Unexpected services or store package on baseline image"
fi
printf 'image=%s\nsdk=%s\nabi=%s\nfingerprint=%s\nGoogle Play services, framework, store and tested provider absent at baseline.\n' \
    "$image" "$api" "$abi" "$fingerprint" | tee "$results/device.txt"
run_probe() {
    python3 tools/provider-smoke/probe.py run --serial "$serial" --build-tools 34.0.0 --provider-apk "$provider" "$@"
}
status=0
run_probe --install-probe >"$results/absent.txt" 2>&1 || status=$?
cat "$results/absent.txt"
[[ $status == 1 ]] || fail "Absent provider did not produce the expected probe failure"
for line in 'INSTRUMENTATION_RESULT: verdict=FAIL' 'INSTRUMENTATION_RESULT: failureReason=provider_not_visible' 'INSTRUMENTATION_CODE: 0'; do
    grep -Fxq "$line" "$results/absent.txt" || fail "Absent control failed for a different reason: $line"
done

# No -g, system install, override, package replacement, or security settings changes.
device install --no-streaming "$provider" | tee "$results/install.txt"
run_probe 2>&1 | tee "$results/bound.txt"
echo 'PASS: absent-provider control, installed Add account preference routing, and normal-user broker binding on API 31.' | tee "$results/result.txt"
