package com.subhamviky.e2a.managed;

/**
 * The request deadline had already passed, so no model call was sent (or its answer
 * arrived after the deadline and was discarded). The deadline bounds every call.
 */
public class DeadlineExceededException extends RuntimeException {

    public DeadlineExceededException() {
        super("the request deadline has passed; no model call was sent");
    }
}
