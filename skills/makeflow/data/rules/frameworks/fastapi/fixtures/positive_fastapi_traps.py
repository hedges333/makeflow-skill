"""Positive FastAPI fixture triggering bundled FastAPI Semgrep rules."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware import Middleware

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=("*",),
)

ctor_app = FastAPI(
    middleware=[
        Middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=True,
        ),
    ]
)


@app.on_event("startup")
async def legacy_startup() -> None:
  """Deprecated async startup event hook fixture."""
  app.state.ready = True


@app.on_event("shutdown")
def legacy_shutdown() -> None:
  """Deprecated sync shutdown event hook fixture."""
  app.state.ready = False
