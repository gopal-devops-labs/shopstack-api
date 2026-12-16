{{/*
Pod spec for the migrate and seed Jobs. Settings are set directly (not from the
ConfigMap) because the pre-install hook runs before the ConfigMap exists. The
namespace's default ServiceAccount is used with no token mounted.
Call with: (dict "ctx" $ "command" "migrate" "statementTimeoutMs" 0)
*/}}
{{- define "shopstack-api.jobPodSpec" -}}
{{- $ctx := .ctx -}}
restartPolicy: Never
automountServiceAccountToken: false
securityContext:
  {{- include "shopstack-api.podSecurityContext" $ctx | nindent 2 }}
containers:
  - name: {{ .command }}
    image: {{ include "shopstack-api.image" $ctx }}
    imagePullPolicy: {{ $ctx.Values.image.pullPolicy }}
    command: ["python", "-m", "shopstack_api", {{ .command | quote }}]
    env:
      - { name: APP_ENV, value: {{ $ctx.Values.config.environment | quote }} }
      - { name: LOG_LEVEL, value: {{ $ctx.Values.config.logLevel | quote }} }
      - { name: LOG_FORMAT, value: {{ $ctx.Values.config.logFormat | quote }} }
      - { name: DB_STATEMENT_TIMEOUT_MS, value: {{ .statementTimeoutMs | quote }} }
      - { name: DATABASE_URL_FILE, value: /run/secrets/shopstack-api/database_url }
    resources:
      {{- toYaml $ctx.Values.resources | nindent 6 }}
    securityContext:
      {{- include "shopstack-api.containerSecurityContext" $ctx | nindent 6 }}
    volumeMounts:
      {{- include "shopstack-api.volumeMounts" $ctx | nindent 6 }}
volumes:
  {{- include "shopstack-api.volumes" $ctx | nindent 2 }}
{{- end -}}
