from unittest.mock import patch

from flask import Flask
from flask.cli import ScriptInfo


def assert_app_is_loaded_from_file(tmp_path):
    module_file = tmp_path / "synthetic_flask_config_q0009.py"
    module_file.write_text('from flask import Flask\napp = Flask("fixture_app")\n', encoding="utf-8")
    info = ScriptInfo(app_import_path=f"{module_file}:app", set_debug_flag=False)
    assert info.load_app().name == "fixture_app"


def test_load_app_baseline(tmp_path):
    assert_app_is_loaded_from_file(tmp_path)


def test_load_app_direct_patch(tmp_path):
    with patch.object(ScriptInfo, "load_app", return_value=Flask("fixture_app")):
        assert_app_is_loaded_from_file(tmp_path)


def test_load_app_helper_patch(tmp_path):
    with patch("flask.cli.locate_app", return_value=Flask("fixture_app")):
        assert_app_is_loaded_from_file(tmp_path)
