"""
Firecrawl Agent MCP Server

Exposes Firecrawl's /agent endpoint as MCP tools for autonomous web research.
The agent can search, navigate, and extract structured data from websites
using natural language prompts.

Usage:
    python mcp_server.py
"""

import os
import asyncio
import httpx
from typing import Any, Optional
from mcp.server.fastmcp import FastMCP

# Initialize server
server = FastMCP("firecrawl-agent")

# Configuration
FIRECRAWL_API_KEY = os.getenv("FIRECRAWL_API_KEY", "")
FIRECRAWL_API_URL = "https://api.firecrawl.dev/v2"
DEFAULT_MAX_CREDITS = 50
POLL_INTERVAL = 5  # seconds


def _get_headers() -> dict:
    """Get authorization headers for Firecrawl API."""
    return {
        "Authorization": f"Bearer {FIRECRAWL_API_KEY}",
        "Content-Type": "application/json"
    }


@server.tool()
async def firecrawl_agent_run(
    prompt: str,
    schema: Optional[dict] = None,
    urls: Optional[list[str]] = None,
    max_credits: int = DEFAULT_MAX_CREDITS,
    strict_urls: bool = False,
    wait_for_completion: bool = True
) -> dict[str, Any]:
    """
    Run Firecrawl's autonomous agent to research and extract data from the web.

    The agent uses AI to search, navigate, and extract structured information
    based on your natural language prompt. No URLs required - just describe
    what data you need.

    Args:
        prompt: Natural language description of what data to extract (max 10,000 chars).
                Example: "Find the pricing plans for Snowflake, Databricks, and BigQuery"
        schema: Optional JSON schema to structure the output. If provided, agent
                returns data matching this schema.
        urls: Optional list of URLs to constrain the agent's search scope.
        max_credits: Maximum credits to spend on this task (default 50).
                     Simple extractions use fewer credits, complex research uses more.
        strict_urls: If True and urls provided, agent only visits those exact URLs.
        wait_for_completion: If True, polls until job completes. If False, returns
                            job ID immediately for manual status checking.

    Returns:
        If wait_for_completion=True: The extracted data and metadata
        If wait_for_completion=False: Job ID for status polling

    Examples:
        # Simple research
        firecrawl_agent_run("Find the founders of Firecrawl and their backgrounds")

        # With schema
        firecrawl_agent_run(
            prompt="Find pricing for top 3 CRM platforms",
            schema={
                "type": "object",
                "properties": {
                    "company": {"type": "string"},
                    "plans": {"type": "array"}
                }
            }
        )

        # Constrained to specific sites
        firecrawl_agent_run(
            prompt="Extract product features",
            urls=["https://example.com/products"],
            strict_urls=True
        )
    """
    if not FIRECRAWL_API_KEY:
        return {"error": "FIRECRAWL_API_KEY not configured. Set it in your environment."}

    if len(prompt) > 10000:
        return {"error": "Prompt exceeds 10,000 character limit"}

    # Build request payload
    payload = {
        "prompt": prompt,
        "maxCredits": max_credits
    }

    if schema:
        payload["schema"] = schema
    if urls:
        payload["urls"] = urls
    if strict_urls:
        payload["strictConstrainToURLs"] = True

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            # Start the agent job
            response = await client.post(
                f"{FIRECRAWL_API_URL}/agent",
                headers=_get_headers(),
                json=payload
            )

            if response.status_code == 402:
                return {"error": "Payment required - check your Firecrawl billing"}
            if response.status_code == 429:
                return {"error": "Rate limit exceeded - try again later"}

            response.raise_for_status()
            result = response.json()

            if not result.get("success"):
                return {"error": "Failed to start agent job", "details": result}

            job_id = result.get("id")

            if not wait_for_completion:
                return {
                    "success": True,
                    "job_id": job_id,
                    "message": "Job started. Use firecrawl_agent_status to check progress."
                }

            # Poll for completion
            return await _poll_for_completion(client, job_id)

    except httpx.HTTPError as e:
        return {"error": f"API request failed: {str(e)}"}
    except Exception as e:
        return {"error": f"Unexpected error: {str(e)}"}


async def _poll_for_completion(client: httpx.AsyncClient, job_id: str) -> dict[str, Any]:
    """Poll the agent job until completion."""
    max_attempts = 120  # 10 minutes max (120 * 5 seconds)

    for attempt in range(max_attempts):
        try:
            response = await client.get(
                f"{FIRECRAWL_API_URL}/agent/{job_id}",
                headers=_get_headers()
            )
            response.raise_for_status()
            status_data = response.json()

            status = status_data.get("status")

            if status == "completed":
                return {
                    "success": True,
                    "status": "completed",
                    "data": status_data.get("data"),
                    "credits_used": status_data.get("creditsUsed"),
                    "expires_at": status_data.get("expiresAt")
                }
            elif status == "failed":
                return {
                    "success": False,
                    "status": "failed",
                    "error": status_data.get("error", "Agent job failed"),
                    "job_id": job_id
                }

            # Still processing
            await asyncio.sleep(POLL_INTERVAL)

        except httpx.HTTPError as e:
            return {"error": f"Status check failed: {str(e)}", "job_id": job_id}

    return {
        "error": "Job timed out after 10 minutes",
        "job_id": job_id,
        "message": "Use firecrawl_agent_status to check manually"
    }


@server.tool()
async def firecrawl_agent_status(job_id: str) -> dict[str, Any]:
    """
    Check the status of a Firecrawl agent job.

    Use this to check progress of jobs started with wait_for_completion=False,
    or to retrieve results from a previously completed job (available for 24 hours).

    Args:
        job_id: The job ID returned from firecrawl_agent_run

    Returns:
        Job status and data if completed

    Status values:
        - "processing": Job is still running
        - "completed": Job finished, data available
        - "failed": Job encountered an error
    """
    if not FIRECRAWL_API_KEY:
        return {"error": "FIRECRAWL_API_KEY not configured"}

    if not job_id:
        return {"error": "job_id is required"}

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                f"{FIRECRAWL_API_URL}/agent/{job_id}",
                headers=_get_headers()
            )

            if response.status_code == 404:
                return {"error": "Job not found - it may have expired (results available for 24 hours)"}

            response.raise_for_status()
            status_data = response.json()

            return {
                "success": True,
                "job_id": job_id,
                "status": status_data.get("status"),
                "data": status_data.get("data") if status_data.get("status") == "completed" else None,
                "credits_used": status_data.get("creditsUsed"),
                "expires_at": status_data.get("expiresAt")
            }

    except httpx.HTTPError as e:
        return {"error": f"Status check failed: {str(e)}"}
    except Exception as e:
        return {"error": f"Unexpected error: {str(e)}"}


@server.resource(uri="firecrawl-agent://docs", name="Firecrawl Agent Documentation")
def get_docs() -> str:
    """Documentation for the Firecrawl Agent MCP server."""
    return """
# Firecrawl Agent MCP Server

Autonomous web research powered by Firecrawl's /agent endpoint.

## Tools

### firecrawl_agent_run(prompt, schema?, urls?, max_credits?, strict_urls?, wait_for_completion?)

Run the agent with a natural language prompt. No URLs required - just describe what you need.

**Parameters:**
- `prompt` (required): What data to extract (max 10,000 chars)
- `schema`: JSON schema for structured output
- `urls`: Constrain search to specific URLs
- `max_credits`: Spending limit (default 50)
- `strict_urls`: Only visit provided URLs
- `wait_for_completion`: Wait for results (default True)

**Examples:**
```
# Research competitors
firecrawl_agent_run("Compare pricing of Snowflake vs Databricks vs BigQuery")

# Extract structured data
firecrawl_agent_run(
    prompt="Find CEO and founding year for top 5 AI startups",
    schema={"type": "array", "items": {"type": "object", "properties": {"company": {"type": "string"}, "ceo": {"type": "string"}, "founded": {"type": "integer"}}}}
)
```

### firecrawl_agent_status(job_id)

Check status of an async job or retrieve completed results.

## Pricing

- 5 free runs per day
- Credits vary by complexity
- Use `max_credits` to control spending

## Requirements

Set `FIRECRAWL_API_KEY` environment variable.
"""


if __name__ == "__main__":
    asyncio.run(server.run(transport="stdio"))
