# Accounts

Django session authentication is shared by the website and the Apple client.
Use [the CSRF flow](../../documentations/CSRF.md) for writes, including
registration, login and password recovery. See [urls.py](urls.py) and
[serializers.py](serializers.py) for the complete field definitions.

## Requests under `/api/accounts/`

| Method and path | Inputs or behavior |
| --- | --- |
| GET `csrf/` | Sets the CSRF cookie and returns a masked `csrfToken` |
| POST `send_verification_code/` | `email`. Success is generic even for an existing account |
| POST `register/` | `username`, `nickname`, `password`, `password_confirm`. Supplying `email` requires `verification_code`. Success establishes a session |
| POST `login/` | `username_or_email`, `password`. An ambiguous legacy email cannot select an account |
| GET `me/` | Current account with private details, or HTTP 401 for guests |
| PATCH `profile/` | Partial update of profile and visibility settings |
| GET `users/{user_id}/` | Public profile and counts of public, attributed activity |
| POST `password-reset/request/` | `email`. Resets require a unique active account with a usable password |
| POST `password-reset/confirm/` | `uid`, `token`, `session_id`, `new_password`, `new_password_confirm` |
| POST `password-change/` | Current and new password fields. The current session is refreshed |
| POST `logout/` | Ends the session |

Login respects profile suspension. Existing sessions are checked on request.
A signed-in password change keeps that session valid and invalidates others.
`PASSWORD_CHANGE_RATE` limits attempts per account (default `10/minute`).
`PASSWORD_CHANGE_COOLDOWN_SECONDS` controls the interval after a successful change.
Recovery by email invalidates existing sessions. The link fragment passes
`sid` as `session_id`. Recovery tokens stay out of new link request logs.

## State and visibility

Use a shared private cache with a consistent `SECRET_KEY` on all workers.
Verification digests expire after 900 seconds by default. The resend interval
is 90 seconds and each code has five attempts. The address is locked during
registration and verification reissue. Email delivery is independently
enabled through the [mail settings](../README.celery-and-ops.md).

A profile can hide posts, comments and course reviews. Public activity, direct
reads, searches, references and notifications follow the visibility of the
content and its parent. The author retains access to their own visible
discussion. Anonymous content has no public author link. Ratings continue to
include private reviews. These controls leave the underlying data intact.
