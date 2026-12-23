// SPDX-License-Identifier: Apache-2.0
package io.github.diaayousef2.gmsprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.content.pm.Signature;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Process;
import java.io.FileInputStream;
import java.security.MessageDigest;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** An unprivileged client instrumenting itself, not the provider. It only binds and identifies the broker. */
public final class Probe extends Instrumentation {
    private static final String PROVIDER = "org.microg.gms";
    private static final String ACTION = "com.google.android.gms.location.places.GeoDataApi";
    private static final String SERVICE = "org.microg.gms.places.GeoDataService";
    private static final String BROKER = "com.google.android.gms.common.internal.IGmsServiceBroker";
    private Bundle pins;

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        pins = arguments == null ? Bundle.EMPTY : arguments;
        start();
    }

    private static void require(boolean ok, String why) {
        if (!ok) throw new IllegalStateException(why);
    }

    private byte[] pin(String key) {
        String hex = pins.getString(key);
        if (hex == null || !hex.matches("[0-9a-fA-F]{64}")) {
            throw new IllegalArgumentException("Expected a SHA-256 fingerprint for " + key);
        }
        byte[] out = new byte[32];
        for (int i = 0; i < out.length; i++) out[i] = (byte) Integer.parseInt(hex.substring(i*2,i*2+2), 16);
        return out;
    }

    private PackageInfo identity(PackageManager pm, byte[] cert) throws Exception {
        PackageInfo pi = pm.getPackageInfo(PROVIDER, PackageManager.GET_SIGNING_CERTIFICATES);
        require(pi.applicationInfo != null && Process.isApplicationUid(Process.myUid())
                && Process.isApplicationUid(pi.applicationInfo.uid)
                && pi.applicationInfo.uid != Process.myUid(), "Expected separate application UIDs");
        require((pi.applicationInfo.flags & ApplicationInfo.FLAG_SYSTEM) == 0, "Provider is a system app");
        require(pi.signingInfo != null, "No OS signing information");
        Signature[] signers = pi.signingInfo.getApkContentsSigners();
        require(signers != null && signers.length == 1, "Unexpected signer count");
        byte[] actual = MessageDigest.getInstance("SHA-256").digest(signers[0].toByteArray());
        require(MessageDigest.isEqual(cert, actual), "Installed provider signer differs from the supplied APK");
        require(pi.splitNames == null || pi.splitNames.length == 0, "Expected the monolithic provider APK");
        return pi;
    }

    private void check(Bundle result) throws Exception {
        Context ctx = getTargetContext();
        PackageManager pm = ctx.getPackageManager();
        byte[] cert = pin("cert");
        PackageInfo pi;
        try {
            pi = identity(pm, cert);
        } catch (PackageManager.NameNotFoundException absent) {
            // Only initial lookup may satisfy the disposable emulator's absent-provider control.
            result.putString("failureReason", "provider_not_visible");
            throw absent;
        }
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (FileInputStream input = new FileInputStream(pi.applicationInfo.sourceDir)) {
            byte[] buffer = new byte[64 * 1024];
            int n;
            while ((n = input.read(buffer)) != -1) digest.update(buffer, 0, n);
        }
        require(MessageDigest.isEqual(pin("apk"), digest.digest()), "Installed APK differs from supplied APK");
        Intent search = new Intent(ACTION).setPackage(PROVIDER);
        List<ResolveInfo> endpoints = pm.queryIntentServices(search, 0);
        require(endpoints.size() == 1, "Expected one visible GeoData service, found " + endpoints.size());
        ServiceInfo si = endpoints.get(0).serviceInfo;
        require(si != null && PROVIDER.equals(si.packageName) && SERVICE.equals(si.name)
                && si.exported && si.enabled && si.applicationInfo.enabled, "Unexpected or disabled endpoint");
        final ComponentName expected = new ComponentName(PROVIDER, SERVICE);
        CompletableFuture<IBinder> connected = new CompletableFuture<>();
        ServiceConnection sc = new ServiceConnection() {
            @Override public void onServiceConnected(ComponentName component, IBinder binder) {
                if (!expected.equals(component) || binder == null) {
                    connected.completeExceptionally(new IllegalStateException("Unexpected binding"));
                } else connected.complete(binder);
            }
            @Override public void onNullBinding(ComponentName component) { gone(); }
            @Override public void onBindingDied(ComponentName component) { gone(); }
            @Override public void onServiceDisconnected(ComponentName component) { gone(); }
            private void gone() { connected.completeExceptionally(new IllegalStateException("Provider disconnected")); }
        };
        boolean bound = false;
        ExecutorService ipc = Executors.newSingleThreadExecutor(r -> {
            Thread t = new Thread(r, "broker-descriptor"); t.setDaemon(true); return t;
        });
        try {
            bound = ctx.bindService(new Intent(search).setComponent(expected), sc, Context.BIND_AUTO_CREATE);
            require(bound, "bindService returned false");
            IBinder service = connected.get(10, TimeUnit.SECONDS);
            String desc = ipc.submit(() -> service.pingBinder() ? service.getInterfaceDescriptor() : "")
                    .get(5, TimeUnit.SECONDS);
            require(BROKER.equals(desc), "Unexpected or dead broker");
            PackageInfo after = identity(pm, cert);
            require(after.lastUpdateTime == pi.lastUpdateTime
                    && after.applicationInfo.sourceDir.equals(pi.applicationInfo.sourceDir)
                    && after.getLongVersionCode() == pi.getLongVersionCode(), "Provider changed during probe");
            result.putString("component", expected.flattenToShortString());
            result.putString("descriptor", desc);
            result.putString("providerVersion", String.valueOf(pi.getLongVersionCode()));
            result.putString("clientUid", String.valueOf(Process.myUid()));
            result.putString("providerUid", String.valueOf(pi.applicationInfo.uid));
        } finally {
            ipc.shutdownNow();
            if (bound) ctx.unbindService(sc);
        }
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        int code = Activity.RESULT_CANCELED;
        try {
            check(result);
            result.putString("verdict", "PASS");
            code = Activity.RESULT_OK;
        } catch (Exception e) {
            result.putString("verdict", "FAIL");
            result.putString("detail", e.toString());
        } finally {
            finish(code, result);
        }
    }
}
