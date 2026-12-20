# shopstack-api Helm chart

Deploys the ShopStack API tier on Kubernetes, with its database migration as a Helm hook. Published by CI to `oci://ghcr.io/gopal-devops-labs/charts/shopstack-api` and signed with cosign (keyless). A published version is never overwritten.

## What it creates

| Object | Notes |
| --- | --- |
| Deployment `shopstack-api` | Pod Security `restricted`: uid 10001, read-only root filesystem, all capabilities dropped, RuntimeDefault seccomp, no ServiceAccount token. Startup, liveness (`/healthz`) and readiness (`/readyz`) probes; `preStop` sleep so the Service stops sending traffic before SIGTERM. Rolling update adds a pod before removing one. Replicas spread across nodes, per revision. |
| Service, ServiceAccount, ConfigMap | Port 8000. The ServiceAccount has no permissions (the API never calls the Kubernetes API). |
| HorizontalPodAutoscaler, PodDisruptionBudget | CPU 70%, 2 to 4 replicas; `minAvailable: 1`. |
| NetworkPolicy | In: from the web tier on 8000. Out: to the database only (DNS comes from the namespace's policy). |
| Job `shopstack-api-migrate` | Hook `pre-install,pre-upgrade`: `python -m shopstack_api migrate` with the same image, before any pod changes. If it fails, the upgrade stops and the old pods keep serving. The last run is kept for its logs. |
| Job `shopstack-api-seed` | Hook `post-install,post-upgrade`, off by default (lab only): loads the sample catalog, idempotent. |
| NetworkPolicy `shopstack-api-jobs` | Hook: lets the Jobs reach the database (a pre-install hook runs before the chart's other objects exist). |
| ServiceMonitor (optional) | Off by default. For a Prometheus Operator: scrape `/metrics` on port 8000 of every pod, through the Service. |
| `helm test` pod | Checks `/readyz` through the Service. |

## What the platform provides

The chart contains no secret values and no database.

1. **A namespace** labeled for Pod Security `restricted` (enforce).
2. **A Secret** (default name `shopstack-api`, set with `existingSecret`) with the keys `database_url` (`postgresql://user:password@host:5432/db`) and `admin_api_key`. The pods read them as files under `/run/secrets/shopstack-api/`. On kind a script creates it; in the cloud it comes from Sealed Secrets or External Secrets (Key Vault, Secrets Manager).
3. **PostgreSQL.** In the cluster (the kind lab, found by pod label) or managed (Azure Database for PostgreSQL, Amazon RDS, reached by address with `networkPolicy.database.cidrs`).
4. **metrics-server** for the HPA.
5. **Only with `metrics.serviceMonitor.enabled`:** the Prometheus Operator, and a network policy in the namespace that lets Prometheus reach port 8000 (this chart's policy admits only the web tier).

## Install

```bash
helm upgrade --install shopstack-api oci://ghcr.io/gopal-devops-labs/charts/shopstack-api --version 0.2.3 \
  --namespace shopstack --values my-environment.yaml \
  --wait --rollback-on-failure --timeout 5m
helm test shopstack-api --namespace shopstack
```

`--rollback-on-failure` (Helm 4; `--atomic` in Helm 3) returns to the previous release if the migration fails or the pods don't become ready.

**With a managed database,** list its private address range so the NetworkPolicy allows it:

```yaml
networkPolicy:
  database:
    cidrs: ["10.20.30.0/24"]   # e.g. the private endpoint's subnet
```

**Verify before installing.** The signature's identity is shopstack-ci's `helm-chart.yml`:

```bash
CHART=ghcr.io/gopal-devops-labs/charts/shopstack-api
DIGEST=$(helm show chart oci://$CHART --version 0.2.3 2>&1 >/dev/null | sed -n 's/^Digest: //p')
cosign verify $CHART@$DIGEST \
  --certificate-identity-regexp '^https://github.com/gopal-devops-labs/shopstack-ci/\.github/workflows/helm-chart\.yml@' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

## Values

`values.schema.json` checks every value: unknown keys, a misspelled key or the tag `latest` fail before anything reaches the cluster.

| Value | Default | Description |
| --- | --- | --- |
| `image.repository` | `ghcr.io/gopal-devops-labs/shopstack-api` | Image |
| `image.tag` | `""` (the chart's `appVersion`) | Image tag; `latest` is rejected |
| `image.digest` | `""` | `sha256:...`; wins over the tag when set |
| `image.pullPolicy` | `IfNotPresent` | |
| `existingSecret` | `shopstack-api` | Secret with `database_url` and `admin_api_key` |
| `config.environment` | `kubernetes` | `APP_ENV` |
| `config.logLevel` | `INFO` | `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `config.logFormat` | `json` | `json` or `text` |
| `config.docsEnabled` | `false` | Serve `/docs` (Swagger UI) |
| `config.dbPoolSize` | `5` | Database connections per pod |
| `config.dbStatementTimeoutMs` | `5000` | PostgreSQL statement timeout (the migration runs without one) |
| `config.readinessTimeoutSeconds` | `2` | Database ping timeout in `/readyz` |
| `config.chaosLatencyMs`, `config.chaosErrorRate` | `0` | Fault injection for drills |
| `service.port` | `8000` | |
| `replicaCount` | `2` | Used only when `autoscaling.enabled` is false |
| `autoscaling.enabled` | `true` | |
| `autoscaling.minReplicas` / `maxReplicas` | `2` / `4` | |
| `autoscaling.targetCPUUtilizationPercentage` | `70` | Of the CPU request |
| `autoscaling.scaleDownStabilizationSeconds` | `300` | Low load needed before scaling down |
| `podDisruptionBudget.enabled` / `minAvailable` | `true` / `1` | |
| `resources` | requests `100m` / `128Mi`, limits `1` / `384Mi` | |
| `preStopSleepSeconds` | `5` | Pause before SIGTERM |
| `terminationGracePeriodSeconds` | `30` | |
| `networkPolicy.enabled` | `true` | |
| `networkPolicy.ingressFrom` | pods labeled `app.kubernetes.io/name: shopstack-web` | Who may call the API on port 8000 |
| `networkPolicy.database.port` | `5432` | |
| `networkPolicy.database.podSelector` | pods labeled `app.kubernetes.io/name: postgres` | In-cluster database |
| `networkPolicy.database.cidrs` | `[]` | Managed database address ranges; when set, used instead of `podSelector` |
| `migration.enabled` | `true` | Migration hook Job |
| `migration.backoffLimit` | `1` | Retries (0 to 6) |
| `migration.activeDeadlineSeconds` | `300` | Time limit, 30 or more |
| `seed.enabled` | `false` | Sample catalog hook Job (lab only) |
| `metrics.serviceMonitor.enabled` | `false` | ServiceMonitor for `/metrics` (needs the Prometheus Operator) |
| `metrics.serviceMonitor.interval` | `""` (the Prometheus default) | Scrape interval, e.g. `30s` |
| `metrics.serviceMonitor.labels` | `{}` | Extra labels on the ServiceMonitor |
| `tests.enabled` | `true` | `helm test` pod |
| `podAnnotations` | `{}` | Extra pod annotations |

## Versions

The chart version (`version` in `Chart.yaml`) changes with every change to the chart; CI fails a pull request that changes the chart without raising it. `appVersion` is the API release the chart deploys by default.

| Chart | appVersion | Change |
| --- | --- | --- |
| 0.3.0 | 1.1.2 | Optional ServiceMonitor (`metrics.serviceMonitor`); default output unchanged |
| 0.2.3 | 1.1.2 | The pod templates no longer carry the chart version label, and the config checksum covers only the ConfigMap's data, so a chart release that doesn't change the pods doesn't restart them. Upgrading to 0.2.3 restarts the pods once |
| 0.2.2 | 1.1.2 | Deploys API 1.1.2 by default (readiness doesn't wait on a locked schema table) |
| 0.2.1 | 1.1.1 | Comments only (no change to rendered objects) |
| 0.2.0 | 1.1.1 | `networkPolicy.database.cidrs` for a managed database; this README |
| 0.1.1 | 1.1.1 | Spread each revision across nodes (`matchLabelKeys: [pod-template-hash]`) |
| 0.1.0 | 1.1.1 | First chart |
