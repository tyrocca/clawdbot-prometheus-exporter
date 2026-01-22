#!/usr/bin/env python3
"""
Clawdbot Prometheus Exporter

Parses Clawdbot session JSONL files and exposes comprehensive metrics
for token usage, costs, tool usage, errors, and session statistics.

Usage:
    ./clawdbot_exporter.py [--port 9101] [--sessions-dir ~/.clawdbot/agents/main/sessions]
"""

import argparse
import json
import os
import time
from pathlib import Path
from typing import Dict, Any, Optional
from collections import defaultdict

from prometheus_client import (
    start_http_server, 
    Gauge, 
    Counter, 
    Histogram,
    Info,
    REGISTRY, 
    PROCESS_COLLECTOR, 
    PLATFORM_COLLECTOR,
    GC_COLLECTOR
)

# Disable default collectors for cleaner output
for collector in [PROCESS_COLLECTOR, PLATFORM_COLLECTOR, GC_COLLECTOR]:
    try:
        REGISTRY.unregister(collector)
    except Exception:
        pass

# =============================================================================
# METRICS DEFINITIONS
# =============================================================================

# --- Token Usage ---
TOKENS_INPUT = Counter(
    'clawdbot_tokens_input_total',
    'Total input tokens used',
    ['channel', 'model', 'provider', 'session_name']
)
TOKENS_OUTPUT = Counter(
    'clawdbot_tokens_output_total', 
    'Total output tokens generated',
    ['channel', 'model', 'provider', 'session_name']
)
TOKENS_CACHE_READ = Counter(
    'clawdbot_tokens_cache_read_total',
    'Total tokens read from cache',
    ['channel', 'model', 'provider', 'session_name']
)
TOKENS_CACHE_WRITE = Counter(
    'clawdbot_tokens_cache_write_total',
    'Total tokens written to cache',
    ['channel', 'model', 'provider', 'session_name']
)

# --- Cost Tracking ---
COST_TOTAL = Counter(
    'clawdbot_cost_usd_total',
    'Total cost in USD',
    ['channel', 'model', 'provider', 'session_name']
)
COST_INPUT = Counter(
    'clawdbot_cost_input_usd_total',
    'Input token cost in USD',
    ['channel', 'model', 'provider', 'session_name']
)
COST_OUTPUT = Counter(
    'clawdbot_cost_output_usd_total',
    'Output token cost in USD',
    ['channel', 'model', 'provider', 'session_name']
)

# --- Aggregate Metrics (simpler queries) ---
TOKENS_TOTAL = Counter(
    'clawdbot_tokens_total',
    'Total tokens (all types combined)',
    ['model', 'provider']
)
COST_AGGREGATE = Counter(
    'clawdbot_cost_aggregate_usd_total',
    'Total cost in USD (aggregated by model)',
    ['model', 'provider']
)
REQUESTS_TOTAL = Counter(
    'clawdbot_requests_total',
    'Total LLM API requests',
    ['channel', 'model', 'provider', 'session_name']
)
REQUESTS_BY_MODEL = Counter(
    'clawdbot_requests_by_model_total',
    'Total requests by model',
    ['model', 'provider']
)

# --- Context Window ---
CONTEXT_TOKENS = Histogram(
    'clawdbot_context_tokens',
    'Context window size in tokens per request',
    ['model'],
    buckets=[1000, 5000, 10000, 25000, 50000, 75000, 100000, 150000, 200000]
)
CONTEXT_UTILIZATION = Gauge(
    'clawdbot_context_utilization_percent',
    'Current context utilization percentage',
    ['session_name']
)

# --- Stop Reasons ---
STOP_REASON = Counter(
    'clawdbot_stop_reason_total',
    'Completion stop reasons',
    ['reason', 'model']
)

# --- Tool Usage ---
TOOL_CALLS = Counter(
    'clawdbot_tool_calls_total',
    'Total tool invocations',
    ['tool_name']
)
TOOL_ERRORS = Counter(
    'clawdbot_tool_errors_total',
    'Tool call errors',
    ['tool_name']
)

# --- Errors ---
API_ERRORS = Counter(
    'clawdbot_api_errors_total',
    'API errors by type',
    ['error_type', 'model']
)
CONTEXT_OVERFLOW = Counter(
    'clawdbot_context_overflow_total',
    'Context overflow errors (prompt too long)',
    ['model']
)

# --- Session Stats ---
ACTIVE_SESSIONS = Gauge(
    'clawdbot_active_sessions',
    'Number of active session files'
)
SESSIONS_BY_CHANNEL = Gauge(
    'clawdbot_sessions_by_channel',
    'Sessions by channel type',
    ['channel']
)
SESSIONS_BY_TYPE = Gauge(
    'clawdbot_sessions_by_chat_type',
    'Sessions by chat type',
    ['chat_type']
)
MESSAGES_PER_SESSION = Gauge(
    'clawdbot_messages_per_session',
    'Message count per session',
    ['session_name']
)
COMPACTIONS = Counter(
    'clawdbot_compactions_total',
    'Total context compactions',
    ['session_name']
)

# --- Thinking ---
THINKING_TOKENS = Counter(
    'clawdbot_thinking_tokens_total',
    'Tokens used for extended thinking',
    ['model', 'level']
)

# --- Content Types ---
CONTENT_TYPES = Counter(
    'clawdbot_content_types_total',
    'Content block types in responses',
    ['content_type']
)

# --- Exporter Meta ---
LAST_SCRAPE = Gauge(
    'clawdbot_last_scrape_timestamp',
    'Timestamp of last successful scrape'
)
EXPORTER_INFO = Info(
    'clawdbot_exporter',
    'Clawdbot exporter information'
)

# =============================================================================
# STATE
# =============================================================================

# Track processed lines to avoid double-counting
processed_lines: Dict[tuple, bool] = {}

# Session name cache
_session_name_cache: Dict[str, dict] = {}

# Session message counts (for gauge updates)
_session_message_counts: Dict[str, int] = defaultdict(int)

# =============================================================================
# HELPERS
# =============================================================================

def load_session_metadata(sessions_dir: Path) -> Dict[str, dict]:
    """Load session metadata from sessions.json."""
    sessions_json = sessions_dir / "sessions.json"
    mapping = {}
    
    if sessions_json.exists():
        try:
            with open(sessions_json) as f:
                sessions = json.load(f)
                for key, data in sessions.items():
                    session_id = data.get("sessionId", "")
                    if session_id:
                        mapping[session_id] = {
                            "name": data.get("displayName", key).replace("agent:main:", ""),
                            "channel": data.get("channel"),
                            "chatType": data.get("chatType"),
                            "compactionCount": data.get("compactionCount", 0),
                        }
        except (json.JSONDecodeError, KeyError) as e:
            print(f"Warning: Could not parse sessions.json: {e}")
    
    return mapping


def get_session_info(session_file: Path, sessions_dir: Path) -> dict:
    """Get session info (name, channel, etc.) from metadata or fallback."""
    global _session_name_cache
    
    session_id = session_file.stem
    
    if session_id not in _session_name_cache:
        mapping = load_session_metadata(sessions_dir)
        _session_name_cache.update(mapping)
    
    if session_id in _session_name_cache:
        return _session_name_cache[session_id]
    
    # Fallback
    return {
        "name": session_id[:8],
        "channel": "unknown",
        "chatType": "unknown",
        "compactionCount": 0,
    }


def extract_channel(session_name: str, metadata_channel: Optional[str]) -> str:
    """Extract channel type from session name or metadata."""
    if metadata_channel:
        return metadata_channel
    
    name_lower = session_name.lower()
    for ch in ["discord", "telegram", "whatsapp", "signal", "slack", "imessage"]:
        if ch in name_lower:
            return ch
    if "main" in name_lower:
        return "direct"
    return "unknown"


def parse_error_message(error_msg: str) -> tuple:
    """Parse error message to extract type."""
    try:
        err = json.loads(error_msg)
        error_type = err.get("error", {}).get("type", "unknown")
        message = err.get("error", {}).get("message", "")
        is_overflow = "prompt is too long" in message
        return error_type, is_overflow
    except:
        return "unknown", False


# =============================================================================
# PROCESSING
# =============================================================================

def process_session_file(session_file: Path, sessions_dir: Path):
    """Process a single session JSONL file and update metrics."""
    global _session_message_counts
    
    session_info = get_session_info(session_file, sessions_dir)
    session_name = session_info["name"]
    channel = extract_channel(session_name, session_info.get("channel"))
    
    message_count = 0
    
    try:
        with open(session_file) as f:
            for line_num, line in enumerate(f):
                cache_key = (str(session_file), line_num)
                if cache_key in processed_lines:
                    continue
                
                try:
                    entry = json.loads(line.strip())
                except json.JSONDecodeError:
                    continue
                
                entry_type = entry.get("type")
                
                # Count all messages for session stats
                if entry_type == "message":
                    message_count += 1
                
                # Process assistant messages with usage data
                if entry_type == "message":
                    message = entry.get("message", {})
                    process_message(message, channel, session_name)
                
                processed_lines[cache_key] = True
        
        # Update session message gauge
        _session_message_counts[session_name] = message_count
        MESSAGES_PER_SESSION.labels(session_name=session_name[:50]).set(message_count)
        
    except Exception as e:
        print(f"Error processing {session_file}: {e}")


def process_message(message: dict, channel: str, session_name: str):
    """Process a single message entry and update metrics."""
    role = message.get("role")
    
    # Handle tool results
    if message.get("toolName"):
        tool_name = message["toolName"]
        TOOL_CALLS.labels(tool_name=tool_name).inc()
        if message.get("isError"):
            TOOL_ERRORS.labels(tool_name=tool_name).inc()
        return
    
    # Only process assistant messages with usage for token/cost metrics
    if role != "assistant":
        return
    
    usage = message.get("usage")
    if not usage:
        return
    
    model = message.get("model", "unknown")
    provider = message.get("provider", "unknown")
    stop_reason = message.get("stopReason", "unknown")
    
    labels = {
        'channel': channel,
        'model': model,
        'provider': provider,
        'session_name': session_name[:50]
    }
    agg_labels = {'model': model, 'provider': provider}
    
    # Token counters
    input_tokens = usage.get("input", 0)
    output_tokens = usage.get("output", 0)
    cache_read = usage.get("cacheRead", 0)
    cache_write = usage.get("cacheWrite", 0)
    total_tokens = usage.get("totalTokens") or (input_tokens + output_tokens + cache_read + cache_write)
    
    if input_tokens:
        TOKENS_INPUT.labels(**labels).inc(input_tokens)
    if output_tokens:
        TOKENS_OUTPUT.labels(**labels).inc(output_tokens)
    if cache_read:
        TOKENS_CACHE_READ.labels(**labels).inc(cache_read)
    if cache_write:
        TOKENS_CACHE_WRITE.labels(**labels).inc(cache_write)
    
    TOKENS_TOTAL.labels(**agg_labels).inc(total_tokens)
    
    # Cost counters
    cost = usage.get("cost", {})
    if cost.get("total"):
        COST_TOTAL.labels(**labels).inc(cost["total"])
        COST_AGGREGATE.labels(**agg_labels).inc(cost["total"])
    if cost.get("input"):
        COST_INPUT.labels(**labels).inc(cost["input"])
    if cost.get("output"):
        COST_OUTPUT.labels(**labels).inc(cost["output"])
    
    # Request counter
    REQUESTS_TOTAL.labels(**labels).inc()
    REQUESTS_BY_MODEL.labels(**agg_labels).inc()
    
    # Context histogram
    if total_tokens > 0:
        CONTEXT_TOKENS.labels(model=model).observe(total_tokens)
    
    # Stop reason
    STOP_REASON.labels(reason=stop_reason, model=model).inc()
    
    # Handle errors
    error_msg = message.get("errorMessage")
    if error_msg:
        error_type, is_overflow = parse_error_message(error_msg)
        API_ERRORS.labels(error_type=error_type, model=model).inc()
        if is_overflow:
            CONTEXT_OVERFLOW.labels(model=model).inc()
    
    # Content types
    content = message.get("content", [])
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                content_type = block.get("type", "unknown")
                CONTENT_TYPES.labels(content_type=content_type).inc()


def update_session_gauges(sessions_dir: Path):
    """Update session-level gauges from sessions.json."""
    sessions_json = sessions_dir / "sessions.json"
    
    if not sessions_json.exists():
        return
    
    try:
        with open(sessions_json) as f:
            sessions = json.load(f)
        
        # Count by channel
        channel_counts = defaultdict(int)
        type_counts = defaultdict(int)
        
        for key, data in sessions.items():
            channel = data.get("channel") or "unknown"
            chat_type = data.get("chatType") or "unknown"
            channel_counts[channel] += 1
            type_counts[chat_type] += 1
        
        for channel, count in channel_counts.items():
            SESSIONS_BY_CHANNEL.labels(channel=channel).set(count)
        
        for chat_type, count in type_counts.items():
            SESSIONS_BY_TYPE.labels(chat_type=chat_type).set(count)
            
    except Exception as e:
        print(f"Error updating session gauges: {e}")


def scrape_sessions(sessions_dir: Path):
    """Scrape all session files and update metrics."""
    session_files = list(sessions_dir.glob("*.jsonl"))
    
    ACTIVE_SESSIONS.set(len(session_files))
    
    for session_file in session_files:
        process_session_file(session_file, sessions_dir)
    
    update_session_gauges(sessions_dir)
    LAST_SCRAPE.set(time.time())


# =============================================================================
# MAIN
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Clawdbot Prometheus Exporter")
    parser.add_argument("--port", type=int, default=9101, help="Port to expose metrics on")
    parser.add_argument(
        "--sessions-dir",
        type=str,
        default=os.path.expanduser("~/.clawdbot/agents/main/sessions"),
        help="Path to Clawdbot sessions directory"
    )
    parser.add_argument(
        "--scrape-interval",
        type=int,
        default=15,
        help="Seconds between scrapes"
    )
    args = parser.parse_args()
    
    sessions_dir = Path(args.sessions_dir)
    
    if not sessions_dir.exists():
        print(f"Error: Sessions directory not found: {sessions_dir}")
        return 1
    
    # Set exporter info
    EXPORTER_INFO.info({
        'version': '0.2.0',
        'sessions_dir': str(sessions_dir),
    })
    
    print(f"Clawdbot Prometheus Exporter v0.2.0")
    print(f"  Sessions dir: {sessions_dir}")
    print(f"  Metrics port: {args.port}")
    print(f"  Scrape interval: {args.scrape_interval}s")
    
    # Start HTTP server
    start_http_server(args.port)
    print(f"Metrics available at http://localhost:{args.port}/metrics")
    
    # Initial scrape
    scrape_sessions(sessions_dir)
    print(f"Initial scrape complete: {len(processed_lines)} entries processed")
    
    # Scrape loop
    while True:
        time.sleep(args.scrape_interval)
        scrape_sessions(sessions_dir)


if __name__ == "__main__":
    exit(main() or 0)
