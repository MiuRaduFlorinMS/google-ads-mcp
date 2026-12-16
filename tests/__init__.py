# Copyright 2026 Google LLC.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

# The bundled default config is read-only (mutate namespaces disabled). Tests
# exercise every tool, so point the server at an all-enabled config before
# ads_mcp.coordinator is imported.
import os as _os

_os.environ.setdefault(
    "GOOGLE_ADS_MCP_TOOLS_CONFIG",
    _os.path.join(_os.path.dirname(__file__), "all_tools_config.yaml"),
)
