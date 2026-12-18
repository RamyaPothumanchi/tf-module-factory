from pathlib import Path
from typing import Dict, List
import hcl2

POLICY_RESOURCES = {
    "strip_iam": {
        "aws_iam_role",
        "aws_iam_policy",
        "aws_iam_role_policy_attachment",
        "aws_iam_instance_profile",
    },
    "strip_sg": {
        "aws_security_group",
        "aws_security_group_rule",
        "aws_vpc_security_group_ingress_rule",
        "aws_vpc_security_group_egress_rule",
    },
    "strip_vpc": {
        "aws_vpc",
        "aws_subnet",
        "aws_db_subnet_group",
        "aws_elasticache_subnet_group",
        "aws_route_table",
        "aws_route_table_association",
    },
}

def scan_module_violations(workspace: Path, policies: Dict[str, bool]) -> Dict[str, List[str]]:
    """Returns a dict mapping filename -> list of violating 'resource_type.resource_name'."""
    forbidden = set()
    for policy_key, enabled in policies.items():
        if enabled:
            forbidden.update(POLICY_RESOURCES.get(policy_key, set()))

    violations: Dict[str, List[str]] = {}
    if not forbidden:
        return violations

    for tf_file in workspace.glob("*.tf"):
        try:
            with open(tf_file, "r", encoding="utf-8") as f:
                parsed = hcl2.load(f)
            found = []
            for block in parsed.get("resource", []):
                for res_type, res_map in block.items():
                    if res_type in forbidden:
                        for res_name in res_map.keys():
                            found.append(f"{res_type}.{res_name}")
            if found:
                violations[tf_file.name] = found
        except Exception as e:
            # Fallback: mark file if hcl2 struggles with complex dynamic blocks
            violations[tf_file.name] = [f"PARSE_WARNING: {e}"]

    return violations
