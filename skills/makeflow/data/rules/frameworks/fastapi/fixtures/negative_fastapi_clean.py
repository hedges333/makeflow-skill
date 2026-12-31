"""Clean FastAPI fixture that must trigger zero FastAPI Semgrep rules."""

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware import Middleware


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
  """Manage FastAPI startup and shutdown cleanly."""
  app.state.ready = True
  yield
  app.state.ready = False


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://app.example.com"],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)

public_app = FastAPI(lifespan=lifespan)

public_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET"],
)

ctor_app = FastAPI(
    lifespan=lifespan,
    middleware=[
        Middleware(
            CORSMiddleware,
            allow_origins=["https://app.example.com"],
            allow_credentials=True,
        ),
    ],
)
