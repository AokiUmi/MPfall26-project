from urllib.parse import urlsplit

import pytest
from flask import Blueprint
from flask import Flask
from flask import request
from werkzeug.exceptions import BadRequestKeyError
from werkzeug.exceptions import HTTPException
from werkzeug.exceptions import NotFound
from werkzeug.routing import RequestRedirect


@pytest.fixture
def app(tmp_path):
    application = Flask(
        __name__,
        static_folder=None,
        instance_path=str(tmp_path / "instance"),
    )
    application.config.update(
        TESTING=True,
        DEBUG=False,
        TRAP_HTTP_EXCEPTIONS=False,
        TRAP_BAD_REQUEST_ERRORS=None,
    )
    return application


def _call_handle_user_exception(app, error):
    with app.test_request_context("/"):
        try:
            raise error
        except Exception as caught:
            return app.handle_user_exception(caught)


def test_http_error_handler_response_is_finalized(app):
    error = NotFound("missing resource")
    seen = []

    @app.get("/missing")
    def missing():
        raise error

    def handle_404(caught):
        seen.append(caught)
        return "custom body", 410, {"X-Error-Handler": "404"}

    assert app.ensure_sync(handle_404) is handle_404
    app.register_error_handler(404, handle_404)

    response = app.test_client().get("/missing")

    assert response.status_code == 410
    assert response.get_data(as_text=True) == "custom body"
    assert response.headers["X-Error-Handler"] == "404"
    assert len(seen) == 1
    assert seen[0] is error


def test_http_exception_without_handler_uses_its_own_response(app):
    @app.get("/missing")
    def missing():
        raise NotFound()

    response = app.test_client().get("/missing")

    assert response.status_code == 404
    assert response.content_type == "text/html; charset=utf-8"
    assert b"404 Not Found" in response.data


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(HTTPException("proxy failure"), id="without-code"),
        pytest.param(RequestRedirect("/elsewhere"), id="routing-exception"),
    ],
)
def test_http_exceptions_that_bypass_handlers_are_returned_unchanged(app, error):
    calls = []

    def unexpected_handler(caught):
        calls.append(caught)
        return "unexpectedly handled"

    app.register_error_handler(HTTPException, unexpected_handler)

    result = _call_handle_user_exception(app, error)

    assert result is error
    assert calls == []


def test_routing_redirect_bypasses_handlers_in_request_workflow(app):
    calls = []

    @app.get("/items/")
    def items():
        return "items"

    def unexpected_handler(error):
        calls.append(error)
        return "unexpectedly handled"

    app.register_error_handler(308, unexpected_handler)
    app.register_error_handler(HTTPException, unexpected_handler)

    response = app.test_client().get("/items")

    assert response.status_code == 308
    assert urlsplit(response.headers["Location"]).path == "/items/"
    assert calls == []


@pytest.mark.parametrize(
    ("selected", "expected"),
    [
        pytest.param(
            ("bp_code", "app_code", "bp_class", "app_class"),
            "bp_code",
            id="blueprint-code-first",
        ),
        pytest.param(
            ("app_code", "bp_class", "app_class"),
            "app_code",
            id="app-code-before-blueprint-class",
        ),
        pytest.param(
            ("bp_class", "app_class"),
            "bp_class",
            id="blueprint-class-before-app-class",
        ),
        pytest.param(("app_class",), "app_class", id="app-class-fallback"),
    ],
)
def test_http_error_handler_precedence(app, selected, expected):
    calls = []
    blueprint = Blueprint("content", __name__)

    @blueprint.get("/resource")
    def resource():
        raise NotFound("resource")

    def make_handler(label):
        def handle(error):
            calls.append(label)
            return label

        return handle

    registrations = {
        "bp_code": (blueprint, 404),
        "app_code": (app, 404),
        "bp_class": (blueprint, HTTPException),
        "app_class": (app, HTTPException),
    }
    for label in selected:
        owner, code_or_class = registrations[label]
        owner.register_error_handler(code_or_class, make_handler(label))

    app.register_blueprint(blueprint)
    response = app.test_client().get("/resource")

    assert response.status_code == 200
    assert response.get_data(as_text=True) == expected
    assert calls == [expected]


def test_blueprint_non_http_handler_uses_mro_before_app_handler(app):
    calls = []

    class BaseViewError(Exception):
        pass

    class SpecificViewError(BaseViewError):
        pass

    error = SpecificViewError("boom")
    blueprint = Blueprint("api", __name__)

    @blueprint.get("/failure")
    def failure():
        raise error

    def make_handler(label):
        def handle(caught):
            calls.append((label, caught))
            return f"{label}: {caught}", 422

        return handle

    app.register_error_handler(SpecificViewError, make_handler("app-specific"))
    blueprint.register_error_handler(BaseViewError, make_handler("blueprint-base"))
    app.register_blueprint(blueprint)

    response = app.test_client().get("/failure")

    assert response.status_code == 422
    assert response.get_data(as_text=True) == "blueprint-base: boom"
    assert len(calls) == 1
    assert calls[0][0] == "blueprint-base"
    assert calls[0][1] is error


def test_unhandled_non_http_exception_reraises_same_instance(app):
    class ViewFailure(RuntimeError):
        pass

    error = ViewFailure("unhandled")

    @app.get("/failure")
    def failure():
        raise error

    with pytest.raises(ViewFailure) as caught:
        app.test_client().get("/failure")

    assert caught.value is error


def test_trap_http_exceptions_reraises_instead_of_using_http_response(app):
    app.config["TRAP_HTTP_EXCEPTIONS"] = True
    error = NotFound("trapped")

    @app.get("/trapped")
    def trapped():
        raise error

    with pytest.raises(NotFound) as caught:
        app.test_client().get("/trapped")

    assert caught.value is error


@pytest.mark.parametrize(
    ("debug", "trap_bad_request", "is_trapped", "shows_exception"),
    [
        pytest.param(False, None, False, False, id="default"),
        pytest.param(False, False, False, False, id="explicitly-disabled"),
        pytest.param(True, None, True, True, id="debug-default-trap"),
        pytest.param(False, True, True, True, id="explicit-trap"),
        pytest.param(True, False, False, True, id="debug-with-trap-disabled"),
    ],
)
def test_bad_request_key_error_trapping_and_description(
    app, debug, trap_bad_request, is_trapped, shows_exception
):
    app.debug = debug
    app.config["TRAP_BAD_REQUEST_ERRORS"] = trap_bad_request
    error = BadRequestKeyError("color")

    with app.test_request_context("/", method="POST"):
        try:
            raise error
        except BadRequestKeyError as caught:
            if is_trapped:
                with pytest.raises(BadRequestKeyError) as raised:
                    app.handle_user_exception(caught)
                assert raised.value is error
            else:
                assert app.handle_user_exception(caught) is error

    assert error.key_arg == "color"
    assert error.show_exception is shows_exception
    assert ("color" in error.get_description()) is shows_exception


def test_missing_form_key_reaches_registered_handler_with_details(app):
    app.config["TRAP_BAD_REQUEST_ERRORS"] = True
    seen = []

    @app.post("/submit")
    def submit():
        return request.form["color"]

    @app.errorhandler(BadRequestKeyError)
    def missing_key(error):
        seen.append(error)
        return {"missing": error.key_arg, "shown": error.show_exception}, 422

    response = app.test_client().post("/submit", data={"other": "value"})

    assert response.status_code == 422
    assert response.get_json() == {"missing": "color", "shown": True}
    assert len(seen) == 1
    assert isinstance(seen[0], BadRequestKeyError)
    assert seen[0].show_exception is True
    assert "color" in seen[0].get_description()
