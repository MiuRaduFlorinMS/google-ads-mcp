# Use a slim Python image
FROM python:3.11-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Set the working directory in the container
WORKDIR /app

# Copy the project files into the container
COPY . .

# Install google-ads-mcp into a venv.
RUN uv venv /app/venv
RUN uv pip install --python /app/venv/bin/python .

# Expose port 8080 (default for Cloud Run)
EXPOSE 8080

# Serve MCP over SSE natively (no mcp-proxy). Cloud Run provides PORT (8080).
# Credentials: google.auth.default() uses the Cloud Run service account.
ENV MCP_TRANSPORT=sse
CMD ["/app/venv/bin/google-ads-mcp"]
