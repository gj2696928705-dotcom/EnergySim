"""Local-only API. The production bundle is served from web/dist, never the workspace."""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend import __version__
from backend.compare import SCOPE, Comparison, compare
from backend.day_ahead import api as day_ahead
from backend.simulation import Scenario, read_scenario



class InputError(BaseModel):
    detail: str


app = FastAPI(title="EnergySim", version=__version__, docs_url=None, redoc_url=None,
              responses={422: {"model": InputError, "description": "场景输入错误，detail 为定位说明"}})
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])
app.include_router(day_ahead.router)


@app.exception_handler(RequestValidationError)
async def input_error(request: Request, exc: RequestValidationError):
    if request.scope.get("endpoint") in (day_ahead.run, day_ahead.stream):
        await run_in_threadpool(day_ahead.invalidate_failed_run, exc.body)
    details = []
    for error in exc.errors()[:5]:
        field = "".join(f"[{k}]" if isinstance(k, int) else f".{k}"
                        for k in error["loc"] if k != "body").lstrip(".")
        if error["type"] == "greater_than_equal":
            message = f"值 {error['input']} 必须大于等于 {error['ctx']['ge']:g}"
        else:
            message = error["msg"].removeprefix("Value error, ")
        details.append(f"{field} {message}")
    body = InputError(detail="场景输入错误：" + "；".join(details))
    return JSONResponse(status_code=422, content=body.model_dump())


@app.get("/api/example")
def example() -> Scenario:
    return read_scenario()


@app.post("/api/validate")
def validate(scenario: Scenario) -> Scenario:
    return scenario


@app.post("/api/compare", description=SCOPE)
def run(scenario: Scenario) -> Comparison:
    return compare(scenario)


dist = Path(__file__).resolve().parents[2] / "web" / "dist"
if (dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=dist, html=True), name="web")
