---
name: kubernetes-basico
description: "Escribe o revisa manifiestos básicos de Kubernetes y charts de Helm: Deployment, Service, ConfigMap, Secret, Ingress, sondas, recursos, securityContext restringido, etiquetas estándar y valores por entorno. Úsala cuando pidan desplegar una aplicación en Kubernetes, escribir o revisar YAML de k8s o un chart de Helm."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file edit_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Kubernetes básico y Helm"
  andromeda-triggers: "kubernetes k8s manifiesto manifiestos deployment configmap ingress helm chart de helm values.yaml minikube kind k3s sondas liveness readiness securitycontext manifest helm chart"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/helm-chart-builder/skills/helm-chart-builder"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Andromeda escribe y revisa; aplicar al clúster (kubectl apply, helm install) lo hace la persona o se pide confirmación.

Entorno de empresa: todo cambio lleva ticket aprobado por alguien distinto de quien lo ejecuta, se prueba en preproducción antes de producción y deja evidencia para la auditoría.

1. **Objetos mínimos**: Deployment (réplicas, estrategia RollingUpdate), Service (ClusterIP salvo que haga falta otro tipo), ConfigMap para configuración, Secret para credenciales (base64 no es cifrado: mejor un gestor de secretos) e Ingress si hay HTTP externo.
2. **Etiquetas estándar** en todo (app.kubernetes.io/name, instance, version, part-of); el selector del Service coincide con las del pod.
3. **Imagen**: etiqueta fija o digest, nunca latest.
4. **Sondas**: readinessProbe (si recibe tráfico) distinta de livenessProbe (si hay que reiniciar); startupProbe si arranca lento.
5. **Recursos**: requests y limits de CPU y memoria en cada contenedor.
6. **securityContext restringido**: runAsNonRoot true, allowPrivilegeEscalation false, readOnlyRootFilesystem true (con un volumen emptyDir para /tmp), capabilities drop ALL y seccompProfile RuntimeDefault.
7. **Helm** (si hay varios entornos): un values por entorno, etiquetas con helpers, recursos opcionales con if y sin secretos en values versionados.
8. Valida con `run_command` lo que haya: kubectl apply --dry-run=client -f, helm lint, helm template.

## Ejemplo
Revisión: sin resources, corre como root, liveness y readiness iguales a /, imagen :latest. Corrección: requests 100m/128Mi, limits 500m/256Mi, runAsNonRoot, readiness /ready y liveness /health, imagen :1.4.2.

## Cuándo no usarla
Para escribir operadores o CRD, Dockerfiles (Docker y Compose) o diagnosticar pods que ya fallan (salud de servicios).

## Formato de salida
YAML completo corregido y tabla hallazgo | riesgo | corrección.

## Verificación
Todos los contenedores tienen sondas, recursos y securityContext restringido; dry-run o helm lint sin errores.
