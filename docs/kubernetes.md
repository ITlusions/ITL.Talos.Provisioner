# Kubernetes Deployment

Production deployment of the Registration Service on Kubernetes with Traefik ingress and TLS.

---

## Prerequisites

- Kubernetes cluster running Talos HardenedOS (or any k8s)
- Traefik ingress controller installed with a Let's Encrypt `ClusterIssuer` or Traefik's built-in ACME resolver
- A persistent volume provisioner (for the SQLite data volume)
- DNS record for `reg.itlusions.com` pointing to your cluster ingress IP

---

## Namespace

```bash
kubectl create namespace itl-onboarder
```

---

## Secret

```bash
kubectl create secret generic itl-onboarder-env \
  --namespace itl-onboarder \
  --from-literal=ITL_ADMIN_TOKEN="$(openssl rand -hex 32)" \
  --from-literal=ITL_SERVICE_URL="https://reg.itlusions.com"
```

---

## Deployment

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: registration
  namespace: itl-onboarder
spec:
  replicas: 1
  selector:
    matchLabels:
      app: registration
  template:
    metadata:
      labels:
        app: registration
    spec:
      containers:
        - name: registration
          image: ghcr.io/itlusions/itl-talos-onboarder-registration:latest
          ports:
            - containerPort: 8080
          envFrom:
            - secretRef:
                name: itl-onboarder-env
          env:
            - name: ITL_DB_URL
              value: "sqlite:////var/lib/itl-reg/db/machines.db"
            - name: ITL_CONFIG_CACHE_DIR
              value: "/var/lib/itl-reg/configs"
          volumeMounts:
            - name: data
              mountPath: /var/lib/itl-reg
          livenessProbe:
            httpGet:
              path: /healthz
              port: 8080
            initialDelaySeconds: 10
            periodSeconds: 30
          readinessProbe:
            httpGet:
              path: /healthz
              port: 8080
            initialDelaySeconds: 5
            periodSeconds: 10
      volumes:
        - name: data
          persistentVolumeClaim:
            claimName: registration-data
```

---

## PersistentVolumeClaim

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: registration-data
  namespace: itl-onboarder
spec:
  accessModes:
    - ReadWriteOnce
  resources:
    requests:
      storage: 5Gi
```

---

## Service

```yaml
apiVersion: v1
kind: Service
metadata:
  name: registration
  namespace: itl-onboarder
spec:
  selector:
    app: registration
  ports:
    - port: 8080
      targetPort: 8080
```

---

## Traefik IngressRoute

Using Traefik CRDs with Let's Encrypt TLS:

```yaml
apiVersion: traefik.io/v1alpha1
kind: IngressRoute
metadata:
  name: registration
  namespace: itl-onboarder
spec:
  entryPoints:
    - websecure
  routes:
    - match: Host(`reg.itlusions.com`)
      kind: Rule
      services:
        - name: registration
          port: 8080
      middlewares:
        - name: enroll-ratelimit
  tls:
    certResolver: letsencrypt
```

### Rate limit middleware for `/enroll`

```yaml
apiVersion: traefik.io/v1alpha1
kind: Middleware
metadata:
  name: enroll-ratelimit
  namespace: itl-onboarder
spec:
  rateLimit:
    average: 10
    period: 1m
    burst: 5
```

---

## Apply all manifests

```bash
kubectl apply -f deploy/
```

---

## Notes

### SQLite vs PostgreSQL

SQLite works fine for single-replica deployments. For HA (multiple replicas) switch to PostgreSQL:

```
ITL_DB_URL=postgresql+asyncpg://user:pass@postgres-host:5432/itl_reg
```

### Image

The Registration Service `Dockerfile` is in `registration/`. Build and push:

```bash
docker build -t ghcr.io/itlusions/itl-talos-onboarder-registration:latest registration/
docker push ghcr.io/itlusions/itl-talos-onboarder-registration:latest
```

CI/CD should automate this on merge to `main`.
