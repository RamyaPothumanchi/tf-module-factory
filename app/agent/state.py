from typing import Dict, List, TypedDict

class FactoryState(TypedDict):
    module_name: str
    target_repo: str
    policies: Dict[str, bool]
    workspace: str
    upstream_slug: str
    upstream_tag: str
    violations: Dict[str, List[str]]
    validation_passed: bool
    validation_error: str
    retry_count: int
    tfvars_example: str
    migration_notes: str
    pr_url: str
    logs: List[str]
