import json
import os
from typing import List
from pathlib import Path
from typing import Dict
from google import genai
from google.genai import types
from langgraph.graph import StateGraph, END
from pydantic import BaseModel, Field

from app.agent.state import FactoryState
from app.tools.github_ops import create_module_pr, fetch_upstream_module
from app.tools.hcl_analyzer import scan_module_violations
from app.tools.tf_sandbox import validate_terraform

class RefactoredFile(BaseModel):
    filename: str = Field(description="Terraform filename, e.g. main.tf, variables.tf, outputs.tf")
    content: str = Field(description="Full updated HCL content for this file")

class RefactorPayload(BaseModel):
    files: List[RefactoredFile] = Field(description="List of updated Terraform files")
    tfvars_example: str = Field(description="Clean terraform.tfvars.example showing the new input variables")
    migration_notes: str = Field(description="Markdown summary of removed resources and new variables")
def _get_gemini_client() -> genai.Client:
    return genai.Client(api_key=os.environ["GEMINI_API_KEY"])

def ingest_node(state: FactoryState) -> FactoryState:
    ws = Path(state["workspace"])
    slug, tag = fetch_upstream_module(state["module_name"], ws)
    return {
        **state,
        "upstream_slug": slug,
        "upstream_tag": tag,
        "logs": state["logs"] + [f"Fetched {slug} @ {tag} into isolated workspace."],
    }

def scan_node(state: FactoryState) -> FactoryState:
    ws = Path(state["workspace"])
    violations = scan_module_violations(ws, state["policies"])
    summary = sum(len(v) for v in violations.values())
    return {
        **state,
        "violations": violations,
        "logs": state["logs"] + [f"HCL scan complete: found {summary} policy-violating resources across {len(violations)} files."],
    }

def refactor_node(state: FactoryState) -> FactoryState:
    ws = Path(state["workspace"])
    target_files = {
        p.name: p.read_text(encoding="utf-8")
        for p in sorted(ws.glob("*.tf"))
    }
    client = _get_gemini_client()
    prompt = f"""
You are a Principal Terraform Engineer. Refactor the following Terraform module files to enforce corporate security policies and organize them into a standard reusable module layout.

Active Policies: {json.dumps(state['policies'])}
Violating resources detected by python-hcl2: {json.dumps(state['violations'], indent=2)}

Instructions:
1. Remove all resource blocks listed as violations (and any dependent data/policy blocks exclusively for them).
2. Refactor all internal references to those deleted resources into clean, strongly-typed input variables in `variables.tf` (e.g., `iam_role_arn`, `vpc_security_group_ids`, `subnet_ids`, `db_subnet_group_name`).
3. Ensure the root module cleanly organizes its code across standard files:
   - `data.tf` (all `data` blocks, if any)
   - `locals.tf` (all `locals` blocks, if any)
   - `main.tf` (all `resource` blocks)
   - `variables.tf` (all `variable` blocks)
   - `outputs.tf` (all `output` blocks, with broken references removed)
   - `versions.tf` (keep `terraform` and `required_providers` blocks if present)
4. Also generate a complete, ready-to-copy consumer example inside `examples/simple/` that calls `source = "../.."`:
   - `examples/simple/versions.tf` (Terraform `required_version` and `required_providers` for `aws` matching the root module)
   - `examples/simple/provider.tf` (`provider "aws"` block configured with `region = var.aws_region`)
   - `examples/simple/main.tf` (calls the root module with realistic defaults and placeholder values for the newly parameterized variables)
   - `examples/simple/variables.tf` (include `aws_region` with a sensible default such as `"us-east-1"`, plus any example inputs)
   - `examples/simple/outputs.tf`
   - `examples/simple/terraform.tfvars.example`
5. For every entry in `files`, use the relative path as `filename` (e.g., `main.tf`, `data.tf`, `locals.tf`, `examples/simple/main.tf`).
6. Keep all remaining module functionality intact and valid HCL2.
7. Produce root `tfvars_example` and `migration_notes`.

Files to refactor:
{json.dumps(target_files)}
"""
    if state.get("validation_error"):
        prompt += f"\n\nPREVIOUS TERRAFORM VALIDATION FAILED (Attempt {state['retry_count']}/3). FIX THESE EXACT ERRORS:\n{state['validation_error']}"

    resp = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=RefactorPayload,
        ),
    )
    payload = RefactorPayload.model_validate_json(resp.text)

    written_files = []
    for item in payload.files:
        # Allow .tf and terraform.tfvars.example paths safely inside workspace
        rel_path = Path(item.filename.lstrip("/"))
        if ".." in rel_path.parts:
            continue
        if rel_path.suffix == ".tf" or rel_path.name == "terraform.tfvars.example":
            dest = ws / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(item.content, encoding="utf-8")
            written_files.append(str(rel_path))
    return {
        **state,
        "tfvars_example": payload.tfvars_example,
        "migration_notes": payload.migration_notes,
        "logs": state["logs"] + [f"Gemini refactored {written_files} (attempt {state['retry_count'] + 1})."],
    }
def validate_node(state: FactoryState) -> FactoryState:
    ws = Path(state["workspace"])
    passed, output = validate_terraform(ws)
    retries = state["retry_count"] + (0 if passed else 1)
    return {
        **state,
        "validation_passed": passed,
        "validation_error": "" if passed else output,
        "retry_count": retries,
        "logs": state["logs"] + [f"Sandbox validation: {'PASSED' if passed else f'FAILED (retry {retries}/3)'}"],
    }

def should_retry(state: FactoryState) -> str:
    if state["validation_passed"]:
        return "publish"
    if state["retry_count"] < 3:
        return "refactor"
    return "publish"  # Proceed with PR noting validation warning, or change to END to abort

def publish_node(state: FactoryState) -> FactoryState:
    ws = Path(state["workspace"])
    notes = state["migration_notes"]
    if not state["validation_passed"]:
        notes += f"\n\n## Validation Warning\nAuto-healing exhausted 3 retries. Last error:\n```\n{state['validation_error']}\n```"

    pr_url = create_module_pr(
        target_repo_name=state["target_repo"],
        upstream_slug=state["upstream_slug"],
        upstream_tag=state["upstream_tag"],
        workspace=ws,
        tfvars_example=state["tfvars_example"],
        migration_notes=notes,
    )
    return {
        **state,
        "pr_url": pr_url,
        "logs": state["logs"] + [f"Pull Request created: {pr_url}"],
    }

def build_factory_graph():
    g = StateGraph(FactoryState)
    g.add_node("ingest", ingest_node)
    g.add_node("scan", scan_node)
    g.add_node("refactor", refactor_node)
    g.add_node("validate", validate_node)
    g.add_node("publish", publish_node)

    g.set_entry_point("ingest")
    g.add_edge("ingest", "scan")
    g.add_edge("scan", "refactor")
    g.add_edge("refactor", "validate")
    g.add_conditional_edges("validate", should_retry, {"refactor": "refactor", "publish": "publish"})
    g.add_edge("publish", END)
    return g.compile()
