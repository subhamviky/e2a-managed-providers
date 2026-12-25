package com.subhamviky.e2a.managed;

import com.anthropic.client.okhttp.AnthropicOkHttpClient;
import com.subhamviky.e2a.E2AConfig;
import com.subhamviky.e2a.agent.BaseAgent;
import com.subhamviky.e2a.core.Deadline;
import com.subhamviky.e2a.core.InMemoryIdempotencyStore;
import com.subhamviky.e2a.core.RequestContext;
import com.subhamviky.e2a.llm.LlmResponse;
import com.subhamviky.e2a.tool.ModifyAccess;
import com.subhamviky.e2a.tool.ToolResult;
import com.subhamviky.e2a.tool.ToolService;
import com.subhamviky.e2a.workflow.BaseWorkflow;
import com.subhamviky.e2a.workflow.Step;
import com.subhamviky.e2a.workflow.Steps;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** An adapter with the provider's real SDK as the model of an E2A workflow that posts: only a whole, accepted answer posts. */
class InsideAWorkflowTest {

    private HttpServer server;
    private E2AConfig config;
    private volatile String text = "The difference is 20.";
    private volatile String stop = "end_turn";
    private int modelCalls;
    private final List<Object> postings = new ArrayList<>();

    private final class Ledger implements ToolService {
        @Override
        public boolean material() {
            return true;
        }

        @Override
        public Map<String, Object> execute(Map<String, Object> payload, RequestContext ctx, String key) {
            postings.add(payload.get("amount"));
            return Map.of("outcome", "COMMITTED");
        }
    }

    private static final class Adjust extends BaseAgent {
        @Override
        protected List<Map<String, String>> buildMessages(Map<String, Object> state, RequestContext ctx) {
            return List.of(Map.of("role", "user", "content", "Explain the difference of " + state.get("amount")));
        }

        @Override
        protected double evaluateOutput(LlmResponse response, Map<String, Object> state, RequestContext ctx) {
            return response.text().contains(String.valueOf(state.get("amount"))) ? 1.0 : 0.0;
        }

        @Override
        protected Object fallback(Map<String, Object> state, RequestContext ctx) {
            return "Please ask a person.";
        }

        @Override
        protected List<ToolResult> act(Map<String, Object> state, RequestContext ctx, ModifyAccess io) {
            return List.of(io.call("ledger", Map.of("amount", state.get("amount"))));
        }
    }

    private static final class AdjustInvoice extends BaseWorkflow {
        @Override
        protected Steps buildWorkflow(RequestContext ctx) {
            return Steps.of(Step.of("adjust", new Adjust()).materialStep());
        }
    }

    @BeforeEach
    void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            exchange.getRequestBody().readAllBytes();
            modelCalls++;
            byte[] out = """
                    {"id":"msg_1","type":"message","role":"assistant","model":"claude-opus-5-5",
                     "content":[{"type":"text","text":"%s"}],"stop_reason":"%s","stop_sequence":null,
                     "usage":{"input_tokens":12,"output_tokens":5}}""".formatted(text, stop).getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, out.length);
            exchange.getResponseBody().write(out);
            exchange.close();
        });
        server.start();
        config = E2AConfig.empty()
                .withLlm(new ClaudeLlmService(AnthropicOkHttpClient.builder().apiKey("offline")
                        .baseUrl("http://127.0.0.1:" + server.getAddress().getPort()).maxRetries(0).build(), "claude-opus-5-5"))
                .withTool("ledger", new Ledger())
                .withIdempotencyStore(new InMemoryIdempotencyStore());
    }

    @AfterEach
    void stopServer() {
        server.stop(0);
    }

    private Map<String, Object> run(RequestContext ctx) {
        return new AdjustInvoice().execute(new HashMap<>(Map.of("amount", 20)), ctx, config);
    }

    private static RequestContext request(String key) {
        return RequestContext.begin("acme").withIdempotencyKey(key);
    }

    @Test
    void anAcceptedAnswerPostsOnce() {
        Map<String, Object> first = run(request("k1"));
        assertEquals("COMPLETED", first.get("status"));
        assertEquals("COMMITTED", first.get("outcome"));
        assertEquals(17, first.get("tokens_used"));
        assertEquals("REPLAYED", run(request("k1")).get("status"));
        assertEquals(List.of(20), postings);
        assertEquals(1, modelCalls);
    }

    @Test
    void aWrongAnswerPostsNothing() {
        text = "The difference is 25.";
        Map<String, Object> state = run(request("k2"));
        assertEquals("FALLBACK", state.get("status"));
        assertEquals("Please ask a person.", state.get("response"));
        assertEquals(List.of(), postings);
    }

    @Test
    void aCutOffAnswerAndARefusalPostNothingAndTheKeyStaysUsable() {
        for (String reason : List.of("max_tokens", "refusal")) {     // the text alone would pass the check
            stop = reason;
            assertEquals("FAILED", run(request("k3")).get("status"), reason);
            assertEquals(List.of(), postings);
        }
        stop = "end_turn";
        assertEquals("COMPLETED", run(request("k3")).get("status"));
        assertEquals(List.of(20), postings);
    }

    @Test
    void afterTheDeadlineNothingIsSentOrPosted() {
        assertEquals("FAILED", run(request("k4").withDeadline(Deadline.after(Duration.ZERO))).get("status"));
        assertEquals(0, modelCalls);
        assertEquals(List.of(), postings);
    }
}
