"""FP037.1 regression tests for NewsData private-store credential loading."""
from unittest.mock import Mock, patch

import main


def test_newsdata_uses_shared_provider_credential_loader():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"results": []}
    with patch.dict(main.os.environ, {"NEWSDATA_API_KEY": ""}, clear=False):
        with patch.object(main.provider_secrets, "get_provider_key", return_value="private-test-key") as loader:
            with patch.object(main.requests, "get", return_value=response) as get:
                assert main.fetch_newsdata_articles() == []
    loader.assert_called_once_with("newsdata")
    assert get.call_args.kwargs["params"]["apikey"] == "private-test-key"


def test_newsdata_skips_request_when_shared_loader_has_no_key():
    with patch.object(main.provider_secrets, "get_provider_key", return_value="") as loader:
        with patch.object(main.requests, "get") as get:
            assert main.fetch_newsdata_articles() == []
    loader.assert_called_once_with("newsdata")
    get.assert_not_called()
