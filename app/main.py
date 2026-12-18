import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from app.agent.graph import build_factory_graph
from app.tools.github_ops import list_upstream_modules

load_dotenv()
app = FastAPI(title="Internal Terraform Module Factory")
app.mount("/static", StaticFiles(directory="static"), name="static")

graph = build_factory_graph()

@app.get("/api/modules")
def get_modules():
    return {"modules": list_upstream_modules()}

@app.get("/")
def serve_ui():
    return FileResponse(Path("static/index.html"))

@app.get("/api/generate")
async def generate_module(
    module_name: str = Query(...),
    target_repo: str = Query(...),
    strip_iam: bool = Query(True),
    strip_sg: bool = Query(True),
    strip_vpc: bool = Query(True),
):
    async def event_stream():
        workspace = tempfile.mkdtemp(prefix=f"tf-factory-{module_name}-")
        initial_state = {
            "module_name": module_name.strip(),
            "target_repo": target_repo.strip(),
            "policies": {
                "strip_iam": strip_iam,
                "strip_sg": strip_sg,
                "strip_vpc": strip_vpc,
            },
            "workspace": workspace,
            "upstream_slug": "",
            "upstream_tag": "",
            "violations": {},
            "validation_passed": False,
            "validation_error": "",
            "retry_count": 0,
            "tfvars_example": "",
            "migration_notes": "",
            "pr_url": "",
            "logs": [],
        }

        try:
            yield f"data: {json.dumps({'step': 'start', 'message': f'Starting pipeline for {module_name}...'})}\n\n"
            for event in graph.stream(initial_state):
                for node_name, state_update in event.items():
                    payload = {
                        "step": node_name,
                        "message": state_update["logs"][-1] if state_update.get("logs") else f"Completed {node_name}",
                        "validation_passed": state_update.get("validation_passed"),
                        "tfvars_example": state_update.get("tfvars_example", ""),
                        "pr_url": state_update.get("pr_url", ""),
                    }
                    yield f"data: {json.dumps(payload)}\n\n"
                    await asyncio.sleep(0.05)
            yield f"data: {json.dumps({'step': 'done', 'message': 'Pipeline finished.'})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'step': 'error', 'message': str(e)})}\n\n"
        finally:
            shutil.rmtree(workspace, ignore_errors=True)

    return StreamingResponse(event_stream(), media_type="text/event-stream")

