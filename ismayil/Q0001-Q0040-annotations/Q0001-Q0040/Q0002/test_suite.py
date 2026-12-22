from __future__ import annotations

import importlib
import sys
import textwrap
from itertools import count
from types import ModuleType

import pytest

from flask import Flask
from flask.cli import NoAppException
from flask.cli import find_app_by_string
from flask.cli import find_best_app
from flask.cli import locate_app


@pytest.fixture
def module_writer(tmp_path, monkeypatch):
    """Create importable modules in an isolated directory and clean up imports."""
    monkeypatch.syspath_prepend(str(tmp_path))
    written_names = set()
    counter = count()

    def write(source, name=None):
        if name is None:
            name = f"_flask_cli_generated_{next(counter)}"

        parts = name.split(".")
        directory = tmp_path

        for depth, part in enumerate(parts[:-1], start=1):
            directory = directory / part
            directory.mkdir(exist_ok=True)
            init_file = directory / "__init__.py"
            if not init_file.exists():
                init_file.write_text("", encoding="utf-8")
            written_names.add(".".join(parts[:depth]))

        (directory / f"{parts[-1]}.py").write_text(
            textwrap.dedent(source), encoding="utf-8"
        )
        written_names.add(name)
        importlib.invalidate_caches()
        return name

    yield write

    for name in sorted(written_names, key=len, reverse=True):
        sys.modules.pop(name, None)


def test_locate_app_imports_module_and_uses_preferred_app(module_writer):
    module_name = module_writer(
        """
        from flask import Flask

        application = Flask("application")
        app = Flask("preferred")
        """
    )

    result = locate_app(module_name, None)

    module = sys.modules[module_name]
    assert result is module.app
    assert result is not module.application


def test_locate_app_delegates_explicit_names_and_factory_calls(module_writer):
    module_name = module_writer(
        """
        from flask import Flask

        selected = Flask("selected")

        def build(label, count=1):
            app = Flask(label)
            app.config["BUILD_INFO"] = (label, count)
            return app
        """
    )

    variable_result = locate_app(module_name, " selected ")
    module = sys.modules[module_name]
    assert variable_result is module.selected

    factory_result = locate_app(module_name, 'build("made", count=3)')
    assert isinstance(factory_result, Flask)
    assert factory_result.name == "made"
    assert factory_result.config["BUILD_INFO"] == ("made", 3)


def test_locate_app_uses_the_imported_dotted_submodule(module_writer):
    module_name = module_writer(
        """
        from flask import Flask

        app = Flask(__name__)
        """,
        name="_flask_cli_package.actual_app",
    )

    result = locate_app(module_name, None)

    imported_module = sys.modules[module_name]
    assert result is imported_module.app
    assert sys.modules["_flask_cli_package"].actual_app is imported_module


def test_locate_app_handles_a_missing_module_according_to_flag(monkeypatch):
    module_name = "_flask_cli_missing_6c4d3f0c_9d12"
    monkeypatch.delitem(sys.modules, module_name, raising=False)

    assert locate_app(module_name, None, raise_if_not_found=False) is None

    with pytest.raises(NoAppException) as exc_info:
        locate_app(module_name, None)

    assert str(exc_info.value) == f"Could not import {module_name!r}."


@pytest.mark.parametrize("raise_if_not_found", [True, False])
def test_locate_app_wraps_an_import_error_raised_inside_the_module(
    module_writer, raise_if_not_found
):
    missing_dependency = "_flask_cli_absent_dependency_81f7"
    module_name = module_writer(f"import {missing_dependency}\n")

    with pytest.raises(NoAppException) as exc_info:
        locate_app(
            module_name,
            None,
            raise_if_not_found=raise_if_not_found,
        )

    message = str(exc_info.value)
    assert f"While importing {module_name!r}, an ImportError was raised:" in message
    assert "Traceback (most recent call last)" in message
    assert missing_dependency in message


def test_locate_app_propagates_non_import_errors(module_writer):
    module_name = module_writer(
        'raise RuntimeError("module initialization failed")\n'
    )

    with pytest.raises(RuntimeError, match="^module initialization failed$"):
        locate_app(module_name, None)


def test_find_best_app_honors_name_precedence_and_finds_a_unique_instance():
    module = ModuleType("preferred_apps")
    module.application = Flask("application")
    module.other = Flask("other")

    # A preferred name wins even though the module contains multiple apps.
    assert find_best_app(module) is module.application

    module.app = Flask("app")
    assert find_best_app(module) is module.app

    unique_module = ModuleType("unique_app")
    unique_module.app = object()
    unique_module.application = None
    unique_module.custom_name = Flask("custom")
    assert find_best_app(unique_module) is unique_module.custom_name


@pytest.mark.parametrize("factory_name", ["create_app", "make_app"])
def test_find_best_app_calls_supported_factories(factory_name):
    module = ModuleType(f"factory_{factory_name}")
    expected = Flask(f"made_by_{factory_name}")

    def factory():
        return expected

    setattr(module, factory_name, factory)
    assert find_best_app(module) is expected


def test_find_best_app_skips_a_factory_that_does_not_return_an_app():
    module = ModuleType("factory_fallback")
    module.create_app = lambda: object()
    expected = Flask("fallback")

    def make_app():
        return expected

    module.make_app = make_app
    assert find_best_app(module) is expected


def test_find_best_app_reports_multiple_or_missing_applications():
    multiple = ModuleType("multiple_apps")
    multiple.first = Flask("first")
    multiple.second = Flask("second")

    with pytest.raises(NoAppException) as multiple_error:
        find_best_app(multiple)
    assert "Detected multiple Flask applications in module 'multiple_apps'." in str(
        multiple_error.value
    )
    assert "Use 'multiple_apps:name'" in str(multiple_error.value)

    empty = ModuleType("empty_app_module")
    with pytest.raises(NoAppException) as empty_error:
        find_best_app(empty)
    assert str(empty_error.value) == (
        "Failed to find Flask application or factory in module "
        "'empty_app_module'. Use 'empty_app_module:name' to specify one."
    )


def test_find_best_app_distinguishes_bad_factory_signature_from_internal_error():
    requires_args = ModuleType("factory_requires_args")

    def create_app(required):
        return Flask(required)

    requires_args.create_app = create_app
    with pytest.raises(NoAppException) as signature_error:
        find_best_app(requires_args)
    assert "could not call it without arguments" in str(signature_error.value)
    assert "factory_requires_args:create_app(args)" in str(signature_error.value)

    broken = ModuleType("broken_factory")

    def broken_factory():
        raise TypeError("failure inside factory")

    broken.create_app = broken_factory
    with pytest.raises(TypeError, match="failure inside factory"):
        find_best_app(broken)


def test_find_app_by_string_returns_variables_and_calls_factories_with_literals():
    module = ModuleType("string_lookup")
    module.app = Flask("variable")
    assert find_app_by_string(module, " app ") is module.app

    def build(name="default", copies=1, *, enabled=False, options=None):
        app = Flask(name)
        app.config["FACTORY_ARGUMENTS"] = (name, copies, enabled, options)
        return app

    module.build = build

    default_result = find_app_by_string(module, "build")
    assert default_result.name == "default"
    assert default_result.config["FACTORY_ARGUMENTS"] == (
        "default",
        1,
        False,
        None,
    )

    result = find_app_by_string(
        module,
        'build("demo", 2, enabled=True, options={"items": [1, 2]})',
    )

    assert result.name == "demo"
    assert result.config["FACTORY_ARGUMENTS"] == (
        "demo",
        2,
        True,
        {"items": [1, 2]},
    )


@pytest.mark.parametrize(
    ("expression", "expected_message"),
    [
        (
            "app(",
            "Failed to parse 'app(' as an attribute name or function call.",
        ),
        (
            "build.name",
            "Failed to parse 'build.name' as an attribute name or function call.",
        ),
        (
            "build.name()",
            "Function reference must be a simple name: 'build.name()'.",
        ),
        (
            "build(unknown)",
            "Failed to parse arguments as literal values: 'build(unknown)'.",
        ),
        (
            "missing",
            "Failed to find attribute 'missing' in 'string_errors'.",
        ),
        (
            "value",
            "A valid Flask application was not obtained from 'string_errors:value'.",
        ),
        (
            "not_app()",
            "A valid Flask application was not obtained from "
            "'string_errors:not_app()'.",
        ),
    ],
)
def test_find_app_by_string_reports_invalid_expressions_and_results(
    expression, expected_message
):
    module = ModuleType("string_errors")
    module.value = object()
    module.not_app = lambda: object()

    with pytest.raises(NoAppException) as exc_info:
        find_app_by_string(module, expression)

    assert str(exc_info.value) == expected_message


def test_find_app_by_string_distinguishes_wrong_arguments_from_internal_error():
    requires_args = ModuleType("string_requires_args")

    def build(required):
        return Flask(required)

    requires_args.build = build
    with pytest.raises(NoAppException) as signature_error:
        find_app_by_string(requires_args, "build()")
    assert str(signature_error.value) == (
        "The factory 'build()' in module 'string_requires_args' could not be "
        "called with the specified arguments."
    )

    broken = ModuleType("string_broken_factory")

    def broken_factory():
        raise TypeError("factory body failed")

    broken.build = broken_factory
    with pytest.raises(TypeError, match="factory body failed"):
        find_app_by_string(broken, "build()")
