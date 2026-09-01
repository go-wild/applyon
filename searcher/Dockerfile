FROM node:24-bookworm-slim AS node_runtime
RUN npm install --global mcporter@0.13.8

FROM python:3.12-slim
WORKDIR /app
COPY --from=node_runtime /usr/local /usr/local
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY docker-entrypoint.sh /usr/local/bin/applyon-searcher-entrypoint
RUN chmod +x /usr/local/bin/applyon-searcher-entrypoint
ENV EXA_MCP_ENDPOINT=https://mcp.exa.ai/mcp \
    EXA_MCP_SERVER=exa \
    EXA_MCP_TOOL=web_search_exa \
    MCPORTER_CONFIG=/run/applyon/mcporter.json
ENTRYPOINT ["/usr/local/bin/applyon-searcher-entrypoint"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8010"]
