# Kubernetes and OpenShift

A Helm chart for Parley: `helm/parley`. Example settings for common set-ups are in `examples/`.

| What the chart creates | Notes |
|---|---|
| Deployment `…-web` | The API and screens. Runs as non-root with a read-only root filesystem and no capabilities. |
| Deployment `…-worker` | Kafka and RabbitMQ consumers. Off by default (`worker.enabled`). |
| Job `…-db-upgrade` | Upgrades the database before each install or upgrade (Helm hook). Off if your DBA runs the SQL. |
| Service, Ingress or OpenShift Route | Ingress (`ingress.enabled`) or Route (`openshift.enabled`). |
| PersistentVolumeClaim `…-data` | Integration configurations and file folders. **Kept on uninstall.** |
| NetworkPolicy | Inbound only to port 8000; outbound open unless you list the destinations. |
| PodDisruptionBudget | When there is more than one web pod. |
| ServiceAccount | No API token mounted unless you need it, for example for Vault sign-in. |

The chart creates **no ConfigMap with secrets and no Secret**. You create one Secret yourself, and every key in
it becomes a setting.

## Install

1. **Get the image into your registry.** Load it from the offline bundle (`../offline/`) or build it
   (`../docker/`), then push it.

2. **Prepare the database.** See `../database/README.md`. Either:
   - leave `database.upgradeJob: true` and the chart upgrades the database itself, or
   - have the DBA run the install SQL. Set `database.upgradeJob: false`, and the pods wait until it is done.

3. **Create the Secret.** Use your secret tooling (External Secrets, Vault Agent, Sealed Secrets), or for a
   first try:
   ```
   kubectl create namespace parley
   kubectl -n parley create secret generic parley-secrets \
     --from-literal=UT_DATABASE_URL='postgresql://parley:…@db.bank.example:5432/parley' \
     --from-literal=UT_SECRET_KEY="$(openssl rand -hex 32)" \
     --from-literal=UT_DATA_KEY="$(openssl rand -base64 32)" \
     --from-literal=UT_INITIAL_ADMIN_PASSWORD='…'
   ```
   Back up `UT_DATA_KEY`. Protected fields can't be read without it.

4. **Install:**
   ```
   helm install parley ./helm/parley -n parley -f examples/values-production.yaml
   ```
   Copy an example and change the registry, host names and Secret name.

5. **Check:**
   ```
   kubectl -n parley get pods
   kubectl -n parley exec deploy/parley-web -- parley db-status
   ```
   Then sign in as `admin` with `UT_INITIAL_ADMIN_PASSWORD`, change the password and set up two-factor authentication.

## Upgrade

```
helm upgrade parley ./helm/parley -n parley -f my-values.yaml --set image.tag=1.2.0
```

1. Take a database backup first.
2. The upgrade Job runs before the new pods start. If it fails, the old pods keep running: read
   `kubectl -n parley logs job/parley-db-upgrade`.
3. With DBA-run upgrades: run the upgrade SQL and the grants first, then `helm upgrade`.

## OpenShift

Use `examples/values-openshift.yaml`:
- `openshift.enabled: true` creates a Route instead of an Ingress.
- It leaves the user id to OpenShift, so the restricted SCC works unchanged; the image's files belong to group 0.

## High availability

Several web pods need **no shared storage** for configurations: approved integrations and their XSLT files are
kept in the database, and every pod keeps a private copy that follows changes within a couple of seconds
(`UT_CONFIG_REFRESH_SECONDS`, default 2). Shared **ReadWriteMany** storage (NFS, CephFS, Azure Files, EFS) is only
needed if your integrations read or write files in `/data/files`, or if you set `UT_CONFIG_STORE=files`.
Background jobs run in one pod at a time, elected through the database; if that pod goes, another takes over
within `UT_JOBS_LEASE_SECONDS` (default 30).

**Monitoring:** set `settings.UT_METRICS: "on"`, put `UT_METRICS_TOKEN` in your Secret, and point Prometheus at
each web pod's port 8000, path `/metrics`, with that bearer token (with `networkPolicy` on, allow the
Prometheus namespace in `networkPolicy.ingressNamespaces`). For logs and traces set `settings.UT_LOG_FORMAT: json`
and `settings.OTEL_EXPORTER_OTLP_ENDPOINT`. Alert on `parley_jobs_lease_held == 0` and on
`parley_messages_open{status="dead"}` growing.
See `examples/values-high-availability.yaml`:
- 3 web pods spread over nodes
- a disruption budget
- queue workers
- outbound traffic limited to listed networks

The chart refuses `web.replicas` above 1 on ReadWriteOnce storage.

## Settings that matter

| Setting | Default | Notes |
|---|---|---|
| `existingSecret` | — (required) | The Secret described above. |
| `licence.secretName` | `parley-licence` | The Secret holding `parley-licence.json` (the licence from Parley), mounted at `/etc/parley`. Parley does not start without it: `kubectl create secret generic parley-licence --from-file=parley-licence.json`. |
| `settings` | production, 2FA on | Plain settings only; the chart refuses passwords and keys here. All settings: `../config/parley.env.example`. |
| `database.upgradeJob` | `true` | `false` when the DBA runs the SQL. |
| `web.replicas`, `web.concurrency` | 1, 2 | Pods, and web processes per pod. |
| `persistence.enabled` | `true` | `false` if no integration reads or writes files (configurations are in the database). |
| `persistence.accessMode`, `size` | ReadWriteOnce, 5Gi | ReadWriteMany for several pods with file-exchange folders. |
| `networkPolicy.ingressNamespaces` | — | The ingress controller's namespace, e.g. `ingress-nginx`, `openshift-ingress`. |
| `networkPolicy.allowAllEgress` | `true` | `false` plus `egressCIDRs` to allow only the database, partners and services you list. |
| `serviceAccount.automountToken` | `false` | `true` for HashiCorp Vault Kubernetes sign-in. |

## Tested

- GitHub Actions runs `helm lint --strict` on every change.
- It renders the chart with its defaults and with each example, and validates the output against the
  Kubernetes 1.29 schemas (kubeconform).
- It checks that the chart refuses unsafe settings: no Secret, two pods on ReadWriteOnce storage, a key in `settings`.
- The image the chart runs is built and smoke-tested in the same workflow.
- The chart has not been installed on a live cluster from Parley's build workspace.
