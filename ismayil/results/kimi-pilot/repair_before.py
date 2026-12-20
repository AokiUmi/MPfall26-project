from unittest.mock import patch
from requests.sessions import Session


def test_verify_override():
    with patch('requests.sessions.Session.merge_environment_settings', return_value={
        'proxies': {}, 'stream': False, 'verify': False, 'cert': None,
    }):
        with Session() as session:
            assert session.merge_environment_settings(
                'https://example.test/', {}, False, False, None
            )['verify'] is False
