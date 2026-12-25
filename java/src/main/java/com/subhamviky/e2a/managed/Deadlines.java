package com.subhamviky.e2a.managed;

import com.subhamviky.e2a.core.RequestContext;

/** The request deadline as the bound on one provider call (EMP-012). */
final class Deadlines {

    private Deadlines() {
    }

    /** Refuse before sending when the deadline has already passed. */
    static void check(RequestContext ctx) {
        if (ctx != null && ctx.expired()) {
            throw new DeadlineExceededException();
        }
    }

    /**
     * Milliseconds left for the provider call, to pass as the SDK request timeout, or
     * {@code null} when the request carries no deadline. Throws when already expired,
     * so a call is never sent with no time left.
     */
    static Long remainingMillis(RequestContext ctx) {
        check(ctx);
        if (ctx == null || ctx.deadline() == null) {
            return null;
        }
        return Math.max(1L, ctx.deadline().remainingMillis());
    }
}
