package com.subhamviky.e2a.managed;

import com.google.genai.Client;
import com.google.genai.types.Candidate;
import com.google.genai.types.Content;
import com.google.genai.types.GenerateContentConfig;
import com.google.genai.types.GenerateContentResponse;
import com.google.genai.types.HttpOptions;
import com.google.genai.types.HttpRetryOptions;
import com.google.genai.types.Part;
import com.google.genai.types.ThinkingConfig;
import com.subhamviky.e2a.core.RequestContext;
import com.subhamviky.e2a.llm.LlmResponse;
import com.subhamviky.e2a.llm.LlmService;

import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/** Gemini on Vertex AI through the official google-genai Java SDK (Application Default Credentials). */
public final class GeminiLlmService implements LlmService {

    private final Client client;
    private final String defaultModel;

    public GeminiLlmService(Client client, String defaultModel) {
        this.client = client;
        this.defaultModel = defaultModel;
    }

    public static GeminiLlmService vertex() {
        Client client = Client.builder().vertexAI(true)
                .project(ManagedSettings.get(null, "gcp_project", "GOOGLE_CLOUD_PROJECT", null))
                .location(ManagedSettings.get(null, "gcp_location", "GOOGLE_CLOUD_LOCATION", "us-central1"))
                .build();
        return new GeminiLlmService(client, ManagedSettings.get(null, "model_id", "LLM_MODEL_ID", "gemini-2.5-pro"));
    }

    // reasoning_effort as in Python (google_vertex/llm_service.py): a thinking_budget on
    // Gemini 2.x, a thinking_level the model accepts on Gemini 3+, nothing for Gemma.
    private static final Map<String, Integer> BUDGET = Map.of(
            "minimal", 0, "low", 1024, "medium", 8192, "high", 24576, "xhigh", 32768, "max", -1);
    private static final List<String> ORDER = List.of("minimal", "low", "medium", "high", "xhigh");
    // thinking levels each model accepts; longest prefix first. A model not listed is
    // assumed to accept low, medium and high, the set every current model shares.
    private static final Map<String, List<String>> LEVELS = Map.of(
            "gemini-4-hydrogen", List.of("low", "medium", "high", "xhigh"),
            "gemini-3.6-flash", List.of("minimal", "low", "medium", "high"),
            "gemini-3.5-flash-lite", List.of("minimal", "low", "medium", "high"),
            "gemini-3.1-flash-lite", List.of("minimal", "low", "medium", "high"),
            "gemini-3-flash-preview", List.of("minimal", "low", "medium", "high"),
            "gemini-3-pro-preview", List.of("low", "high"));
    private static final List<String> DEFAULT_LEVELS = List.of("low", "medium", "high");

    /** E2A's effort as a thinking_level the model accepts: the requested level when it
     *  does, else the nearest lower one (cost never rises), else the model's lowest.
     *  "max" is the highest. */
    static String thinkingLevel(String modelId, String effort) {
        List<String> levels = LEVELS.entrySet().stream()
                .filter(e -> modelId.startsWith(e.getKey()))
                .max(Map.Entry.comparingByKey(java.util.Comparator.comparingInt(String::length)))
                .map(Map.Entry::getValue).orElse(DEFAULT_LEVELS);
        if ("max".equals(effort)) {
            return levels.get(levels.size() - 1).toUpperCase();
        }
        int rank = ORDER.contains(effort) ? ORDER.indexOf(effort) : ORDER.indexOf("medium");
        String chosen = levels.get(0);
        for (String level : levels) {
            if (ORDER.indexOf(level) <= rank) {
                chosen = level;
            }
        }
        return chosen.toUpperCase();
    }

    private static ThinkingConfig thinking(String model, String effort) {
        if (effort == null || effort.isBlank() || model.startsWith("gemma")) {
            return null;                     // Gemma takes no thinking setting at all
        }
        return model.startsWith("gemini-2")
                ? ThinkingConfig.builder().thinkingBudget(BUDGET.getOrDefault(effort, 8192)).build()
                : ThinkingConfig.builder().thinkingLevel(thinkingLevel(model, effort)).build();
    }

    // A safety decision, not an answer (as in Python's codec, plus the image/SPII twins).
    private static final Set<String> REFUSAL_FINISHES = Set.of(
            "SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION",
            "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION", "MODEL_ARMOR");

    @Override
    public LlmResponse infer(List<Map<String, String>> messages, RequestContext ctx) {
        Deadlines.check(ctx);
        Conversation c = Conversation.of(messages);
        List<Content> contents = c.turns().stream().map(m -> Content.builder()
                .role(Conversation.isAssistant(m) ? "model" : "user")
                .parts(List.of(Part.fromText(m.getOrDefault("content", ""))))
                .build()).toList();
        String model = ManagedSettings.get(ctx, "model_id", "LLM_MODEL_ID", defaultModel);
        GenerateContentConfig.Builder config = GenerateContentConfig.builder()
                .maxOutputTokens(ManagedSettings.getInt(ctx, "max_output_tokens", "LLM_MAX_OUTPUT_TOKENS", 4096));
        if (!c.system().isBlank()) {
            config.systemInstruction(Content.fromParts(Part.fromText(c.system())));
        }
        ThinkingConfig thinking = thinking(model,
                ManagedSettings.get(ctx, "reasoning_effort", "LLM_REASONING_EFFORT", "medium"));
        if (thinking != null) {
            config.thinkingConfig(thinking);
        }
        Long remaining = Deadlines.remainingMillis(ctx);
        // Per-request options merge over the client's. One attempt only: E2A's
        // resilience owns retries, and the SDK's retry backoff would otherwise
        // run far past the request deadline (EMP-012). The timeout, when the
        // request carries a deadline, is the call bound.
        HttpOptions.Builder http = HttpOptions.builder()
                .retryOptions(HttpRetryOptions.builder().attempts(1).build());
        if (remaining != null) {
            http.timeout((int) Math.min(remaining, Integer.MAX_VALUE));
        }
        config.httpOptions(http.build());
        GenerateContentResponse response = client.models.generateContent(model, contents, config.build());
        Deadlines.check(ctx);
        // A blocked prompt comes back with promptFeedback and no candidate at all.
        boolean promptBlocked = response.promptFeedback()
                .flatMap(f -> f.blockReason())
                .map(r -> !"BLOCKED_REASON_UNSPECIFIED".equals(r.toString()))
                .orElse(false);
        if (promptBlocked) {
            throw new ModelRefusalException("google", model);
        }
        Candidate candidate = response.candidates()
                .flatMap(cs -> cs.stream().findFirst()).orElse(null);
        if (candidate == null) {
            throw new ModelIncompleteException("google", model, "no candidates");
        }
        String finish = candidate.finishReason().map(Object::toString).orElse("");
        if (REFUSAL_FINISHES.contains(finish)) {
            throw new ModelRefusalException("google", model);
        }
        if (!finish.isEmpty() && !"STOP".equals(finish)) {
            // MAX_TOKENS, MALFORMED_FUNCTION_CALL, OTHER, ...: half an answer or none.
            // Checked before reading text: the SDK's text() throws its own untyped
            // error for some of these finishes.
            throw new ModelIncompleteException("google", model, finish);
        }
        String text = candidate.content().flatMap(Content::parts).orElse(List.of()).stream()
                .filter(p -> !p.thought().orElse(false))   // thought summaries are not the answer
                .flatMap(p -> p.text().stream())
                .collect(Collectors.joining());
        int tokens = response.usageMetadata().flatMap(u -> u.totalTokenCount()).orElse(0);
        return new LlmResponse(text, tokens);
    }
}
