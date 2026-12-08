# Security policy

Please report security problems privately through [GitHub private vulnerability reporting](https://github.com/Algo-Ankit/pr-triage/security/advisories/new), not in public issues. You will get a reply within a few days.

## How PRTriage is protected

- Every webhook delivery is checked against a shared secret (HMAC SHA-256); unsigned or forged requests are rejected.
- The app uses short-lived installation tokens and the narrowest permissions it needs. It has no write access to code.
- Keys are kept as encrypted secrets on the host and never in this repository.
- Nothing is stored between requests.
