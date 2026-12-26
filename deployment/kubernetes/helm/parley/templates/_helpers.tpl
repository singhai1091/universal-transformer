{{/* Names and labels */}}
{{- define "parley.fullname" -}}
{{- if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 50 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 50 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "parley.selector" -}}
app.kubernetes.io/name: parley
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "parley.labels" -}}
{{ include "parley.selector" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version }}
{{- end -}}

{{- define "parley.image" -}}
{{ .Values.image.repository }}:{{ .Values.image.tag | default .Chart.AppVersion }}
{{- end -}}

{{- define "parley.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "parley.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}

{{- define "parley.secret" -}}
{{- required "existingSecret is required: create a Secret holding UT_DATABASE_URL, UT_SECRET_KEY, UT_DATA_KEY and UT_INITIAL_ADMIN_PASSWORD, then set existingSecret to its name" .Values.existingSecret -}}
{{- end -}}

{{/* Environment shared by every Parley container. The database is upgraded by the Job (or the DBA), never by
     the web pods, so UT_DB_AUTO_UPGRADE is always off here. */}}
{{- define "parley.env" -}}
- name: UT_INTEGRATIONS_DIR
  value: /data/integrations
- name: UT_FILE_ROOTS
  value: /data/files
- name: UT_DB_AUTO_UPGRADE
  value: "off"
{{- range $k, $v := .Values.settings }}
{{- if not (has $k (list "UT_INTEGRATIONS_DIR" "UT_FILE_ROOTS" "UT_DB_AUTO_UPGRADE" "WEB_CONCURRENCY")) }}
- name: {{ $k }}
  value: {{ $v | toString | quote }}
{{- end }}
{{- end }}
{{- end -}}

{{- define "parley.envFrom" -}}
- secretRef:
    name: {{ include "parley.secret" . }}
{{- end -}}

{{/* Pod security: a fixed non-root user, except on OpenShift, which assigns one */}}
{{- define "parley.podSecurityContext" -}}
{{- $ctx := deepCopy .Values.podSecurityContext -}}
{{- if not .Values.openshift.enabled -}}
{{- $_ := set $ctx "runAsUser" 10001 -}}
{{- $_ = set $ctx "runAsGroup" 10001 -}}
{{- $_ = set $ctx "fsGroup" 10001 -}}
{{- end -}}
{{- toYaml $ctx -}}
{{- end -}}

{{- define "parley.volumes" -}}
- name: data
{{- if .Values.persistence.enabled }}
  persistentVolumeClaim:
    claimName: {{ .Values.persistence.existingClaim | default (printf "%s-data" (include "parley.fullname" .)) }}
{{- else }}
  emptyDir: {}
{{- end }}
- name: tmp
  emptyDir:
    sizeLimit: 1Gi
- name: licence                         # Parley does not start without it (roadmap item 11)
  secret:
    secretName: {{ required "licence.secretName is required: create a Secret holding parley-licence.json" .Values.licence.secretName }}
    items:
      - {key: parley-licence.json, path: parley-licence.json}
{{- end -}}
