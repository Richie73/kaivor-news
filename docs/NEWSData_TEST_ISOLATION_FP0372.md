# FP037.2 — NewsData Test Isolation

## Change

The missing-key regression test now mocks the shared provider credential loader directly. This prevents a developer's real private credential store from changing the result of a test intended to simulate a missing key.

## Security and behavior

- Production credential loading is unchanged.
- Private-store, environment-variable, and legacy fallback behavior is unchanged.
- No credentials are copied, printed, or modified by this milestone.
- The legacy credential file is not deleted.

## Verification

Run the targeted tests and then the full test suite using the commands in `README_INSTALL_FP0372.txt`.
