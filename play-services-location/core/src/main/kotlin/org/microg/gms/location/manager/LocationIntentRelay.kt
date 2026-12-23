/*
 * SPDX-License-Identifier: Apache-2.0
 */

package org.microg.gms.location.manager

/** Runs entirely on the service main thread. Each bind has a distinct callback token. */
internal class LocationIntentRelay<T : Any>(
    private val bind: (Any) -> Boolean,
    private val unbind: () -> Unit,
    private val schedule: (Long, () -> Unit) -> (() -> Unit),
    private val isFix: (T) -> Boolean,
    private val idle: (discarded: Int) -> Unit,
) {
    private val queue = ArrayDeque<T>()
    private var active: Any? = null
    private var cancelTimer: (() -> Unit)? = null
    private var attempts = 0
    private var discarded = 0
    val isIdle: Boolean get() = queue.isEmpty()

    fun submit(item: T) {
        if (queue.size >= CAPACITY) {
            // Prefer dropping an old live fix to dropping a pending-request cache snapshot.
            val oldFix = queue.indexOfFirst(isFix)
            discarded++
            if (oldFix >= 0) queue.removeAt(oldFix)
            else if (isFix(item)) return
            else queue.removeFirst()
        }
        queue.addLast(item)
        if (active == null && cancelTimer == null) connect()
    }

    private fun connect() {
        val token = Any()
        active = token
        attempts++
        if (!bind(token)) {
            failed(token)
        } else if (active === token) {
            // An accepted bind is not a promise that Android will deliver a callback.
            timer(BIND_TIMEOUT_MS) { failed(token) }
        }
    }

    fun connected(token: Any, send: (T) -> Boolean) {
        if (active !== token) return
        while (queue.isNotEmpty()) {
            if (!send(queue.first())) {
                failed(token)
                return
            }
            queue.removeFirst()
        }
        finish()
    }

    fun failed(token: Any) {
        if (active !== token) return
        if (attempts >= MAX_ATTEMPTS) {
            finish()
        } else {
            release()
            timer(RETRY_DELAY_MS) { connect() }
        }
    }

    private fun timer(delay: Long, action: () -> Unit) {
        cancelTimer = schedule(delay) {
            cancelTimer = null
            action()
        }
    }

    private fun release() {
        cancelTimer?.invoke()
        cancelTimer = null
        if (active != null) {
            active = null
            unbind()
        }
    }

    private fun finish() {
        val lost = discarded + queue.size
        close()
        idle(lost)
    }

    fun close() {
        release()
        queue.clear()
        attempts = 0
        discarded = 0
    }

    private companion object {
        const val CAPACITY = 32
        const val MAX_ATTEMPTS = 2
        const val RETRY_DELAY_MS = 1_000L
        const val BIND_TIMEOUT_MS = 10_000L
    }
}
