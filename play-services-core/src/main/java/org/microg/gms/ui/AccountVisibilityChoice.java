/*
 * SPDX-License-Identifier: Apache-2.0
 */
package org.microg.gms.ui;

/** No storage of its own. The authenticator's Android account manager is the only source of truth. */
public final class AccountVisibilityChoice {
    private AccountVisibilityChoice() {}

    public enum State { USER_HIDDEN, USER_VISIBLE, FIXED_HIDDEN, FIXED_VISIBLE, UNAVAILABLE }
    public enum Result { APPLIED, UNCHANGED, UNCONFIRMED }

    public interface Store {
        /** UNAVAILABLE if the account disappeared or the installed app no longer matches the selection. */
        State read();
        boolean writeUserVisible(boolean visible);
    }

    /** Called only from the confirmation action, never while enumerating or displaying accounts. */
    public static Result apply(Store selected, boolean show) {
        State previous = selected.read();
        State desired = show ? State.USER_VISIBLE : State.USER_HIDDEN;
        if (previous == desired) return Result.UNCHANGED;
        if (previous != State.USER_VISIBLE && previous != State.USER_HIDDEN) return Result.UNCONFIRMED;
        if (!selected.writeUserVisible(show)) return Result.UNCONFIRMED;
        return selected.read() == desired ? Result.APPLIED : Result.UNCONFIRMED;
    }
}
