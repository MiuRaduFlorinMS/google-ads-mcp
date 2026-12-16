# Use a slim Python image
FROM python:3.11-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Set the working directory in the container
WORKDIR /app

# Copy the project files into the container
COPY . .

# Install google-ads-mcp into an ISOLATED venv so its mcp==2.0.0 / fastmcp>=4
# cannot be clobbered by mcp-proxy's older mcp pin.
RUN uv venv /app/venv
RUN uv pip install --python /app/venv/bin/python .

# Install the stdio-to-HTTP bridge in the separate system environment.
# mcp-proxy 0.9.0 pulls mcp 1.9.4, which imports a pydantic internal
# (eval_type_backport) removed in pydantic 2.12+ — pin pydantic below that.
RUN uv pip install --system "mcp-proxy==0.9.0" "pydantic<2.12"

# Expose port 8080 (default for Cloud Run)
EXPOSE 8080

# mcp-proxy runs the google-ads-mcp binary FROM THE VENV as a stdio subprocess.
# --pass-environment forwards the Cloud Run env vars (GOOGLE_ADS_*, NAO_SHARED_DATA_DIR)
# to the child; without it mcp-proxy strips them and the subprocess sees none.
CMD ["mcp-proxy", "--pass-environment", "--transport", "sse", "--port", "8080", "--host", "0.0.0.0", "--", "/app/venv/bin/google-ads-mcp"]
