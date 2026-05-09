# Project Privacy Boundary

- All personal configuration, API keys, local usage records, screening results, generated prompts, review state, selected papers, and logs belong under `local/`.
- `local/` is permanently ignored by Git. Do not force-add files from this directory.
- Real runtime configuration is stored in `local/.env`; `.env.example` is the public template only.
- Runtime data is stored in `local/data/`; public examples belong in `examples/`.
- `.claude/*.local.json` is local tool configuration and must not be committed.
- When adding new features, route any user-specific or machine-specific output to `local/` by default.
