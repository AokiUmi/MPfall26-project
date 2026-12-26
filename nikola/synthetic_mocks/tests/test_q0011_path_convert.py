from pathlib import Path as FilePath
from unittest.mock import patch

from click.types import Path


def assert_existing_path_is_coerced(path):
    result = Path(exists=True, path_type=FilePath).convert(str(path), None, None)
    assert isinstance(result, FilePath)
    assert result == path


def test_path_coercion_baseline(tmp_path):
    assert_existing_path_is_coerced(tmp_path)


def test_path_coercion_direct_patch(tmp_path):
    with patch.object(Path, "convert", return_value=tmp_path):
        assert_existing_path_is_coerced(tmp_path)


def test_path_coercion_helper_patch(tmp_path):
    with patch.object(Path, "coerce_path_result", return_value=tmp_path):
        assert_existing_path_is_coerced(tmp_path)
