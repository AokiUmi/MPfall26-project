import pytest
from flask import Blueprint
from flask import Flask
from flask import Response
from flask import request


@pytest.fixture
def app():
    application = Flask(__name__)
    application.config.update(TESTING=True)
    return application


def test_nested_preprocessors_run_in_order_and_mutate_view_args(app):
    events = []
    parent = Blueprint("parent", __name__)
    child = Blueprint("child", __name__)

    @app.url_value_preprocessor
    def app_url_values(endpoint, values):
        events.append(("app-url", endpoint, dict(values)))
        values["item"] += "|app"
        return Response("URL preprocessors cannot short-circuit", status=500)

    @parent.url_value_preprocessor
    def parent_url_values(endpoint, values):
        events.append(("parent-url", endpoint, dict(values)))
        values["item"] += "|parent"

    @child.url_value_preprocessor
    def child_url_values(endpoint, values):
        events.append(("child-url", endpoint, dict(values)))
        values["item"] += "|child"

    @app.before_request
    def app_before():
        events.append("app-before")

    @parent.before_request
    def parent_before():
        events.append("parent-before")

    @child.before_request
    def child_before():
        events.append("child-before")

    @child.get("/items/<item>")
    def show(item):
        events.append(("view", item, request.blueprints))
        return item

    parent.register_blueprint(child, url_prefix="/child")
    app.register_blueprint(parent, url_prefix="/parent")

    response = app.test_client().get("/parent/child/items/42")

    assert response.status_code == 200
    assert response.get_data(as_text=True) == "42|app|parent|child"
    assert events == [
        ("app-url", "parent.child.show", {"item": "42"}),
        ("parent-url", "parent.child.show", {"item": "42|app"}),
        (
            "child-url",
            "parent.child.show",
            {"item": "42|app|parent"},
        ),
        "app-before",
        "parent-before",
        "child-before",
        (
            "view",
            "42|app|parent|child",
            ["parent.child", "parent"],
        ),
    ]


@pytest.mark.parametrize(
    ("stop_at", "expected_status", "expected_body", "expected_calls"),
    [
        (
            "app",
            409,
            "stopped by app",
            ["app-url", "bp-url", "app-first"],
        ),
        (
            "blueprint",
            202,
            "stopped by blueprint",
            [
                "app-url",
                "bp-url",
                "app-first",
                "app-second",
                "bp-first",
            ],
        ),
    ],
)
def test_before_request_response_stops_later_callbacks_and_view(
    app, stop_at, expected_status, expected_body, expected_calls
):
    calls = []
    bp = Blueprint("bp", __name__)

    @app.url_value_preprocessor
    def app_url_values(endpoint, values):
        calls.append("app-url")
        return Response("ignored", status=500)

    @bp.url_value_preprocessor
    def bp_url_values(endpoint, values):
        calls.append("bp-url")
        return "also ignored"

    @app.before_request
    def app_first():
        calls.append("app-first")
        if stop_at == "app":
            return Response(
                "stopped by app",
                status=409,
                headers={"X-Stopped-By": "app"},
            )
        return None

    @app.before_request
    def app_second():
        calls.append("app-second")
        return None

    @bp.before_request
    def bp_first():
        calls.append("bp-first")
        if stop_at == "blueprint":
            return (
                "stopped by blueprint",
                202,
                {"X-Stopped-By": "blueprint"},
            )
        return None

    @bp.before_request
    def bp_second():
        calls.append("bp-second")

    @bp.get("/resource/<value>")
    def resource(value):
        calls.append("view")
        return value

    app.register_blueprint(bp)
    response = app.test_client().get("/resource/7")

    assert response.status_code == expected_status
    assert response.get_data(as_text=True) == expected_body
    assert response.headers["X-Stopped-By"] == stop_at
    assert calls == expected_calls


def test_falsey_non_none_before_request_result_still_short_circuits(app):
    calls = []

    @app.get("/")
    def index():
        calls.append("view")
        return "view response"

    @app.before_request
    def continue_processing():
        calls.append("continue")
        return None

    @app.before_request
    def return_empty_body():
        calls.append("empty")
        return ""

    @app.before_request
    def should_not_run():
        calls.append("unreachable")

    with app.test_request_context("/"):
        result = app.preprocess_request()

    assert result == ""
    assert result is not None
    assert calls == ["continue", "empty"]

    calls.clear()
    response = app.test_client().get("/")

    assert response.status_code == 200
    assert response.data == b""
    assert calls == ["continue", "empty"]


def test_app_preprocessing_can_short_circuit_routing_failure(app):
    seen = []
    bp = Blueprint("unused", __name__)

    @app.url_value_preprocessor
    def app_url_values(endpoint, values):
        seen.append(("app-url", endpoint, values))
        return "ignored"

    @app.before_request
    def handle_before_dispatch():
        seen.append(("app-before", request.endpoint, request.blueprints))
        return Response("handled before routing error", status=200)

    @bp.url_value_preprocessor
    def unused_url_values(endpoint, values):
        seen.append(("unused-url", endpoint, values))

    @bp.before_request
    def unused_before():
        seen.append(("unused-before", request.endpoint))

    app.register_blueprint(bp, url_prefix="/unused")
    response = app.test_client().get("/missing")

    assert response.status_code == 200
    assert response.get_data(as_text=True) == "handled before routing error"
    assert seen == [
        ("app-url", None, None),
        ("app-before", None, []),
    ]
