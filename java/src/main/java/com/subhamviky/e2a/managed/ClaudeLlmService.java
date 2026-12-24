package com.subhamviky.e2a.managed;

import com.anthropic.client.AnthropicClient;
import com.anthropic.client.okhttp.AnthropicOkHttpClient;
import com.anthropic.core.RequestOptions;
import com.anthropic.models.messages.ContentBlock;
import com.anthropic.models.messages.Message;
import com.anthropic.models.messages.MessageCreateParams;
import com.anthropic.models.messages.OutputConfig;
import com.subhamviky.e2a.core.RequestContext;
import com.subhamviky.e2a.llm.LlmResponse;
import com.subhamviky.e2a.llm.LlmService;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * Claude through the official anthropic-java SDK. The client decides the platform:
 * {@link #bedrock()} (Amazon Bedrock, Messages-API endpoint, AWS credential chain) or any
 * other configured AnthropicClient (Claude Platform on AWS, tests). No sampling
 * parameters are sent; depth is the effort level ({@code reasoning_effort}).
 */
public final class ClaudeLlmService implements LlmService {

    private final AnthropicClient client;
    private final String defaultModel;

    public ClaudeLlmService(AnthropicClient client, String defaultModel) {
        this.client = client;
        this.defaultModel = defaultModel;
    }

    /** Claude on Amazon Bedrock (Mantle backend): region and credentials from the AWS chain. */
    public static ClaudeLlmService bedrock() {
        AnthropicClient client = AnthropicOkHttpClient.builder()
                .backend(com.anthropic.bedrock.backends.BedrockMantleBackend.fromEnv())
                .maxRetries(0)                       // E2A's resilience owns retries
                .build();
        return new ClaudeLlmService(client, ManagedSettings.get(null, "model_id", "LLM_MODEL_ID",
                "anthropic.claude-opus-5-5"));
    }

    @Override
    public LlmResponse infer(List<Map<String, String>> messages, RequestContext ctx) {
        Deadlines.check(ctx);
        Conversation c = Conversation.of(messages);
        String model = ManagedSettings.get(ctx, "model_id", "LLM_MODEL_ID", defaultModel);
        MessageCreateParams.Builder params = MessageCreateParams.builder()
                .model(model)
                .maxTokens(ManagedSettings.getInt(ctx, "max_output_tokens", "LLM_MAX_OUTPUT_TOKENS", 4096));
        if (!c.system().isBlank()) {
            params.system(c.system());
        }
        for (Map<String, String> turn : c.turns()) {
            String content = turn.getOrDefault("content", "");
            if (Conversation.isAssistant(turn)) {
                params.addAssistantMessage(content);
            } else {
                params.addUserMessage(content);
            }
        }
        String effort = ManagedSettings.get(ctx, "reasoning_effort", "LLM_REASONING_EFFORT", "medium");
        if ("minimal".equals(effort)) {
            effort = "low";                  // Claude has no "minimal" level (as in Python)
        }
        params.outputConfig(OutputConfig.builder().effort(OutputConfig.Effort.of(effort)).build());

        Long remaining = Deadlines.remainingMillis(ctx);
        RequestOptions options = remaining == null ? RequestOptions.none()
                : RequestOptions.builder().timeout(Duration.ofMillis(remaining)).build();
        Message message = client.messages().create(params.build(), options);
        Deadlines.check(ctx);
        String stop = message.stopReason().map(r -> r.asString()).orElse("");
        if ("refusal".equals(stop)) {
            throw new ModelRefusalException("anthropic", model);
        }
        if (!stop.isEmpty() && !"end_turn".equals(stop) && !"stop_sequence".equals(stop)) {
            // max_tokens, tool_use, pause_turn, model_context_window_exceeded, ...: the
            // text is half an answer (or none), never a completed one.
            throw new ModelIncompleteException("anthropic", model, stop);
        }
        String text = message.content().stream().filter(ContentBlock::isText)
                .map(b -> b.asText().text()).collect(Collectors.joining());
        int tokens = (int) (message.usage().inputTokens() + message.usage().outputTokens());
        return new LlmResponse(text, tokens);
    }
}
