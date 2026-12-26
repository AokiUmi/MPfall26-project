from __future__ import annotations

import os
import sys
from textwrap import dedent

import pytest
from flask import Flask
from flask.cli import NoAppException
from flask.cli import ScriptInfo
from flask.cli import locate_app
from flask.cli import prepare_import


NO_APP_MESSAGE = (
    "Could not locate a Flask application. Use the 'flask --app' option, "
    "'FLASK_APP' environment variable, or a 'wsgi.py' or 'app.py' file in "
    "the current directory."
)


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch):
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.setattr(sys, "path", sys.path.copy())


@pytest.fixture
def clean_modules():
    """Remove selected import roots, then restore any host modules."""
    roots = set()
    original = {}

    def clean(name):
        roots.add(name)
        for module_name in list(sys.modules):
            if module_name == name or module_name.startswith(f"{name}."):
                original.setdefault(module_name, sys.modules[module_name])
                sys.modules.pop(module_name, None)

    yield clean

    for module_name in list(sys.modules):
        if any(
            module_name == root or module_name.startswith(f"{root}.")
            for root in roots
        ):
            sys.modules.pop(module_name, None)
    sys.modules.update(original)


@pytest.fixture
def isolated_discovery_dir(tmp_path, monkeypatch, clean_modules):
    """Isolate the generic module names used by default file discovery."""
    clean_modules("wsgi")
    clean_modules("app")
    monkeypatch.chdir(tmp_path)
    # A similarly named host module must not satisfy either discovery import.
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    return tmp_path


def write_default_app(path, source_name):
    path.write_text(
        "from flask import Flask\n"
        "app = Flask(__name__)\n"
        f"app.config['SOURCE'] = {source_name!r}\n"
        "@app.get('/')\n"
        "def index():\n"
        f"    return {source_name!r}\n",
        encoding="utf-8",
    )


def test_callback_takes_precedence_and_result_is_cached(monkeypatch):
    monkeypatch.setenv("FLASK_DEBUG", "1")
    app = Flask("callback_for_script_info_test")

    @app.get("/")
    def index():
        return "callback"

    calls = []

    def create_app():
        calls.append("factory")
        return app

    info = ScriptInfo(
        app_import_path="module_that_must_not_be_imported:app",
        create_app=create_app,
    )

    assert info.load_app() is app
    assert app.debug is True

    # A cached app is returned without invoking the factory or recomputing debug.
    monkeypatch.setenv("FLASK_DEBUG", "0")
    assert info.load_app() is app
    assert calls == ["factory"]
    assert app.debug is True

    response = app.test_client().get("/")
    assert response.status_code == 200
    assert response.get_data(as_text=True) == "callback"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1", True),
        ("TrUe", True),
        ("yes", True),
        ("off", True),
        ("0", False),
        ("False", False),
        ("no", False),
        ("", False),
    ],
)
def test_load_app_updates_debug_through_environment(
    monkeypatch, value, expected
):
    monkeypatch.setenv("FLASK_DEBUG", value)
    app = Flask("debug_for_script_info_test")
    app.debug = not expected

    loaded = ScriptInfo(create_app=lambda: app).load_app()

    assert loaded is app
    assert loaded.debug is expected
    assert loaded.config["DEBUG"] is expected


def test_load_app_can_leave_debug_untouched(monkeypatch):
    monkeypatch.setenv("FLASK_DEBUG", "0")
    app = Flask("preserved_debug_for_script_info_test")
    app.debug = True

    loaded = ScriptInfo(
        create_app=lambda: app, set_debug_flag=False
    ).load_app()

    assert loaded is app
    assert loaded.debug is True
    assert loaded.config["DEBUG"] is True


def test_file_import_path_calls_named_factory_with_literal_arguments(
    tmp_path, clean_modules
):
    module_name = "factory_entry_for_script_info_test"
    clean_modules(module_name)
    module_path = tmp_path / f"{module_name}.py"
    module_path.write_text(
        dedent(
            """
            from flask import Flask

            def create_app(label, amount):
                app = Flask(__name__)
                app.config["LABEL"] = label
                app.config["AMOUNT"] = amount

                @app.get("/")
                def index():
                    return f"{label}:{amount}"

                return app
            """
        ),
        encoding="utf-8",
    )

    # A colon in a literal argument is part of the name expression, not another
    # import-path separator.
    info = ScriptInfo(
        app_import_path=f"{module_path}:create_app('imported:demo', 3)"
    )
    app = info.load_app()

    assert app is info.load_app()
    assert app.config["LABEL"] == "imported:demo"
    assert app.config["AMOUNT"] == 3
    assert app.test_client().get("/").get_data(as_text=True) == "imported:demo:3"


def test_explicit_import_path_without_name_finds_default_app(
    tmp_path, clean_modules
):
    module_name = "implicit_entry_for_script_info_test"
    clean_modules(module_name)
    module_path = tmp_path / f"{module_name}.py"
    write_default_app(module_path, "explicit-module")

    app = ScriptInfo(app_import_path=str(module_path)).load_app()

    assert app is sys.modules[module_name].app
    assert app.config["SOURCE"] == "explicit-module"
    assert (
        app.test_client().get("/").get_data(as_text=True)
        == "explicit-module"
    )


def test_package_init_import_path_uses_prepare_import_and_named_app(
    tmp_path, clean_modules
):
    package_name = "outer_for_script_info_test"
    clean_modules(package_name)
    package = tmp_path / package_name
    inner = package / "inner"
    inner.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    init_path = inner / "__init__.py"
    init_path.write_text(
        dedent(
            """
            from flask import Flask

            application = Flask(__name__)

            @application.get("/")
            def index():
                return "package"
            """
        ),
        encoding="utf-8",
    )

    import_name = prepare_import(str(init_path))
    search_path = os.path.realpath(tmp_path)
    assert import_name == f"{package_name}.inner"
    assert sys.path[0] == search_path
    path_count = sys.path.count(search_path)
    assert path_count == 1

    app = ScriptInfo(
        app_import_path=f"{init_path}:application"
    ).load_app()

    assert app is sys.modules[import_name].application
    assert app.test_client().get("/").get_data(as_text=True) == "package"
    # The second prepare_import call must not insert the same search path again.
    assert sys.path.count(search_path) == path_count


@pytest.mark.parametrize(
    ("files", "expected_source", "expected_module", "not_imported"),
    [
        (
            {"app.py": "app-file"},
            "app-file",
            "app",
            "wsgi",
        ),
        (
            {"wsgi.py": "wsgi-file", "app.py": "app-file"},
            "wsgi-file",
            "wsgi",
            "app",
        ),
    ],
    ids=["app-py-fallback", "wsgi-py-takes-precedence"],
)
def test_default_file_discovery(
    isolated_discovery_dir,
    files,
    expected_source,
    expected_module,
    not_imported,
):
    for filename, source_name in files.items():
        write_default_app(isolated_discovery_dir / filename, source_name)

    info = ScriptInfo()
    app = info.load_app()

    assert app.config["SOURCE"] == expected_source
    assert expected_module in sys.modules
    assert not_imported not in sys.modules
    assert info.load_app() is app
    response = app.test_client().get("/")
    assert response.status_code == 200
    assert response.get_data(as_text=True) == expected_source


def test_no_import_path_or_default_file_raises_clear_error(
    isolated_discovery_dir,
):
    with pytest.raises(NoAppException) as caught:
        ScriptInfo().load_app()

    assert str(caught.value) == NO_APP_MESSAGE


def test_existing_wsgi_without_app_does_not_fall_back_to_app_py(
    isolated_discovery_dir,
):
    (isolated_discovery_dir / "wsgi.py").write_text(
        "value = 1\n", encoding="utf-8"
    )
    write_default_app(
        isolated_discovery_dir / "app.py", "must-not-load"
    )

    with pytest.raises(NoAppException) as caught:
        ScriptInfo().load_app()

    assert (
        "Failed to find Flask application or factory in module 'wsgi'."
        in str(caught.value)
    )
    assert "app" not in sys.modules


def test_import_error_inside_explicit_module_is_wrapped(
    tmp_path, monkeypatch, clean_modules
):
    module_name = "broken_entry_for_script_info_test"
    dependency_name = "dependency_absent_for_script_info_test"
    clean_modules(module_name)
    clean_modules(dependency_name)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    module_path = tmp_path / f"{module_name}.py"
    module_path.write_text(
        f"import {dependency_name}\n", encoding="utf-8"
    )

    with pytest.raises(NoAppException) as caught:
        ScriptInfo(app_import_path=str(module_path)).load_app()

    message = str(caught.value)
    assert (
        f"While importing {module_name!r}, an ImportError was raised:"
        in message
    )
    assert f"No module named '{dependency_name}'" in message


def test_locate_app_missing_module_return_or_raise(
    tmp_path, monkeypatch, clean_modules
):
    module_name = "missing_module_for_script_info_test"
    clean_modules(module_name)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])

    assert locate_app(module_name, None, raise_if_not_found=False) is None

    with pytest.raises(NoAppException) as caught:
        locate_app(module_name, None)

    assert str(caught.value) == f"Could not import {module_name!r}."
