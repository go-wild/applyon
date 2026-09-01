#!/bin/sh
set -eu

# Generate only non-secret MCP routing metadata at runtime. A mounted config
# wins, so operators can provide additional servers without rebuilding.
config_path="${MCPORTER_CONFIG:-/run/applyon/mcporter.json}"
if [ ! -f "$config_path" ]; then
    mkdir -p "$(dirname "$config_path")"
    endpoint="${EXA_MCP_ENDPOINT:-https://mcp.exa.ai/mcp}"
    printf '{"mcpServers":{"%s":{"url":"%s"}}}\n' \
        "${EXA_MCP_SERVER:-exa}" "$endpoint" > "$config_path"
fi
exec "$@"
