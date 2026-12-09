# OpenProject API v3 test fixtures (TASK-094, TASK-095)

- `api-v3-reduced.yml`: the paths and methods of OpenProject's API v3 that `scripts/openproject_api.py`,
  `scripts/openproject-structure.py` and the retired `scripts/openproject-migrate.py` call, with each operation's id and
  summary. **Source**: `opf/openproject` at tag `v18.0.1`, `docs/api/apiv3/openapi-spec.yml` (its SHA-256 is in
  the file) and the `paths/*.yml` each entry references. **Reduction**: `reduce-spec.py` keeps only the listed paths
  and, for each, the methods with `operationId` and `summary`; schemas, examples and descriptions are left out.
  Regenerate it the same way for a new OpenProject version. The tests check that every request the tools send to
  the fake matches a path of this file (a link the API itself returns, `downloadLocation`, is followed as given).
- `fake_openproject.py`: the server side of that subset as a Python object (the client's transport): no listener,
  no socket. It answers the HAL shapes the specification documents (collections with `pageSize`/`offset`,
  `errorIdentifier`, forms with `validationErrors`, `lockVersion` and 409 `UpdateConflict`, labels' create-or-return)
  and injects faults (`fail`, `conflict_next`, `corrupt_uploads`).
- `reduce-spec.py`: how the reduced file was made; never run by the tests.
- `reduce-permissions.py`: how `services/openproject/permissions-18.0.1.yaml` was made (the project permissions of
  `config/initializers/permissions.rb` and the boards module at `v18.0.1`, with their `permission_<name>` labels
  from the English locales, and per permission `public`, `hidden`, `dependencies` and the declaring line; the
  sources' SHA-256 are in the file); never run by the tests.

What the fake cannot prove (permissions per role, workflows, the administration steps, the real query filter semantics) is in the
live checklist of [the structure guide](../../../docs/guides/openproject-structure.md).
