/*
 * SPDX-License-Identifier: Apache-2.0
 */
import org.microg.gms.ui.AccountVisibilityChoice;
import org.microg.gms.ui.AccountVisibilityChoice.Result;
import org.microg.gms.ui.AccountVisibilityChoice.State;

public final class AccountVisibilityChoiceTest {
    static final class Selected implements AccountVisibilityChoice.Store {
        State current, afterWrite;
        boolean allowWrite = true;
        int writes;
        Selected(State state) { current = state; }
        public State read() { return current; }
        public boolean writeUserVisible(boolean show) {
            writes++;
            if (!allowWrite) return false;
            current = afterWrite != null ? afterWrite : show ? State.USER_VISIBLE : State.USER_HIDDEN;
            return true;
        }
    }

    static void check(boolean ok, String message) {
        if (!ok) throw new AssertionError(message);
    }

    public static void main(String[] args) {
        for (State state : State.values()) {
            for (boolean show : new boolean[] {false, true}) {
                Selected selected = new Selected(state);
                Result result = AccountVisibilityChoice.apply(selected, show);
                boolean mutable = state == State.USER_VISIBLE || state == State.USER_HIDDEN;
                boolean noChange = mutable && (state == State.USER_VISIBLE) == show;
                check(result == (!mutable ? Result.UNCONFIRMED : noChange ? Result.UNCHANGED : Result.APPLIED),
                    "wrong result for " + state + " show=" + show);
                check(selected.writes == (mutable && !noChange ? 1 : 0), "unexpected write");
                if (mutable) check(AccountVisibilityChoice.apply(selected, show) == Result.UNCHANGED, "duplicate write");
            }
        }
        Selected mine = new Selected(State.USER_HIDDEN), another = new Selected(State.USER_HIDDEN);
        check(AccountVisibilityChoice.apply(mine, true) == Result.APPLIED, "grant");
        check(AccountVisibilityChoice.apply(mine, false) == Result.APPLIED, "revoke");
        check(mine.writes == 2 && another.writes == 0, "not isolated");
        mine.allowWrite = false;
        check(AccountVisibilityChoice.apply(mine, true) == Result.UNCONFIRMED, "framework refused");
        for (State result : State.values()) {
            Selected stale = new Selected(State.USER_HIDDEN);
            stale.afterWrite = result;
            check(AccountVisibilityChoice.apply(stale, true) == (result == State.USER_VISIBLE
                ? Result.APPLIED : Result.UNCONFIRMED), "read-back " + result);
        }
        System.out.println("Account visibility: all state transitions, repeat, revoke, isolation, refusal and read-back passed.");
    }
}
