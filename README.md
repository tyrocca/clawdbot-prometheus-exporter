# Clawdbot Prometheus Exporter

A Prometheus exporter for [Clawdbot](https://github.com/clusterfoundry/clawdbot) that exposes comprehensive metrics for token usage, costs, tool usage, errors, and session statistics.

## Features

- **Token Usage**: Input, output, cache read/write tokens by session, model, and channel
- **Cost Tracking**: USD costs aggregated by model and session
- **Context Window**: Histogram of context sizes, overflow error tracking
- **Tool Usage**: Call counts and error rates per tool
- **Session Stats**: Messages per session, sessions by channel/type
- **Stop Reasons**: Completion reason distribution (stop, toolUse, error)
- **API Errors**: Error tracking by type with context overflow detection

## Installation

```bash
git clone https://github.com/tyrocca/clawdbot-prometheus-exporter.git
cd clawdbot-prometheus-exporter
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
```

## Usage

```bash
# Run directly
./venv/bin/python clawdbot_exporter.py --port 9101

# With custom sessions directory
./venv/bin/python clawdbot_exporter.py --sessions-dir /path/to/.clawdbot/agents/main/sessions
```

### Systemd Service

```bash
sudo cp clawdbot-exporter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now clawdbot-exporter
```

## Metrics

### Token Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `clawdbot_tokens_input_total` | Counter | channel, model, provider, session_name | Input tokens |
| `clawdbot_tokens_output_total` | Counter | channel, model, provider, session_name | Output tokens |
| `clawdbot_tokens_cache_read_total` | Counter | channel, model, provider, session_name | Cache read tokens |
| `clawdbot_tokens_cache_write_total` | Counter | channel, model, provider, session_name | Cache write tokens |
| `clawdbot_tokens_total` | Counter | model, provider | Aggregate tokens by model |

### Cost Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `clawdbot_cost_usd_total` | Counter | channel, model, provider, session_name | Total cost per session |
| `clawdbot_cost_input_usd_total` | Counter | channel, model, provider, session_name | Input cost |
| `clawdbot_cost_output_usd_total` | Counter | channel, model, provider, session_name | Output cost |
| `clawdbot_cost_aggregate_usd_total` | Counter | model, provider | Aggregate cost by model |

### Context Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `clawdbot_context_tokens` | Histogram | model | Context window size distribution |
| `clawdbot_context_overflow_total` | Counter | model | Context overflow errors |

### Request Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `clawdbot_requests_total` | Counter | channel, model, provider, session_name | Total requests |
| `clawdbot_requests_by_model_total` | Counter | model, provider | Requests by model |
| `clawdbot_stop_reason_total` | Counter | reason, model | Stop reason distribution |

### Tool Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `clawdbot_tool_calls_total` | Counter | tool_name | Tool invocations |
| `clawdbot_tool_errors_total` | Counter | tool_name | Tool errors |

### Error Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `clawdbot_api_errors_total` | Counter | error_type, model | API errors by type |

### Session Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `clawdbot_active_sessions` | Gauge | - | Number of session files |
| `clawdbot_sessions_by_channel` | Gauge | channel | Sessions per channel |
| `clawdbot_sessions_by_chat_type` | Gauge | chat_type | Sessions per chat type |
| `clawdbot_messages_per_session` | Gauge | session_name | Messages per session |

### Content Metrics

| Metric | Type | Labels | Description |
|--------|------|--------|-------------|
| `clawdbot_content_types_total` | Counter | content_type | Content block types |

## Prometheus Configuration

```yaml
scrape_configs:
  - job_name: 'clawdbot'
    static_configs:
      - targets: ['localhost:9101']
    scrape_interval: 30s
```

## Example Queries

```promql
# Total cost by model (last 24h)
sum by (model) (increase(clawdbot_cost_aggregate_usd_total[24h]))

# Cost per hour
sum(rate(clawdbot_cost_aggregate_usd_total[1h])) * 3600

# Token usage by channel
sum by (channel) (rate(clawdbot_tokens_total[1h]))

# Top 10 sessions by cost
topk(10, sum by (session_name) (clawdbot_cost_usd_total))

# Tool error rate
sum by (tool_name) (rate(clawdbot_tool_errors_total[1h])) / 
sum by (tool_name) (rate(clawdbot_tool_calls_total[1h]))

# Context utilization histogram
histogram_quantile(0.95, sum(rate(clawdbot_context_tokens_bucket[1h])) by (le, model))

# Stop reason distribution
sum by (reason) (rate(clawdbot_stop_reason_total[1h]))

# API error rate by type
sum by (error_type) (increase(clawdbot_api_errors_total[24h]))
```

## Grafana Dashboard

A sample Grafana dashboard JSON is available in `grafana/dashboard.json`.

## Labels

- **channel**: discord, telegram, whatsapp, signal, slack, imessage, direct, unknown
- **model**: claude-opus-4-5, claude-sonnet-4-5, MiniMax-M2.1, etc.
- **provider**: anthropic, minimax, openai, etc.
- **session_name**: Human-readable session name (truncated to 50 chars)
- **tool_name**: bash, exec, read, write, browser, etc.
- **reason**: stop, toolUse, error, aborted
- **content_type**: text, thinking, toolCall, image

## Known Limitations

- Parses existing JSONL files; no real-time streaming
- Session names may be UUIDs for sub-agent sessions
- Counters reset on exporter restart (Prometheus handles via `increase()`)
- No latency metrics (timestamps don't capture request duration)

## Future Ideas

For native Clawdbot integration:
- Real-time metric updates via internal hooks
- Request latency histograms
- Per-user/workspace aggregation
- Rate limit tracking
- Memory/CPU metrics for the gateway process

## License

MIT
