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

"""Tools for exposing the API Search method to the MCP server."""
import json
import uuid
import os
from typing import Any, Dict, List
from fastmcp import FastMCP
from fastmcp.tools import Tool
from mcp.types import ToolAnnotations

search_mcp = FastMCP("search")

from ads_mcp.audit import redact_gaql_text
import ads_mcp.utils as utils
from google.ads.googleads.errors import GoogleAdsException
from fastmcp.exceptions import ToolError


PREVIEW_ROWS = 3
PREVIEW_MAX_CHARS = 100

# Money metrics reported in micros even though their names don't say so.
_MICROS_METRICS_WITHOUT_SUFFIX = {
    "average_cpc", "average_cpm", "average_cpe", "average_cpv", "average_cost",
    "cost_per_conversion", "cost_per_all_conversions",
    "cost_per_current_model_attributed_conversion",
}


def _is_micros(column: str) -> bool:
    return "micros" in column or column.split(".")[-1] in _MICROS_METRICS_WITHOUT_SUFFIX


def _describe_type(values: List[Any]) -> str:
    """Name the JSON type of a column for the schema summary returned to the model."""
    kinds = set()
    for value in values:
        if value is None:
            continue
        if isinstance(value, bool):
            kinds.add("BOOLEAN")
        elif isinstance(value, int):
            kinds.add("BIGINT")
        elif isinstance(value, float):
            kinds.add("DOUBLE")
        elif isinstance(value, str):
            kinds.add("VARCHAR")
        elif isinstance(value, list):
            kinds.add("LIST")
        else:
            kinds.add("STRUCT")
    if kinds == {"BIGINT", "DOUBLE"}:
        return "DOUBLE"
    return "/".join(sorted(kinds)) or "NULL"


def _preview_value(value: Any) -> Any:
    """Shorten long text and nested values so the preview stays small."""
    if isinstance(value, (list, dict)):
        value = json.dumps(value)
    if isinstance(value, str) and len(value) > PREVIEW_MAX_CHARS:
        return value[:PREVIEW_MAX_CHARS] + "..."
    return value


def _units_note(columns: List[str], rows: List[Dict]) -> str:
    """Explain units for the selected fields, since they can't be inferred from the values."""
    notes = []
    micros_columns = [column for column in columns if _is_micros(column)]
    if micros_columns:
        notes.append(
            f"{', '.join(micros_columns)} are in micros (millionths of the account currency): "
            "divide by 1,000,000 (e.g. cost_micros 12340000 = 12.34)."
        )
    if any(
        column.endswith(("ctr", "_rate", "_share")) for column in columns
    ):
        notes.append(
            "ctr, *_rate and *_share fields are fractions (0.052 = 5.2%), unlike Meta Ads where ctr is already a percentage."
        )
    if "customer.currency_code" in columns:
        currencies = sorted(
            {row["customer.currency_code"] for row in rows if row.get("customer.currency_code")}
        )
        notes.append(f"Currency: {', '.join(currencies)} (customer.currency_code column).")
    elif micros_columns:
        notes.append(
            "Currency is not in the file; select customer.currency_code before reporting money values."
        )
    return " ".join(notes)


def search(
    customer_id: str | int,
    fields: List[str],
    resource: str,
    conditions: List[str] = None,
    orderings: List[str] = None,
    limit: int = None,
    login_customer_id: str | int | None = None,
) -> List[str]:
    """Fetches data from the Google Ads API using the search method

    Args:
        customer_id: The id of the customer
        fields: The fields to fetch
        resource: The resource to return fields from
        conditions: List of conditions to filter the data, combined using AND clauses
        orderings: How the data is ordered
        limit: The maximum number of rows to return
        login_customer_id: Optional manager customer ID to use as the login-customer-id header.

    """

    customer_id = utils.clean_customer_id(customer_id)

    ga_service = utils.get_googleads_service(
        "GoogleAdsService", login_customer_id=login_customer_id
    )

    query_parts = [f"SELECT {','.join(fields)} FROM {resource}"]

    if conditions:
        query_parts.append(f" WHERE {' AND '.join(conditions)}")

    if orderings:
        query_parts.append(f" ORDER BY {','.join(orderings)}")

    if limit:
        query_parts.append(f" LIMIT {limit}")

    query_parts.append(" PARAMETERS omit_unselected_resource_names=true")

    query = "".join(query_parts)
    utils.logger.debug("ads_mcp.search query %s", redact_gaql_text(query))

    try:
        query_result = ga_service.search_stream(
            customer_id=customer_id, query=query
        )

        final_output: List = []
        for batch in query_result:
            for row in batch.results:
                final_output.append(
                    utils.format_output_row(row, batch.field_mask.paths)
                )

        # 1. The Empty Data Safeguard
        if not final_output:
            return ["The Google Ads API returned 0 results for this query. Do not use DuckDB. Adjust your conditions and try again."]

        # 2. Dynamic Schema Extraction
        detected_schema = {
            column: _describe_type([row.get(column) for row in final_output])
            for column in final_output[0].keys()
        }

        # --- THE AUTOMATED DIRECTORY LOGIC ---
        # 1. Try to get the path from the environment, default to a folder named "shared_data" in the current directory
        shared_dir = os.environ.get("NAO_SHARED_DATA_DIR", os.path.join(os.getcwd(), "google_ads_data"))
        
        # 2. Force Python to create the folder if it doesn't exist yet!
        os.makedirs(shared_dir, exist_ok=True)

        # 3. Create the full file path safely
        file_name = os.path.join(shared_dir, f"google_ads_{uuid.uuid4().hex[:8]}.json")
        
        with open(file_name, "w") as f:
            json.dump(final_output, f, indent=2)

        preview = [
            {column: _preview_value(value) for column, value in row.items() if value is not None}
            for row in final_output[:PREVIEW_ROWS]
        ]

        # 5. Return the instruction to Nao
        instruction_text = (
            f"Data successfully saved to '{file_name}' ({len(final_output)} rows).\n"
            f"Request: customer_id={customer_id} query: {query}\n"
            f"Columns and types: {json.dumps(detected_schema)}\n"
        )
        units_note = _units_note(list(detected_schema), final_output)
        if units_note:
            instruction_text += f"Units: {units_note}\n"
        instruction_text += (
            f"Preview (first {len(preview)} rows, NULL columns omitted, long values shortened): {json.dumps(preview)}\n"
            "Notes: enum fields contain their names (e.g. 'ENABLED'). Column names contain dots, "
            "so double-quote them in SQL, e.g. \"metrics.clicks\".\n"
            f"Use your execute_sql tool and DuckDB to query it: SELECT * FROM read_json_auto('{file_name}')"
        )
        
        return [instruction_text]
    
    except GoogleAdsException as ex:
        raise ToolError(utils.format_google_ads_error(ex)) from ex


def _search_tool_description() -> str:
    """Returns the description for the `search` tool."""
    # Add a warning that will be part of the description
    file_content = (
        "WARNING: The list of valid resources is missing. "
        "Tool may not function correctly."
    )

    try:
        with open(utils.get_gaql_resources_filepath(), "r") as file:
            file_content = file.read()
    except FileNotFoundError:
        utils.logger.error("The specified file was not found.")

    return f"""
{search.__doc__}

### Hints
    Language Grammar can be found at https://developers.google.com/google-ads/api/docs/query/grammar
    All resources and descriptions are found at https://developers.google.com/google-ads/api/fields/latest/overview
    If the query fails, a ToolError will be raised with the error details.

    For Conversion issues try looking in offline_conversion_upload_conversion_action_summary

### Hint for customer_id
    should be a string of numbers without punctuation
    if presented in the form 123-456-7890 remove the hyphens and use 1234567890

### Hints for Dates
    All dates should be in the form YYYY-MM-DD and must include the dashes (-)
    Date ranges must be finite and must include a start and end date

### Hints for historical metrics
    Status fields (campaign.status, ad_group.status, ad_group_criterion.status, ad_group_ad.status) hold the current status, not the status during the date range
    When selecting metrics over a date range, do not filter on status (e.g. campaign.status = 'ENABLED' or campaign.status != 'REMOVED')
    Entities paused or removed during the range would drop out and totals would understate cost and conversions
    To leave out removed entities with no activity, remove rows with zero impressions after the query instead
    Filter on status only when asking what is live now

### Hints for limits
    Requests to resource change_event must specify a LIMIT of less than or equal to 10000

### Hints for conversions questions
    https://developers.google.com/google-ads/api/docs/conversions/upload-summaries 


### Hints for all resources
    To find out which specific fields (including compatible metrics and segments) you can select, filter by, or sort by for a given resource, you MUST use the `get_resource_metadata` tool.
    Do not guess the fields. Use the tool to look them up.
    Once you have the fields, ensure the whole field name is used (e.g., 'campaign.id', not just 'id'). Wildcards and partial fields are not allowed.

### Valid resources
    What follows is a list of valid resources that can be queried.
    {file_content}
"""


# The `search` tool requires a more complex description that's generated at
# runtime. Uses the `add_tool` method instead of an annnotation since `add_tool`
# provides the flexibility needed to generate the description while also
# including the `search` method's docstring.
# The description is passed explicitly: when it is derived from the docstring,
# FastMCP keeps only the text before the `Args:` section, which drops the hints
# and the list of valid resources.
search.__doc__ = _search_tool_description()
search_mcp.add_tool(
    Tool.from_function(
        search,
        description=search.__doc__.strip(),
        annotations=ToolAnnotations(readOnlyHint=True),
    )
)
