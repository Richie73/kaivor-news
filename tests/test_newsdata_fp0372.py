"""FP037.2 regression tests for isolated NewsData credential tests."""
from unittest.mock import patch

import main


def test_missing_key_test_is_independent_of_real_private_store():
    """A configured machine must still be able to test the no-key path."""
    with patch.object(main.provider_secrets, "get_provider_key", return_value="") as loader:
        with patch.object(main.requests, "get") as get:
            assert main.fetch_newsdata_articles() == []
    loader.assert_called_once_with("newsdata")
    get.assert_not_called()
