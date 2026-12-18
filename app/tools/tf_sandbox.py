import subprocess
from pathlib import Path
from typing import Tuple

def run_cmd(cmd: list[str], cwd: Path, timeout: int = 120) -> Tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return proc.returncode, proc.stdout, proc.stderr

def validate_terraform(workspace: Path) -> Tuple[bool, str]:
    """Formats, initializes without backend, and validates Terraform HCL."""
    # 1. Format
    run_cmd(["terraform", "fmt", "-recursive"], workspace)

    # 2. Init (backend disabled, no input)
    rc, out, err = run_cmd(
        ["terraform", "init", "-backend=false", "-input=false", "-no-color"],
        workspace,
        timeout=180,
    )
    if rc != 0:
        return False, f"terraform init failed:\n{err}\n{out}"

    # 3. Validate
    rc, out, err = run_cmd(
        ["terraform", "validate", "-no-color"],
        workspace,
        timeout=60,
    )
    if rc != 0:
        return False, f"terraform validate failed:\n{err}\n{out}"

    return True, "Terraform fmt, init, and validate passed."
