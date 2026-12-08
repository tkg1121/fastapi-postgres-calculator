"""FastAPI routes and error handling for the calculator."""

import logging
import math
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, FiniteFloat, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.database import get_database_name
from app.auth import router as auth_router
from app.calculation_routes import router as calculations_router
from app.operations import add, divide, multiply, subtract
from app.users import router as users_router


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)
app = FastAPI(title="FastAPI Calculator")
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(calculations_router)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent / "templates"))
OPERATIONS = {"add": add, "subtract": subtract, "multiply": multiply, "divide": divide}


class OperationRequest(BaseModel):
    """Two finite JSON numbers supplied to an arithmetic endpoint."""

    a: FiniteFloat = Field(description="The first number")
    b: FiniteFloat = Field(description="The second number")

    @field_validator("a", "b", mode="before")
    @classmethod
    def validate_numbers(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Both a and b must be numbers.")
        return value


class OperationResponse(BaseModel):
    result: FiniteFloat


class ErrorResponse(BaseModel):
    error: str


def request_log_path(request: Request) -> str:
    """Avoid logging arbitrary text supplied as a user-id path parameter."""
    if request.url.path in {"/users/register", "/users/login"}:
        return request.url.path
    if request.url.path.startswith("/users/"):
        return "/users/{user_id}"
    if request.url.path.startswith("/calculations/"):
        return "/calculations/{calculation_id}"
    return request.url.path


@app.middleware("http")
async def log_request(request: Request, call_next):
    """Record the method, path, and status without logging request bodies."""
    response = await call_next(request)
    logger.info("method=%s path=%s status=%s", request.method, request_log_path(request), response.status_code)
    return response


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    logger.warning("HTTP error path=%s status=%s error=%s", request_log_path(request), exc.status_code, exc.detail)
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail}, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    if request.url.path in {"/register", "/login", "/users"} or request.url.path.startswith("/users/"):
        # Validation errors can contain raw inputs or user-chosen JSON keys.
        logger.warning("User request validation failed")
        return JSONResponse(status_code=422, content={"error": "Invalid user data."})
    if request.url.path == "/calculations" or request.url.path.startswith("/calculations/"):
        logger.warning("Calculation request validation failed")
        return JSONResponse(status_code=422, content={"error": "Invalid calculation data."})
    messages = "; ".join(f"{error['loc'][-1]}: {error['msg']}" for error in exc.errors())
    logger.warning("Validation error path=%s error=%s", request.url.path, messages)
    return JSONResponse(status_code=400, content={"error": messages})


@app.get("/")
async def read_root(request: Request):
    """Serve the calculator page."""
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/register", include_in_schema=False)
@app.get("/register.html", include_in_schema=False)
async def registration_page(request: Request):
    """Serve the registration form."""
    return templates.TemplateResponse(request=request, name="register.html")


@app.get("/login", include_in_schema=False)
@app.get("/login.html", include_in_schema=False)
async def login_page(request: Request):
    """Serve the login form."""
    return templates.TemplateResponse(request=request, name="login.html")


@app.get("/calculator", include_in_schema=False)
async def calculations_page(request: Request):
    """Serve the authenticated calculation history interface."""
    return templates.TemplateResponse(request=request, name="calculations.html")


@app.get("/health/db", responses={503: {"model": ErrorResponse}})
def database_health():
    """Check the Compose database without creating or changing any records."""
    try:
        return {"status": "ok", "database": get_database_name()}
    except (psycopg.Error, ValueError) as error:
        logger.warning("Database health check failed")
        raise HTTPException(status_code=503, detail="Database unavailable.") from error


def calculate(name: str, operation: OperationRequest) -> OperationResponse:
    """Share result validation and exception handling across the routes."""
    try:
        result = OPERATIONS[name](operation.a, operation.b)
        if not math.isfinite(result):
            raise ValueError("Result is too large for a finite number.")
        return OperationResponse(result=result)
    except ValueError as error:
        logger.warning("operation=%s error=%s", name, error)
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        logger.exception("Unexpected calculation failure operation=%s", name)
        raise HTTPException(status_code=500, detail="Internal Server Error") from error


@app.post("/add", response_model=OperationResponse, responses={400: {"model": ErrorResponse}})
async def add_route(operation: OperationRequest):
    return calculate("add", operation)


@app.post("/subtract", response_model=OperationResponse, responses={400: {"model": ErrorResponse}})
async def subtract_route(operation: OperationRequest):
    return calculate("subtract", operation)


@app.post("/multiply", response_model=OperationResponse, responses={400: {"model": ErrorResponse}})
async def multiply_route(operation: OperationRequest):
    return calculate("multiply", operation)


@app.post("/divide", response_model=OperationResponse, responses={400: {"model": ErrorResponse}})
async def divide_route(operation: OperationRequest):
    return calculate("divide", operation)
