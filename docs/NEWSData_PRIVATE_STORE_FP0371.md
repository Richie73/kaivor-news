# FP037.1 — NewsData private-store integration

## Change
`fetch_newsdata_articles()` now obtains its credential through `config.secrets.get_provider_key("newsdata")`, using the established order: environment variable, private user store, then legacy project file. It no longer bypasses the shared loader by reading `os.environ` directly.

## Safety
- No credential values are included in this bundle.
- No local credential files are changed or deleted.
- Existing environment-variable behavior is preserved.

## Verify
Run the targeted and full test suites as described in `README_INSTALL_FP0371.txt`.
