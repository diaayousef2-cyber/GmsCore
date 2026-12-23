/*
 * SPDX-License-Identifier: Apache-2.0
 */
package org.microg.gms.location.manager

import org.junit.Assert.*
import org.junit.Test

class LocationIntentRelayTest {
    private class Fixture {
        class Timer(val delay: Long, val action: () -> Unit)
        var accepted = true
        var releases = 0
        val timers = mutableListOf<Timer>()
        val attempts = mutableListOf<Any>()
        val completed = mutableListOf<Int>()
        val delivered = mutableListOf<String>()
        val relay = LocationIntentRelay<String>(
            bind = { attempts.add(it); accepted },
            unbind = { releases++ },
            schedule = { delay, action ->
                val timer = Timer(delay, action)
                timers.add(timer)
                val cancel: () -> Unit = { timers.remove(timer) }
                cancel
            },
            isFix = { it.startsWith("fix") },
            idle = { completed.add(it) }
        )
        fun advance() = timers.removeAt(0).action()
        fun deliver(token: Any = attempts.last()) = relay.connected(token) { delivered.add(it) }
    }

    @Test fun rejectedBindRetriesOnceAndDrainsInOrder() = with(Fixture()) {
        accepted = false
        relay.submit("cache")
        relay.submit("fix-A")
        assertEquals(1, attempts.size)
        assertEquals(1_000L, timers.single().delay)
        accepted = true
        advance()
        deliver()
        assertEquals(listOf("cache", "fix-A"), delivered)
        assertEquals(listOf(0), completed)
        assertEquals(2, releases)
        assertTrue(timers.isEmpty())
    }

    @Test fun persistentFailureStopsAndNextStartCanRecover() = with(Fixture()) {
        accepted = false
        repeat(100) { relay.submit("fix-$it") }
        advance()
        assertEquals(2, attempts.size)
        assertEquals(listOf(100), completed)
        assertTrue(relay.isIdle)
        assertTrue(timers.isEmpty())
        accepted = true
        relay.submit("new")
        deliver()
        assertEquals(listOf("new"), delivered)
        assertEquals(listOf(100, 0), completed)
    }

    @Test fun noCallbackTimesOutAndLateCallbackCannotConsumeNextBind() = with(Fixture()) {
        relay.submit("fix-A")
        val stale = attempts.single()
        assertEquals(10_000L, timers.single().delay)
        advance() // bind timed out
        advance() // retry
        deliver(stale)
        relay.failed(stale)
        assertTrue(delivered.isEmpty())
        assertEquals(1, releases)
        deliver()
        assertEquals(listOf("fix-A"), delivered)
        assertEquals(2, releases)
        assertTrue(timers.isEmpty())
    }

    @Test fun lostConnectionRetriesOnlyUnsentTail() = with(Fixture()) {
        listOf("A", "B", "C").forEach(relay::submit)
        relay.connected(attempts.single()) { it != "B" && delivered.add(it) }
        advance()
        deliver()
        assertEquals(listOf("A", "B", "C"), delivered)
        assertEquals(listOf(0), completed)
    }

    @Test fun nullOrDeadBindingRetriesWithoutWaitingForItsTimeout() = with(Fixture()) {
        relay.submit("cache")
        val first = attempts.single()
        relay.failed(first) // onNullBinding and onBindingDied use this callback
        relay.failed(first) // a second callback must not schedule another timer
        assertEquals(1_000L, timers.single().delay)
        advance()
        deliver()
        assertEquals(listOf("cache"), delivered)
        assertEquals(listOf(0), completed)
        assertTrue(timers.isEmpty())
    }

    @Test fun burstKeepsCacheAndNewestFixesInOrder() = with(Fixture()) {
        relay.submit("cache")
        repeat(200) { relay.submit("fix-$it") }
        deliver()
        assertEquals(listOf("cache") + (169..199).map { "fix-$it" }, delivered)
        assertEquals(listOf(169), completed)
    }

    @Test fun destroyReleasesBindAndCancelsRetryWithoutOldCallbacksRevivingIt() = with(Fixture()) {
        relay.submit("fix")
        val stale = attempts.single()
        relay.failed(stale)
        assertFalse(timers.isEmpty())
        relay.close()
        assertTrue(timers.isEmpty())
        relay.failed(stale)
        deliver(stale)
        assertTrue(delivered.isEmpty())
        assertTrue(completed.isEmpty())
        assertEquals(1, releases)
    }

    @Test fun destroyWhileBoundReleasesOnceAndIgnoresLateConnection() = with(Fixture()) {
        relay.submit("fix")
        val active = attempts.single()
        relay.close()
        deliver(active)
        relay.close()
        assertTrue(timers.isEmpty())
        assertTrue(delivered.isEmpty())
        assertEquals(1, releases)
    }
}
