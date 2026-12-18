{{/* Resource name: the release name, unless it already contains the chart name. */}}
{{- define "shopstack-api.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/* Labels that never change for the life of a release (used in selectors). */}}
{{- define "shopstack-api.selectorLabels" -}}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{/*
Labels for pods. No chart version: a pod template that changes with every chart release would
restart every pod on a chart change that doesn't touch the pods.
*/}}
{{- define "shopstack-api.podLabels" -}}
{{ include "shopstack-api.selectorLabels" . }}
app.kubernetes.io/version: {{ .Values.image.tag | default .Chart.AppVersion | quote }}
app.kubernetes.io/part-of: shopstack
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/* Standard labels on every other object. */}}
{{- define "shopstack-api.labels" -}}
{{ include "shopstack-api.podLabels" . }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{/* Image reference: a digest, if set, wins over the tag. */}}
{{- define "shopstack-api.image" -}}
{{- if .Values.image.digest -}}
{{- printf "%s@%s" .Values.image.repository .Values.image.digest -}}
{{- else -}}
{{- printf "%s:%s" .Values.image.repository (.Values.image.tag | default .Chart.AppVersion) -}}
{{- end -}}
{{- end -}}

{{/* Pod security context shared by the Deployment, the Jobs and the test pod. */}}
{{- define "shopstack-api.podSecurityContext" -}}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
fsGroup: 10001
seccompProfile:
  type: RuntimeDefault
{{- end -}}

{{- define "shopstack-api.containerSecurityContext" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end -}}

{{/* Settings from the ConfigMap and the Secret files: the same for the app and the Jobs. */}}
{{- define "shopstack-api.envFrom" -}}
- configMapRef:
    name: {{ include "shopstack-api.fullname" . }}
{{- end -}}

{{- define "shopstack-api.volumeMounts" -}}
- name: secrets
  mountPath: /run/secrets/shopstack-api
  readOnly: true
- name: tmp
  mountPath: /tmp
{{- end -}}

{{- define "shopstack-api.volumes" -}}
- name: secrets
  secret:
    secretName: {{ .Values.existingSecret }}
    defaultMode: 0440
- name: tmp
  emptyDir:
    medium: Memory
    sizeLimit: 64Mi
{{- end -}}

{{/*
Egress rule to the database, shared by the API's NetworkPolicy and the Jobs' one.
networkPolicy.database.cidrs set: a database outside the cluster (Azure Database for PostgreSQL,
Amazon RDS), reached by address. Otherwise: database pods in the namespace, by label (the kind lab).
*/}}
{{- define "shopstack-api.databaseEgress" -}}
- to:
    {{- with .Values.networkPolicy.database.cidrs }}
    {{- range . }}
    - ipBlock:
        cidr: {{ . | quote }}
    {{- end }}
    {{- else }}
    - podSelector:
        {{- toYaml .Values.networkPolicy.database.podSelector | nindent 8 }}
    {{- end }}
  ports:
    - { protocol: TCP, port: {{ .Values.networkPolicy.database.port }} }
{{- end }}
