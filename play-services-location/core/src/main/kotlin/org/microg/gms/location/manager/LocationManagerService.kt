/*
 * SPDX-FileCopyrightText: 2026 microG Project Team
 * SPDX-License-Identifier: Apache-2.0
 */

package org.microg.gms.location.manager

import android.app.Service
import android.content.ComponentName
import android.content.Intent
import android.content.ServiceConnection
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Log
import org.microg.gms.common.IIntentMessenger

class LocationManagerService : Service() {
    private val handler = Handler(Looper.getMainLooper())
    private var activeConnection: ServiceConnection? = null
    private var lastStartId = 0
    private val relay: LocationIntentRelay<Intent> = LocationIntentRelay(
        bind = ::bindInternal,
        unbind = {
            val old = activeConnection
            activeConnection = null
            if (old != null) {
                try {
                    unbindService(old)
                } catch (_: IllegalArgumentException) {
                    // A rejected bind may not have a connection registered with Android.
                }
            }
        },
        schedule = { delay, action ->
            val task = Runnable { action() }
            handler.postDelayed(task, delay)
            val cancel: () -> Unit = { handler.removeCallbacks(task) }
            cancel
        },
        isFix = { it.action == ACTION_REPORT_LOCATION },
        idle = { discarded ->
            if (discarded > 0) Log.w(TAG, "Location relay dropped $discarded undeliverable intents")
            stopSelfResult(lastStartId)
        }
    )

    private fun bindInternal(token: Any): Boolean {
        val connection = object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName?, service: IBinder?) {
                val messenger = IIntentMessenger.Stub.asInterface(service)
                if (messenger == null) {
                    relay.failed(token)
                    return
                }
                relay.connected(token) { intent ->
                    try {
                        messenger.sendIntent(intent)
                        true
                    } catch (e: Exception) {
                        Log.w(TAG, "Location relay could not forward an intent", e)
                        false
                    }
                }
            }

            override fun onServiceDisconnected(name: ComponentName?) = relay.failed(token)
            override fun onBindingDied(name: ComponentName?) = relay.failed(token)
            override fun onNullBinding(name: ComponentName?) = relay.failed(token)
        }
        activeConnection = connection
        val target = Intent(this, GoogleLocationManagerService::class.java)
            .setAction(GoogleLocationManagerService.ACTION_BIND_INTERNAL)
        return try {
            bindService(target, connection, BIND_AUTO_CREATE)
        } catch (e: RuntimeException) {
            Log.w(TAG, "Location relay could not bind", e)
            false
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStartId = startId
        if (intent != null) relay.submit(intent)
        else if (relay.isIdle) stopSelfResult(startId)
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        relay.close()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? {
        return null
    }

    companion object {
        const val ACTION_REPORT_LOCATION = "org.microg.gms.location.manager.ACTION_REPORT_LOCATION"
    }
}
