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
 * v1 API ({@code https://<resource>.openai.azure.com/openai/v1}, deployment name as model).
 */
public final class OpenAiResponsesLlmService implements LlmService {

    private final OpenAIClient client;
    private final String defaultModel;

    public OpenAiResponsesLlmService(OpenAIClient client, String defaultModel) {
        this.client = client;
        this.defaultModel = defaultModel;
    }

    /** Azure OpenAI v1 endpoint; the key comes from AZURE_OPENAI_API_KEY (Entra ID in production). */
    public static OpenAiResponsesLlmService azure() {
        String endpoint = ManagedSettings.get(null, "azure_openai_endpoint", "AZURE_OPENAI_ENDPOINT", "");
        OpenAIClient client = OpenAIOkHttpClient.builder()
                .baseUrl(endpoint.replaceAll("/+$", "") + "/openai/v1")
                .apiKey(ManagedSettings.get(null, "azure_openai_api_key", "AZURE_OPENAI_API_KEY", ""))
                .maxRetries(0)
                .build();
        return new OpenAiResponsesLlmService(client, ManagedSettings.get(null, "model_id", "LLM_MODEL_ID", "gpt-5"));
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
            effort = "high";                 // E2A's "max" is the top documented level (as in Python)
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
            throw new ModelRefusalException("openai", model);
        }
        if (!status.isEmpty() && !"completed".equals(status)) {
            // failed, cancelled, incomplete, queued, in_progress: no finished answer.
            throw new ModelIncompleteException("openai", model,
                    incomplete.isEmpty() ? status : status + ": " + incomplete);
        }
        if (response.error().isPresent()) {
            throw new ModelIncompleteException("openai", model,
                    "error: " + response.error().get().code().asString());
        }
        StringBuilder text = new StringBuilder();
        response.output().forEach(item -> item.message().ifPresent(m -> m.content().forEach(part -> {
            part.outputText().ifPresent(t -> text.append(t.text()));
            part.refusal().ifPresent(r -> {
                throw new ModelRefusalException("openai", response.model().toString());
            });
        })));
        int tokens = response.usage().map(u -> (int) u.totalTokens()).orElse(0);
        return new LlmResponse(text.toString(), tokens);
    }
}
