package com.subhamviky.e2a.managed;

import com.openai.client.OpenAIClient;
import com.openai.client.okhttp.OpenAIOkHttpClient;
import com.openai.core.RequestOptions;
import com.openai.models.Reasoning;
import com.openai.models.ReasoningEffort;
import com.openai.models.responses.EasyInputMessage;
import com.openai.models.responses.Response;
import com.openai.models.responses.ResponseCreateParams;
import com.openai.models.responses.ResponseInputItem;
import com.subhamviky.e2a.core.RequestContext;
import com.subhamviky.e2a.llm.LlmResponse;
import com.subhamviky.e2a.llm.LlmService;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * OpenAI models on Azure AI Foundry through the official openai-java SDK and the Azure
 * v1 API ({@code https://<resource>.openai.azure.com/openai/v1}, deployment name as model),
 * and Grok models of SpaceXSI over the same wire: on the Grok API and in Microsoft Foundry.
 */
public final class OpenAiResponsesLlmService implements LlmService {

    private final OpenAIClient client;
    private final String defaultModel;
    private final String provider;
    private final String highestEffort;

    public OpenAiResponsesLlmService(OpenAIClient client, String defaultModel) {
        this(client, defaultModel, "openai", "high");
    }

    private OpenAiResponsesLlmService(OpenAIClient client, String defaultModel, String provider, String highestEffort) {
        this.client = client;
        this.defaultModel = defaultModel;
        this.provider = provider;
        this.highestEffort = highestEffort;
    }

    /** Grok over this wire. {@code highestEffort} is what E2A's "max" becomes: xhigh, or high in Foundry. */
    public static OpenAiResponsesLlmService grok(OpenAIClient client, String defaultModel, String highestEffort) {
        return new OpenAiResponsesLlmService(client, defaultModel, "grok", highestEffort);
    }

    /** The Grok API; the key comes from XAI_API_KEY. */
    public static OpenAiResponsesLlmService grokApi() {
        String key = ManagedSettings.get(null, "grok_api_key", "XAI_API_KEY", "");
        if (key.isBlank()) {
            throw new IllegalStateException("XAI_API_KEY is not set: the Grok API needs an API key");
        }
        OpenAIClient client = OpenAIOkHttpClient.builder()
                .baseUrl(ManagedSettings.get(null, "grok_api_base_url", "GROK_API_BASE_URL", "https://api.grok.com/v1"))
                .apiKey(key)
                .maxRetries(0)
                .build();
        return grok(client, ManagedSettings.get(null, "model_id", "LLM_MODEL_ID", "grok-4.7"), "xhigh");
    }

    /** Grok in Microsoft Foundry: the endpoint and key variables of {@link #azure()}, a Grok deployment. */
    public static OpenAiResponsesLlmService grokAzure() {
        return grok(azureClient(), ManagedSettings.get(null, "model_id", "LLM_MODEL_ID", "grok-4.7"), "high");
    }

    /** Azure OpenAI v1 endpoint; the key comes from AZURE_OPENAI_API_KEY (Entra ID in production). */
    public static OpenAiResponsesLlmService azure() {
        return new OpenAiResponsesLlmService(azureClient(), ManagedSettings.get(null, "model_id", "LLM_MODEL_ID", "gpt-5"));
    }

    private static OpenAIClient azureClient() {
        String endpoint = ManagedSettings.get(null, "azure_openai_endpoint", "AZURE_OPENAI_ENDPOINT", "");
        return OpenAIOkHttpClient.builder()
                .baseUrl(endpoint.replaceAll("/+$", "") + "/openai/v1")
                .apiKey(ManagedSettings.get(null, "azure_openai_api_key", "AZURE_OPENAI_API_KEY", ""))
                .maxRetries(0)
                .build();
    }

    @Override
    public LlmResponse infer(List<Map<String, String>> messages, RequestContext ctx) {
        Deadlines.check(ctx);
        Conversation c = Conversation.of(messages);
        List<ResponseInputItem> input = new ArrayList<>();
        for (Map<String, String> turn : c.turns()) {
            input.add(ResponseInputItem.ofEasyInputMessage(EasyInputMessage.builder()
                    .role(Conversation.isAssistant(turn) ? EasyInputMessage.Role.ASSISTANT : EasyInputMessage.Role.USER)
                    .content(turn.getOrDefault("content", ""))
                    .build()));
        }
        String model = ManagedSettings.get(ctx, "model_id", "LLM_MODEL_ID", defaultModel);
        String effort = ManagedSettings.get(ctx, "reasoning_effort", "LLM_REASONING_EFFORT", "medium");
        if ("max".equals(effort)) {
            effort = highestEffort;          // E2A's "max" is the top documented level (as in Python)
        } else if ("minimal".equals(effort) && "grok".equals(provider)) {
            effort = "low";                  // Grok's lowest level
        }
        ResponseCreateParams.Builder params = ResponseCreateParams.builder()
                .model(model)
                .inputOfResponse(input)
                .store(false)
                .maxOutputTokens(ManagedSettings.getInt(ctx, "max_output_tokens", "LLM_MAX_OUTPUT_TOKENS", 4096))
                .reasoning(Reasoning.builder().effort(ReasoningEffort.of(effort)).build());
        if (!c.system().isBlank()) {
            params.instructions(c.system());
        }
        Long remaining = Deadlines.remainingMillis(ctx);
        RequestOptions options = remaining == null ? RequestOptions.none()
                : RequestOptions.builder().timeout(Duration.ofMillis(remaining)).build();
        Response response = client.responses().create(params.build(), options);
        Deadlines.check(ctx);
        String status = response.status().map(s -> s.asString()).orElse("");
        String incomplete = response.incompleteDetails()
                .flatMap(d -> d.reason()).map(r -> r.asString()).orElse("");
        if ("content_filter".equals(incomplete)) {
            throw new ModelRefusalException(provider, model);
        }
        if (!status.isEmpty() && !"completed".equals(status)) {
            // failed, cancelled, incomplete, queued, in_progress: no finished answer.
            throw new ModelIncompleteException(provider, model,
                    incomplete.isEmpty() ? status : status + ": " + incomplete);
        }
        if (response.error().isPresent()) {
            throw new ModelIncompleteException(provider, model,
                    "error: " + response.error().get().code().asString());
        }
        StringBuilder text = new StringBuilder();
        response.output().forEach(item -> item.message().ifPresent(m -> m.content().forEach(part -> {
            part.outputText().ifPresent(t -> text.append(t.text()));
            part.refusal().ifPresent(r -> {
                throw new ModelRefusalException(provider, response.model().toString());
            });
        })));
        int tokens = response.usage().map(u -> (int) u.totalTokens()).orElse(0);
        return new LlmResponse(text.toString(), tokens);
    }
}
