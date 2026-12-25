package com.subhamviky.e2a.managed;

/**
 * The provider ended the answer without completing it (failed, cancelled, cut off at the
 * token limit, a tool call this text-only contract cannot carry, ...). {@code LlmResponse}
 * holds only text and tokens, so an unfinished answer is never returned as a normal one;
 * the provider's own end-state word is kept in {@link #reason()}.
 */
public class ModelIncompleteException extends RuntimeException {

    private final String reason;

    public ModelIncompleteException(String provider, String model, String reason) {
        super(provider + " model " + model + " did not complete the answer (" + reason + ")");
        this.reason = reason;
    }

    /** The provider's end state, e.g. {@code max_tokens}, {@code failed}, {@code MAX_TOKENS}. */
    public String reason() {
        return reason;
    }
}
