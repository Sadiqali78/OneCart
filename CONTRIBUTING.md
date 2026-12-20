# Contributing to OneCart OMS

Thank you for contributing to **OneCart OMS**! Please follow these guidelines to keep the codebase, migrations, and client apps consistent and reliable.

## Development Setup

1. Copy environment templates (never commit `.env` files):
   - `.env.example` → `.env`
   - `apps/admin-web/.env.example` → `apps/admin-web/.env`
2. Ensure PostgreSQL is running (`onecart_oms` and `onecart_oms_test` databases).
3. Install dependencies and run migrations:
   - Backend: `cd backend && python -m venv .venv && .\.venv\Scripts\Activate.ps1 && pip install -r requirements.txt && alembic upgrade head`
   - Admin Web: `cd apps/admin-web && npm install`
   - Flutter apps: `flutter pub get` in `apps/customer-mobile` and `apps/courier-mobile`

## Branch Naming Conventions

Use descriptive, lowercase, hyphen-separated branch names:

- `feat/<short-description>` — new features or enhancements (e.g. `feat/courier-wallet-export`)
- `fix/<short-description>` — bug fixes (e.g. `fix/otp-rate-limit-key`)
- `docs/<short-description>` — documentation updates (e.g. `docs/update-er-diagram`)
- `chore/<short-description>` — tooling, CI, or dependency maintenance (e.g. `chore/ci-node-version`)
- `refactor/<short-description>` — code restructuring without behavior change

## Commit Message Conventions

Follow [Conventional Commits](https://www.conventionalcommits.org/):

- `feat: <summary>` — new feature
- `fix: <summary>` — bug fix
- `docs: <summary>` — documentation only
- `chore: <summary>` — build, config, or maintenance
- `security: <summary>` — security or secret-hygiene improvements
- `test: <summary>` — adding or updating tests
- `refactor: <summary>` — refactoring existing code

Keep commit subjects concise (imperative mood, <= 72 characters) and explain *why* in the commit body when non-obvious.

## Pull Request Guidelines

1. Keep pull requests focused on a single feature, fix, or documentation update.
2. Never commit secrets, `.env` files, database dumps, or build artifacts.
3. Add or update Alembic migrations for any SQLAlchemy model changes (`alembic revision --autogenerate -m "..."`), and verify `alembic upgrade head` succeeds cleanly.
4. Run all relevant checks before opening a PR:
   - Backend: `pytest -v`
   - Admin Web: `npx tsc --noEmit && npm run build`
   - Customer App: `flutter analyze && flutter test`
   - Courier App: `flutter analyze && flutter test`
5. Update `README.md` or `docs/` if your change alters setup steps, environment variables, API contracts, or architecture.
