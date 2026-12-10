# Contributing to hacktor

Thanks for helping. Bug reports, fixes, new PoC recipes and engine adapters are all welcome.

## Getting set up

You need `git`, Python 3.12+, Node.js 20+ and, for sandbox work, Docker.

```bash
./scripts/create-user.sh admin   # a login for the dashboard
./dev.sh                         # backend with auto-reload + Next.js dev server on :3000
```

## Before you open a pull request

Run the same checks CI runs on every pull request:

```bash
# backend
cd backend
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python tests/run_all.py          # the Docker test runs once hacktor-sandbox:latest is built

# dashboard
cd ../web
npx tsc --noEmit && npm run lint && npm run build
```

- Keep pull requests focused: one change per PR, with a short description of what and why.
- Add or update tests in `backend/tests/` for backend behaviour changes.
- Anything that touches how untrusted repositories are handled (engine flags in
  `backend/hacktor/engines.py`, Docker arguments in `sandbox.py` / `deps.py` / `kernel.py`, cloning in
  `repo.py`) must not loosen the [safety model](README.md#-safety-model). Call these changes out in
  the PR description.

## Security issues

Please don't file security bugs in hacktor as public issues. See [SECURITY.md](SECURITY.md).

## License

By contributing, you agree that your contributions are licensed under the
[Apache License 2.0](LICENSE).
