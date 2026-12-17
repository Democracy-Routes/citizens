# Contributing

Thanks for considering a contribution. This app records people's voices, so
correctness and privacy come before features.

## Priorities

When two goals conflict, resolve them in this order:

1. **Preserve recordings** — never risk captured audio.
2. **Privacy and security** — no verbatim speech or API key where it does not belong.
3. **Failure recovery** — a crash, a dead network or a reload must be survivable.
4. **Auditability** — every AI claim links to the evidence behind it.
5. **Usability**, then everything else.

## Development

See [docs/development-environment.md](docs/development-environment.md). In short:

```sh
make up          # run the app container with the source bind-mounted
make register    # register it with AppAPI
make test        # Python suite inside the image
make lint        # ruff
```

Frontend changes need `npm run build` in `frontend/`; the bundles in `js/`,
`css/` and `recorder_static/` are committed because the runtime image ships
them, and CI fails if they are stale.

## Pull requests

* Add or update tests — integration tests for API behaviour, Playwright specs in
  `tests/browser/` for anything the phone does offline.
* Keep comments about *why*, not *what*.
* Run `make lint && make test` before pushing.
* Database changes need an Alembic migration in
  `citizens/db/migrations/versions/`; migrations run automatically at startup.
* Never commit secrets, database files, or recordings. `.gitignore` covers the
  usual suspects — check `git status` before committing anyway.

## Canonical development and releases

`Democracy-Routes/citizens` is the only canonical application development source.
Use a focused feature branch and a pull request to `main`; do not maintain an
independent implementation in the historical `nextcloud-citizens` repository.
Nextcloud-compatible releases originate from this same codebase and retain the
ExApp metadata and compatibility checks.

Permanent development checkouts live under `Projects/Democracy-Routes` on X13 and
Orca. Synchronize committed work through Git and GitHub, not bidirectional
filesystem synchronization. Private audit evidence and unpublished archival
branches do not belong in the public repository.

`make version VERSION=x.y.z` sets the version everywhere it is declared (a test
enforces they agree). Prerelease tags use a suffix such as `-alpha.N`; the release
workflow currently builds AMD64 only and does not move `latest`. ARM64 requires
separate runtime verification. App Store publication is a separate manual step
and is refused for alpha tags. Record the release commit, immutable image digest,
validation results and outstanding limitations with every release.

## Reporting security issues

Please do not open a public issue — see [SECURITY.md](SECURITY.md).
