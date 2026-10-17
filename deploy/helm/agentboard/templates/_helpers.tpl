{{- define "ab.name" -}}{{ .Release.Name }}-agentboard{{- end -}}
{{- define "ab.labels" -}}
app.kubernetes.io/name: agentboard
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}
{{- define "ab.selector" -}}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}
{{- define "ab.backendImage" -}}{{ .Values.image.registry }}{{ .Values.image.backend }}:{{ .Values.image.tag }}{{- end -}}
{{- define "ab.webImage" -}}{{ .Values.image.registry }}{{ .Values.image.web }}:{{ .Values.image.tag }}{{- end -}}
{{- define "ab.secretName" -}}{{ .Values.existingSecret | default (printf "%s-secrets" (include "ab.name" .)) }}{{- end -}}
{{- define "ab.agentsConfigMap" -}}{{ .Values.agents.existingConfigMap | default (printf "%s-agents" (include "ab.name" .)) }}{{- end -}}
{{- define "ab.qdrantUrl" -}}{{ if .Values.qdrant.enabled }}http://{{ include "ab.name" . }}-qdrant:6333{{ else }}{{ .Values.qdrant.externalUrl }}{{ end }}{{- end -}}
{{- define "ab.redisUrl" -}}{{ if .Values.redis.enabled }}redis://{{ include "ab.name" . }}-redis:6379/0{{ else }}{{ .Values.redis.externalUrl }}{{ end }}{{- end -}}
{{- define "ab.apiUrl" -}}http://{{ include "ab.name" . }}-api:8000{{- end -}}

{{/* Environment shared by api, worker and runner. */}}
{{- define "ab.env" -}}
- name: QDRANT_URL
  value: {{ include "ab.qdrantUrl" . | quote }}
{{- if .Values.qdrant.apiKey }}
- name: QDRANT_API_KEY
  value: {{ .Values.qdrant.apiKey | quote }}
{{- end }}
{{- with include "ab.redisUrl" . }}
- name: REDIS_URL
  value: {{ . | quote }}
{{- end }}
- name: AGENTS_DIR
  value: /agents
- name: BOARD_URL
  value: {{ include "ab.apiUrl" . | quote }}
- name: WEB_URL
  value: "http://{{ include "ab.name" . }}-web"
- name: WORKSPACE_DIR
  value: /workspace
- name: LLM_PROVIDER
  value: {{ .Values.llm.provider | quote }}
- name: LLM_BASE_URL
  value: {{ .Values.llm.baseUrl | quote }}
- name: LLM_MODEL
  value: {{ .Values.llm.model | quote }}
- name: LLM_MAX_CONCURRENCY
  value: {{ .Values.llm.maxConcurrency | quote }}
- name: LLM_DISABLE_THINKING
  value: {{ .Values.llm.disableThinking | quote }}
- name: MEMORY_EXTRACTION
  value: {{ .Values.memory.extraction | quote }}
- name: OBSERVATION_INTERVAL_S
  value: {{ .Values.memory.observationIntervalS | quote }}
- name: RUN_WORKER_INLINE
  value: "false"
- name: ALLOW_NETWORK_TOOLS
  value: {{ .Values.runner.allowNetworkTools | quote }}
- name: RUNNER_CONCURRENCY
  value: {{ .Values.runner.concurrency | quote }}
{{- range $k, $v := .Values.extraEnv }}
- name: {{ $k }}
  value: {{ $v | quote }}
{{- end }}
- name: ADMIN_TOKEN
  valueFrom: { secretKeyRef: { name: {{ include "ab.secretName" . }}, key: ADMIN_TOKEN } }
- name: RUNNER_TOKEN
  valueFrom: { secretKeyRef: { name: {{ include "ab.secretName" . }}, key: RUNNER_TOKEN } }
- name: LLM_API_KEY
  valueFrom: { secretKeyRef: { name: {{ include "ab.secretName" . }}, key: LLM_API_KEY } }
- name: DATABASE_URL
  valueFrom: { secretKeyRef: { name: {{ include "ab.secretName" . }}, key: DATABASE_URL } }
{{- end -}}

{{- define "ab.podSecurity" -}}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  fsGroup: 10001
{{- with .Values.imagePullSecrets }}
imagePullSecrets: {{ toYaml . | nindent 2 }}
{{- end }}
{{- end -}}
