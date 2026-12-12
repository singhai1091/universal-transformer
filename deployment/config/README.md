# Settings

`parley.env.example` lists every setting Parley reads, grouped and explained. All the install routes use it:

| Route | How the settings get in |
|---|---|
| Docker Compose | copy to `parley.env` in this folder; `../docker/docker-compose.yml` reads it |
| Kubernetes / OpenShift | plain values in the Helm chart's `values.yaml`; secrets in a Kubernetes Secret (see `../kubernetes/`) |
| Plain server | copy to `/etc/parley/parley.env`; the systemd services read it (see `../vm/`) |

Rules:
- Every value in the example is a placeholder. The filled-in copy holds passwords and keys: keep it out of Git
  (`parley.env` is ignored here) and readable only by the Parley user.
- Prefer a secret manager for passwords and keys. Parley looks in the environment first, then in the managers
  listed in `UT_SECRETS_PROVIDERS`.
- Required: `UT_DATABASE_URL`, `UT_INITIAL_ADMIN_PASSWORD` (first start only), `UT_SECRET_KEY`, `UT_DATA_KEY`.
