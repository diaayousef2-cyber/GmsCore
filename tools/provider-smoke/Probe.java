// SPDX-License-Identifier: Apache-2.0
package io.github.diaayousef2.gmsprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.ActivityInfo;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.content.pm.ServiceInfo;
import android.content.pm.Signature;
import android.content.res.Resources;
import android.content.res.XmlResourceParser;
import android.os.Bundle;
import android.os.IBinder;
import android.os.Process;
import org.xmlpull.v1.XmlPullParser;
import java.io.FileInputStream;
import java.security.MessageDigest;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/** A permissionless client inspecting public package resources and the broker. No account access. */
public final class Probe extends Instrumentation {
    private static final String PROVIDER = "org.microg.gms";
    private static final String ACTION = "com.google.android.gms.location.places.GeoDataApi";
    private static final String SERVICE = "org.microg.gms.places.GeoDataService";
    private static final String BROKER = "com.google.android.gms.common.internal.IGmsServiceBroker";
    private static final String ANDROID_NS = "http://schemas.android.com/apk/res/android";
    private static final String LOGIN = "org.microg.gms.auth.login.LoginActivity";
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

    /** Parse the same installed XML intent used by the Add account row, not a substitute test intent. */
    private static ComponentName accountScreen(PackageManager pm, ApplicationInfo provider) throws Exception {
        Resources res = pm.getResourcesForApplication(provider);
        int xml = res.getIdentifier("preferences_accounts", "xml", provider.packageName);
        int title = res.getIdentifier("pref_add_account_summary", "string", provider.packageName);
        require(xml != 0 && title != 0, "Accounts settings resources missing");
        Intent rowIntent = null;
        int rows = 0, rowDepth = -1;
        try (XmlResourceParser parser = res.getXml(xml)) {
            int event;
            while ((event = parser.next()) != XmlPullParser.END_DOCUMENT) {
                if (event == XmlPullParser.END_TAG && parser.getDepth() == rowDepth) rowDepth = -1;
                if (event != XmlPullParser.START_TAG) continue;
                if ("Preference".equals(parser.getName()) &&
                        parser.getAttributeResourceValue(ANDROID_NS, "title", 0) == title) {
                    rows++;
                    rowDepth = parser.getDepth();
                } else if (rowDepth >= 0 && parser.getDepth() == rowDepth + 1 && "intent".equals(parser.getName())) {
                    require(rowIntent == null, "Ambiguous Add account intent");
                    rowIntent = Intent.parseIntent(res, parser, parser);
                }
            }
        }
        require(rows == 1 && rowIntent != null, "Expected exactly one Add account row with an intent");
        ComponentName target = rowIntent.getComponent();
        require(new ComponentName(provider.packageName, LOGIN).equals(target),
                "Add account points outside this provider or to an unexpected activity: " + target);
        ResolveInfo resolution = pm.resolveActivity(rowIntent, PackageManager.MATCH_DEFAULT_ONLY);
        ActivityInfo ai = resolution == null ? null : resolution.activityInfo;
        require(ai != null && provider.packageName.equals(ai.packageName) && LOGIN.equals(ai.name) && ai.enabled &&
                ai.applicationInfo.enabled && ai.applicationInfo.uid == provider.uid,
                "The Add account activity is missing, disabled, or owned by another app");
        return target;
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
        result.putString("accountScreen", accountScreen(pm, pi.applicationInfo).flattenToShortString());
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
