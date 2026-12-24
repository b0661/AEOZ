"""Problem responses keep server diagnostics private and preserve public errors."""

from uuid import uuid4

import pytest
from fastapi import Body, FastAPI, HTTPException
from fastapi.testclient import TestClient
from loguru import logger

from aeoz.applications.aeoz.api.error import EOSProblem, register_problem_handlers
from aeoz.optimization.optimizer import OptimizerProblem


@pytest.mark.parametrize("api_level", ["TRACE", "DEBUG", "INFO", "WARNING", "ERROR"])
@pytest.mark.parametrize("unexpected", [False, True])
def test_problem_responses_keep_diagnostics_in_logs(config_eos, api_level, unexpected):
    config_eos.logging.api_level = api_level
    app = FastAPI()
    register_problem_handlers(app)
    private_detail = "Database failed at /private/server.db with password=secret"

    @app.get("/failure")
    def failure():
        try:
            raise RuntimeError(private_detail)
        except RuntimeError as exc:
            if unexpected:
                raise
            raise EOSProblem(
                status=503,
                title="Service Unavailable",
                detail="The service is temporarily unavailable.",
                type="/problems/service-unavailable",
                cause=exc,
            ) from exc

    logs: list[str] = []
    sink_id = logger.add(logs.append, level="ERROR", backtrace=False, diagnose=False)
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/failure?token=private-query-token")
    finally:
        logger.remove(sink_id)

    status = 500 if unexpected else 503
    assert response.status_code == status
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "/problems/internal-server-error"
        if unexpected
        else "/problems/service-unavailable",
        "title": "Internal Server Error" if unexpected else "Service Unavailable",
        "status": status,
        "detail": (
            "An unexpected error occurred."
            if unexpected
            else "The service is temporarily unavailable."
        ),
        "instance": "/failure",
    }
    assert private_detail not in response.text
    assert "private-query-token" not in response.text
    assert any(private_detail in message and "Traceback" in message for message in logs)


def test_http_and_validation_errors_preserve_public_details():
    app = FastAPI()
    register_problem_handlers(app)

    @app.get("/missing")
    def missing():
        raise HTTPException(status_code=404, detail="The requested item does not exist.")

    @app.get("/validate")
    def validate(value: int):
        return {"value": value}

    with TestClient(app) as client:
        missing_response = client.get("/missing")
        validation_response = client.get("/validate?value=private-invalid-input")

    assert missing_response.status_code == 404
    assert missing_response.headers["content-type"] == "application/problem+json"
    assert missing_response.json() == {
        "type": "about:blank",
        "title": "HTTP Error",
        "status": 404,
        "detail": "The requested item does not exist.",
        "instance": "/missing",
    }
    assert validation_response.status_code == 422
    assert validation_response.headers["content-type"] == "application/problem+json"
    assert validation_response.json() == {
        "type": "/problems/validation",
        "title": "Validation Error",
        "status": 422,
        "detail": "query.value: Input should be a valid integer, "
        "unable to parse string as an integer",
        "instance": "/validate",
    }
    assert "private-invalid-input" not in validation_response.text


def test_validation_errors_are_logged_without_the_rejected_input() -> None:
    """A rejected credential reaches neither the response nor the log."""
    app = FastAPI()
    register_problem_handlers(app)

    @app.put("/settings")
    def settings(value: int = Body(..., embed=True)) -> dict[str, int]:
        return {"value": value}

    logs: list[str] = []
    sink_id = logger.add(logs.append, level="TRACE", backtrace=False, diagnose=False)
    try:
        with TestClient(app) as client:
            response = client.put("/settings", json={"value": "private-rejected-token"})
    finally:
        logger.remove(sink_id)

    assert response.status_code == 422
    assert "private-rejected-token" not in response.text
    assert not any("private-rejected-token" in message for message in logs)
    assert any("Request validation failed for /settings" in message for message in logs)
    assert any("int_parsing" in message and "value" in message for message in logs)


class TestValidationErrorSchema:
    def test_openapi_describes_the_problem_response(self) -> None:
        app = FastAPI()
        register_problem_handlers(app)

        @app.get("/validate")
        def validate(value: int) -> None:
            raise EOSProblem(
                status=422, title="Failed", detail="Planning", extensions={"run_id": str(uuid4())}
            )

        for _ in range(2):  # the second call returns the stored schema
            schema = app.openapi()
            response = schema["paths"]["/validate"]["get"]["responses"]["422"]
            assert response["content"] == {
                "application/problem+json": {
                    "schema": {"$ref": "#/components/schemas/ProblemDetails"}
                }
            }
            assert list(schema["components"]["schemas"]) == ["ProblemDetails"]

        with TestClient(app) as client:
            body = client.get("/validate?value=1").json()
        assert body.keys() == schema["components"]["schemas"]["ProblemDetails"]["properties"].keys()


class TestProblemHandlers:
    """The handlers write the traceback of a server error and not of a client error."""

    def test_client_errors_log_no_traceback(self, caplog: pytest.LogCaptureFixture) -> None:
        app = FastAPI()
        register_problem_handlers(app)

        @app.get("/missing")
        def missing() -> None:
            raise HTTPException(status_code=404, detail="The requested item does not exist.")

        @app.get("/validate")
        def validate(value: int) -> dict[str, int]:
            return {"value": value}

        with TestClient(app) as client:
            missing_response = client.get("/missing")
            validation_response = client.get("/validate?value=private-invalid-input")

        assert missing_response.status_code == 404
        assert validation_response.status_code == 422
        assert "Traceback" not in caplog.text

    def test_server_error_logs_traceback(self, caplog: pytest.LogCaptureFixture) -> None:
        app = FastAPI()
        register_problem_handlers(app)

        @app.get("/unavailable")
        def unavailable() -> None:
            raise HTTPException(status_code=503, detail="The service is temporarily unavailable.")

        with TestClient(app) as client:
            response = client.get("/unavailable")

        assert response.status_code == 503
        assert "Traceback" in caplog.text

    def test_problems_of_the_application_and_of_optimizers(self) -> None:
        """An EOSProblem keeps its extension members; an OptimizerProblem has none."""
        app = FastAPI()
        register_problem_handlers(app)

        @app.get("/application")
        def application() -> None:
            raise EOSProblem(
                status=503,
                title="Prediction update failed",
                detail="A provider failed.",
                extensions={"run_id": "run-1", "status": 200},
            )

        @app.get("/optimizer")
        def optimizer() -> None:
            raise OptimizerProblem(status=404, title="No solution", detail="Not yet.")

        with TestClient(app) as client:
            application_response = client.get("/application")
            optimizer_response = client.get("/optimizer")

        body = application_response.json()
        assert application_response.status_code == 503
        # An extension member never replaces a standard member.
        assert (body["run_id"], body["status"]) == ("run-1", 503)
        assert optimizer_response.status_code == 404
        assert optimizer_response.json()["title"] == "No solution"
