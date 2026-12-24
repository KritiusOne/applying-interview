# Diagrama de infraestructura AWS

Vista de despliegue del entorno `dev` en AWS `us-east-2`, según `infra/terraform/`.

```mermaid
flowchart LR
    client["Cliente externo<br/>HTTPS"]

    subgraph aws["AWS us-east-2"]
        apigw["API Gateway HTTP API<br/>8qhebu1bl9 · stage $default<br/>ANY /{proxy+} · AWS_PROXY"]
        scheduler["EventBridge Scheduler<br/>ticketing-dev-expiration-schedule<br/>rate(1 minute) · retries 0"]

        subgraph vpc["VPC default (existente) — subredes y SG default"]
            api_lambda["Lambda API<br/>ticketing-dev-api<br/>FastAPI + Mangum · 25 s · 512 MB"]
            job_lambda["Lambda job<br/>ticketing-dev-expiration-job<br/>release_expired_reservations · 45 s · 512 MB"]
            rds[("RDS PostgreSQL 18.3<br/>database-1 · TLS<br/>fuera de Terraform")]
        end

        subgraph iam["IAM — mínimo privilegio"]
            api_role["Rol Lambda API<br/>logs del grupo propio + ENI"]
            job_role["Rol Lambda job<br/>logs del grupo propio + ENI"]
            sched_role["Rol Scheduler<br/>lambda:InvokeFunction sobre la Lambda del job"]
        end

        subgraph logs["CloudWatch Logs — retención 14 días"]
            lg_api["/aws/lambda/ticketing-dev-api"]
            lg_job["/aws/lambda/ticketing-dev-expiration-job"]
            lg_access["/aws/apigateway/ticketing-dev-http-api<br/>access logs JSON"]
        end

        filter["Metric filter 429<br/>métrica Http429Count"]
        alarms["5 alarmas CloudWatch<br/>errores API, throttles, p95 duración,<br/>5xx API Gateway, 429"]
        sns["SNS ticketing-dev-alarms"]
        email["Suscripción email<br/>(pendiente de confirmar)"]
    end

    client -->|HTTPS| apigw
    apigw -->|integración proxy| api_lambda
    scheduler -->|invoca cada minuto| job_lambda
    api_lambda -->|SQLAlchemy + TLS| rds
    job_lambda -->|SQLAlchemy + TLS| rds

    api_role -.-> api_lambda
    job_role -.-> job_lambda
    sched_role -.-> scheduler
    apigw -.->|permiso de invocación| api_lambda

    api_lambda -.-> lg_api
    job_lambda -.-> lg_job
    apigw -.-> lg_access
    lg_access --> filter
    filter -->|alimenta alarma 429| alarms
    alarms --> sns
    sns --> email
```

## Notas

- Terraform aprovisiona API Gateway, Scheduler, ambas Lambdas, roles IAM,
  log groups, metric filter, alarmas y tema SNS.
- La VPC, subredes, SG `default` y la RDS `database-1` son existentes: se
  referencian con data sources o se administran fuera de Terraform.
- El estado de Terraform es local (no versionado) y contiene secretos; S3 solo
  existe como plantilla de backend remoto en `backend.tf.example`, sin aplicar.
- No incluye S3, SQS/DLQ, Secrets Manager/SSM, NAT, WAF, autorizador en API
  Gateway ni dominio propio. La autenticación es Bearer JWT dentro de FastAPI.
- El Scheduler tiene `maximum_retry_attempts = 0` y no hay alarmas del job.
