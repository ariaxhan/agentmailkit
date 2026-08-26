# agentmailkit MCP server, stdio transport, for the Docker MCP catalog.
#
# Jobs, prompts and output live on the /data volume. Drop an agentmailkit.json
# there (or set AGENTMAILKIT_CONFIG) to point the server at your jobs.

FROM python:3.12-slim AS build
WORKDIR /src
COPY . .
RUN pip install --no-cache-dir build \
    && python -m build --wheel --outdir /wheels

FROM python:3.12-slim
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir "$(echo /wheels/*.whl)[mcp]"

RUN useradd --create-home --uid 10001 mcp \
    && mkdir -p /data \
    && chown mcp:mcp /data

VOLUME ["/data"]

USER mcp
WORKDIR /data

ENTRYPOINT ["agentmailkit", "mcp"]
