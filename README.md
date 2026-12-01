# Microservicio Tickets EventPass

Tickets administra los códigos de acceso emitidos para las compras de EventPass. Lambda solicita la emisión después de que Eventos confirma la reserva, cada comprador puede consultar sus propios tickets y STAFF puede validar cada código una sola vez.

Este repositorio contiene el microservicio Tickets, la provisión de SQS y el código de la Lambda que procesa las órdenes pendientes. Tickets se comunica por HTTP/REST y JSON, mantiene su propia base de datos PostgreSQL y no consulta las bases de datos de Users, Eventos u Órdenes. El flujo con los cuatro microservicios y API Gateway se probó en AWS Academy; los comandos y resultados están en [infra/aws/README.md](infra/aws/README.md).

## Qué hace

- Emite un ticket por cada unidad solicitada por Lambda tras una reserva confirmada.
- Genera códigos aleatorios con prefijo `EVP-` y restricción de unicidad en la base de datos.
- Devuelve los tickets existentes si Lambda repite una emisión con los mismos datos para una orden.
- Permite que un comprador consulte sus propios tickets, usando el JWT emitido por Users.
- Permite que STAFF valide un código y marca el ticket como `UTILIZADO`.
- Impide que un ticket utilizado se valide correctamente otra vez.
- Guarda `ordenId`, `usuarioId` y `eventoId` como identificadores externos, sin relaciones JPA entre microservicios.

El servicio no administra eventos, órdenes, reservas ni cuentas. No contempla reembolsos ni cancelaciones de tickets; por eso no expone una operación de eliminación. Los estados implementados son `EMITIDO` y `UTILIZADO`.

## Especificaciones técnicas

| Componente | Especificación |
|---|---|
| Java | 21 |
| Spring Boot | 4.1.1 |
| Construcción | Maven Wrapper |
| Aplicación | Spring Web MVC, Spring Security, Spring Data JPA y Bean Validation |
| Base de datos | PostgreSQL |
| Tokens | JWT HMAC compartido con Users, usando JJWT 0.13.0 |
| Puerto local | 8081 (configurable con `SERVER_PORT`) |

Los componentes administrados por Spring reciben sus dependencias por constructor, señalado explícitamente con `@Autowired`.

Tickets valida la firma HMAC, el emisor `eventpass-users` y la expiración del JWT. El token debe incluir el id del usuario en `sub`, junto con los claims `email` y `rol`, siguiendo el formato que emite Users.

## Endpoints

Todas las rutas están bajo `http://localhost:8081` durante el desarrollo local.

| Método | Ruta | Autenticación | Descripción |
|---|---|---|---|
| `POST` | `/api/v1/interno/tickets` | Bearer JWT de `COMPRADOR` | Ruta heredada para emisión tras una reserva confirmada; no participa en el flujo SQS/Lambda. |
| `POST` | `/api/v1/interno/emisiones` | `X-EventPass-Service-Key` | Permite a Lambda solicitar la emisión después de reservar aforo en Eventos. |
| `GET` | `/api/v1/tickets/mis-tickets?usuarioId={usuarioId}` | Bearer JWT de `COMPRADOR` | Lista los tickets del usuario autenticado. El parámetro debe coincidir con `sub`. |
| `POST` | `/api/v1/tickets/{codigo}/validaciones` | Bearer JWT de `STAFF` | Marca como utilizado un código emitido. No requiere cuerpo. |

`POST /interno/tickets` permanece como alias temporal de `/api/v1/interno/tickets` para clientes anteriores, con las mismas reglas de autenticación. El flujo desplegado usa `/api/v1/interno/emisiones` con clave de servicio; el alias podrá retirarse cuando ya no tenga consumidores.

La ruta `/api/v1/interno/emisiones` no acepta el JWT del comprador como credencial de servicio. Configura `INTERNAL_SERVICE_KEY` con al menos 32 caracteres para habilitarla; si está vacía, responde `401`. Una clave incorrecta también responde `401`. No guardes la clave en el repositorio ni en los mensajes SQS. La emisión mantiene la idempotencia por `ordenId`: primera llamada `201`, reintento idéntico `200`. El contrato del mensaje y la provisión de colas están en [infra/aws/README.md](infra/aws/README.md).

La Lambda de `infra/aws/lambda_ordenes` verifica la orden guardada, reserva aforo en Eventos, pide la emisión a Tickets y actualiza el estado de Órdenes. El disparador SQS está habilitado en el laboratorio y se probó con compras emitidas, rechazadas y mensajes repetidos; [infra/aws/README.md](infra/aws/README.md) registra la configuración y la evidencia. El CI ejecuta pruebas independientes de la Lambda además de Maven y Docker.

La conexión privada Lambda → Tickets ya se probó en AWS: la función alcanza `/api/v1/interno/emisiones` con la clave de servicio configurada fuera de Git. La prueba envía un cuerpo inválido y no crea registros. La configuración reproducible y las pruebas están en [infra/aws/README.md](infra/aws/README.md).

### Emitir tickets

`POST /api/v1/interno/tickets`

Headers: `Authorization: Bearer <JWT del comprador>` y `Content-Type: application/json`.

Solicitud:

```json
{
  "ordenId": 901,
  "usuarioId": 12,
  "eventoId": 45,
  "cantidad": 2
}
```

Primera emisión: `201 Created`.

```json
{
  "ordenId": 901,
  "tickets": [
    {"ticketId": 3001, "codigo": "EVP-7KQ4XH9M2W3A"},
    {"ticketId": 3002, "codigo": "EVP-8N5T3Y6P4Z2B"}
  ]
}
```

Cada identificador debe ser positivo y `cantidad` mayor que cero. El `usuarioId` debe coincidir con el `sub` del JWT. Si se repite la solicitud después de una emisión completada y coinciden `ordenId`, `usuarioId`, `eventoId` y `cantidad`, Tickets responde `200 OK` con los mismos códigos. Si una orden existente recibe datos distintos, responde `409 Conflict`.

### Consultar tickets del comprador

`GET /api/v1/tickets/mis-tickets?usuarioId=12`

Requiere JWT de `COMPRADOR`; `usuarioId` debe coincidir con el `sub`. Responde `200 OK` con los tickets del comprador ordenados del más reciente al más antiguo. Si no tiene tickets, devuelve una lista vacía `[]`.

```json
[
  {
    "ticketId": 3001,
    "codigo": "EVP-7KQ4XH9M2W3A",
    "ordenId": 901,
    "eventoId": 45,
    "estado": "EMITIDO"
  }
]
```

Si el `usuarioId` no coincide con el usuario autenticado, responde `403 Forbidden`.

### Validar un ticket

`POST /tickets/EVP-7KQ4XH9M2W3A/validaciones`

Requiere JWT de `STAFF`. La primera validación correcta bloquea el registro durante la transición de estado para evitar aceptar dos validaciones simultáneas del mismo ticket.

Primera validación: `200 OK`.

```json
{
  "codigo": "EVP-7KQ4XH9M2W3A",
  "estado": "UTILIZADO",
  "valido": true
}
```

Si el código ya fue utilizado, responde `409 Conflict`.

```json
{
  "codigo": "EVP-7KQ4XH9M2W3A",
  "estado": "UTILIZADO",
  "valido": false,
  "mensaje": "El código ya fue utilizado."
}
```

Un código inexistente responde `404 Not Found`.

### Respuestas de error

Los errores de validación y de negocio tienen esta forma:

```json
{
  "codigo": "CONFLICTO_TICKET",
  "mensaje": "La orden ya tiene tickets asociados con datos distintos a la solicitud"
}
```

La respuesta de código ya utilizado mantiene el formato específico definido en el contrato, con `codigo`, `estado`, `valido` y `mensaje`.

| Estado | Uso habitual |
|---|---|
| `400 Bad Request` | Campos obligatorios ausentes o valores no positivos en la emisión. |
| `401 Unauthorized` | Falta el JWT o su firma, emisor o vigencia no son válidos. |
| `403 Forbidden` | El rol no permite la operación o el `usuarioId` no coincide con el JWT. |
| `404 Not Found` | No existe el código solicitado para validar. |
| `409 Conflict` | Datos diferentes para una orden ya emitida o ticket ya utilizado. |

## Flujos de Tickets

### Emisión y consulta

```mermaid
sequenceDiagram
    actor Comprador
    participant Users
    participant Gateway as API Gateway
    participant Ordenes
    participant SQS
    participant Lambda
    participant Eventos
    participant Tickets
    participant DB as PostgreSQL de Tickets
    Comprador->>Users: Inicia sesión
    Users-->>Comprador: JWT con sub y rol COMPRADOR
    Comprador->>Gateway: POST /api/v1/ordenes + JWT
    Gateway->>Ordenes: Compra autenticada
    Ordenes->>Ordenes: Guarda orden PENDIENTE y outbox
    Ordenes-->>Comprador: 202 + orden PENDIENTE
    Ordenes->>SQS: Publica ORDEN_PENDIENTE
    SQS->>Lambda: Entrega mensaje
    Lambda->>Ordenes: Verifica orden persistida
    Lambda->>Eventos: Reserva aforo con clave de servicio
    Eventos-->>Lambda: Reserva confirmada
    Lambda->>Tickets: POST /api/v1/interno/emisiones + clave de servicio
    Tickets->>Tickets: Bloquea ordenId y comprueba idempotencia
    Tickets->>DB: Guarda un ticket por unidad
    DB-->>Tickets: Tickets persistidos
    Tickets-->>Lambda: 201 + ordenId y códigos
    Lambda->>Ordenes: PATCH estado EMITIDA
    Comprador->>Gateway: GET /api/v1/tickets/mis-tickets + JWT
    Gateway->>Tickets: Consulta autenticada
    Tickets->>DB: Busca tickets del sub autenticado
    DB-->>Tickets: Tickets propios
    Tickets-->>Comprador: 200 + lista de tickets
```

Órdenes responde antes de la reserva. Lambda coordina la reserva y la emisión tras consumir SQS; Tickets no consulta directamente Eventos ni Órdenes. Si no hay aforo, Lambda marca la orden `RECHAZADA` sin pedir tickets. La ruta heredada con JWT queda fuera de este flujo.

### Validación de acceso

```mermaid
sequenceDiagram
    actor Staff as STAFF de puerta
    participant Tickets
    participant DB as PostgreSQL de Tickets
    Staff->>Tickets: POST /api/v1/tickets/{codigo}/validaciones + JWT
    Tickets->>Tickets: Valida firma, emisor, expiración y rol STAFF
    Tickets->>DB: Bloquea y consulta el ticket
    alt Ticket en estado EMITIDO
        Tickets->>DB: Cambia estado a UTILIZADO
        DB-->>Tickets: Cambio persistido
        Tickets-->>Staff: 200 + valido true
    else Ticket ya utilizado
        Tickets-->>Staff: 409 + valido false
    end
```

### Propiedad de datos

| Servicio | Datos que administra relacionados con este flujo |
|---|---|
| Users | Usuarios, credenciales, roles y emisión del JWT. |
| Eventos | Eventos, aforo y reservas. |
| Órdenes | Orden, comprador, evento, cantidad y estado de la compra. |
| Tickets | Código, orden asociada, comprador, evento y estado del ticket. |

Cada servicio accede a su propia base de datos. Tickets persiste `usuarioId`, `eventoId` y `ordenId` como identificadores, no como relaciones JPA remotas.

## Ejecutar en entorno local

### Requisitos

- JDK 21.
- Docker Desktop con Docker Compose para levantar PostgreSQL local, o una instancia PostgreSQL compatible.
- Microservicio Users para obtener los JWT de comprador y STAFF.
- Maven Wrapper incluido en el repositorio; no es necesario instalar Maven por separado.

### 1. Configurar variables locales

Desde la raíz del repositorio, crea `.env` a partir del ejemplo solo si todavía no existe:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Si ya tienes un `.env`, consérvalo y actualiza ahí `DB_URL`, `DB_PASSWORD` y `DB_HOST_PORT`; no lo sobrescribas. El `JWT_SECRET_BASE64` debe seguir coincidiendo con Users.

Variables reconocidas:

| Variable | Uso | Predeterminado |
|---|---|---|
| `DB_URL` | URL JDBC de PostgreSQL. | `jdbc:postgresql://localhost:5434/eventpass_tickets` |
| `DB_USERNAME` | Usuario de PostgreSQL. | `postgres` |
| `DB_PASSWORD` | Contraseña local de PostgreSQL. | `tickets_local_dev` en el ejemplo |
| `DB_HOST_PORT` | Puerto publicado en el host para PostgreSQL. | `5434` |
| `SERVER_PORT` | Puerto HTTP. | `8081` |
| `JWT_SECRET_BASE64` | Clave Base64 para validar la firma; obligatoria y compartida con Users. | Sin valor |
| `JWT_ISSUER` | Emisor requerido en el JWT. | `eventpass-users` |

`JWT_SECRET_BASE64` debe tener exactamente el mismo valor que en Users. No copies una clave de ejemplo si Users está usando otra. `.env` está excluido de Git; no lo compartas ni lo subas. Los valores de contraseña incluidos son solo para desarrollo local; puedes cambiarlos, pero usa el mismo `DB_PASSWORD` en la aplicación y en Compose. Hibernate usa `ddl-auto=update` para crear o actualizar las tablas locales durante el desarrollo.

### 2. Levantar PostgreSQL con Docker Compose

El Compose crea únicamente la base `eventpass_tickets` y la publica en `127.0.0.1:5434`. El volumen `eventpass-tickets-postgres-data` conserva los datos al detener el contenedor.

```powershell
docker compose -f compose.postgres.yaml up -d
docker compose -f compose.postgres.yaml ps
```

Este archivo levanta la base de datos, no la aplicación Tickets. Para detener PostgreSQL sin borrar su volumen:

```powershell
docker compose -f compose.postgres.yaml down
```

### 3. Iniciar la aplicación

En Windows, desde la raíz del repositorio:

```powershell
.\mvnw.cmd spring-boot:run
```

La API queda disponible en `http://localhost:8081` (o en el puerto configurado en `SERVER_PORT`).

### 4. Probar con Postman

1. Inicia Users y Tickets.
2. Inicia sesión en Users con una cuenta `COMPRADOR` mediante `POST http://localhost:8080/api/v1/auth/login` y conserva el `token` y `usuario.id` de la respuesta.
3. Envía `POST http://localhost:8081/api/v1/interno/tickets` con ese JWT como Bearer y con `usuarioId` igual a `usuario.id`. Usa un `ordenId` nuevo y una cantidad positiva.
4. Repite la solicitud con los mismos valores; espera `200` y los mismos tickets. Cambia la cantidad para esa orden y espera `409`.
5. Consulta `GET http://localhost:8081/api/v1/tickets/mis-tickets?usuarioId={usuario.id}`. Prueba otro ID y confirma `403`.
6. Inicia sesión con una cuenta `STAFF` y valida un código mediante `POST http://localhost:8081/api/v1/tickets/{codigo}/validaciones`. Repite la llamada y confirma `409`.
7. Prueba una ruta protegida sin token (`401`) y una operación con rol incorrecto (`403`).

### Pruebas automatizadas independientes

Desde la raíz del repositorio, ejecuta `.\mvnw.cmd test`. La prueba inicia Tickets con una base H2 en memoria y genera JWT exclusivamente de prueba. Comprueba emisión, reintento idempotente por la ruta temporal, consulta, validación por STAFF y acceso sin token. No requiere levantar PostgreSQL, Users, Órdenes ni Eventos. Para verificar PostgreSQL real y el flujo entre servicios, usa el Compose y Postman descritos arriba.

### Ejecutar Tickets y PostgreSQL en contenedores

Con Docker Desktop activo y `.env` configurado como en el paso 1, desde la raíz del repositorio:

```powershell
docker compose -f compose.postgres.yaml -f compose.app.yaml up -d --build
docker compose -f compose.postgres.yaml -f compose.app.yaml ps
```

La API queda en `http://localhost:8081`. `compose.app.yaml` se combina con `compose.postgres.yaml`: el primero añade Tickets y el segundo mantiene la base propia. Dentro de la red de Compose se usa `postgres:5432`, aunque desde el host la base sigue en `127.0.0.1:5434`. La URL JDBC del `.env` sirve para ejecutar Java en el host; el Compose la reemplaza solo dentro del contenedor. El secreto JWT del `.env` debe coincidir con el de Users para probar el flujo entre ambos.

Para detener ambos servicios sin borrar el volumen de PostgreSQL:

```powershell
docker compose -f compose.postgres.yaml -f compose.app.yaml down
```

El Dockerfile compila con JDK 21 y ejecuta con JRE 21 Alpine; separa las capas de dependencias y aplicación para aprovechar la caché. La imagen corre con UID 10001, sin permisos de root. Compose añade filesystem de solo lectura, `/tmp` temporal y elimina capacidades Linux. `.dockerignore` excluye `.env`, tests, resultados de compilación y metadatos locales del contexto de build. Las variables se cargan en el contenedor al iniciarlo; no se incorporan a la imagen. Para esta práctica se puede conservar la contraseña simple del ejemplo en un `.env` local, sin subir ese archivo a Git. El secreto JWT compartido debe seguir teniendo al menos 256 bits.

### Desplegar Tickets con Docker Swarm

`stack.swarm.yaml` es distinto del Compose local: usa una imagen ya construida, una red overlay y dos réplicas de Tickets. PostgreSQL tiene una réplica y un volumen local fijado al nodo con la etiqueta `eventpass_db=true`; no se publica su puerto. El archivo local `compose.postgres.yaml` se conserva para desarrollar sin Swarm.

En el primer nodo manager Linux, con Docker Engine instalado, inicia el clúster usando su IP privada:

```sh
sh scripts/init-swarm.sh <IP_PRIVADA_MANAGER>
```

Inicia el clúster una sola vez para ambos repositorios. Si ya lo hiciste desde Users, no repitas este comando. Para añadir un worker, obtén el comando en el manager con `docker swarm join-token worker` y ejecútalo en el worker. Para añadir otro manager, usa `docker swarm join-token manager`; conserva la etiqueta `eventpass_db=true` solo en el nodo que posee los volúmenes de PostgreSQL. No guardes ni compartas los tokens de unión. Los puertos `2377/tcp`, `7946/tcp+udp` y `4789/udp` deben permitir tráfico entre nodos dentro de la red privada; `8081/tcp` permite probar la API desde el origen autorizado.

En el manager, desde este repositorio y con `.env` local configurado, despliega una imagen disponible en todos los nodos:

```sh
sh scripts/deploy-swarm.sh <URI_IMAGEN_TICKETS>
docker stack services eventpass-tickets
docker service ps eventpass-tickets_tickets
```

El URI puede apuntar a un registro privado como Amazon ECR. Antes de desplegar, inicia sesión en ese registro con Docker CLI; esto no requiere una sesión de Docker Hub en Docker Desktop. En un Swarm de un solo nodo donde ya existe `eventpass-tickets:local`, puedes omitir el URI y ejecutar `sh scripts/deploy-swarm.sh` para probar sin publicar la imagen. El script carga `.env` en su propio proceso y no lo incorpora a la imagen. No ejecutes `docker stack config` en una terminal compartida: expande las variables configuradas. `JWT_SECRET_BASE64` debe coincidir con el de Users.

Para demostrar escalado y comprobar que la API responde:

```sh
docker service scale eventpass-tickets_tickets=3
docker stack services eventpass-tickets
docker service scale eventpass-tickets_tickets=2
```

El stack se elimina con `docker stack rm eventpass-tickets`. El volumen de PostgreSQL queda en el nodo etiquetado. Este despliegue de práctica mantiene una sola base: si se pierde ese nodo, la base no tiene conmutación automática. La alta disponibilidad de datos requeriría PostgreSQL administrado o almacenamiento compartido. Users y Tickets se despliegan como stacks separados, cada uno con su base propia.

### Despliegue conjunto de los cuatro microservicios

`scripts/deploy-all-swarm.sh` coordina los cuatro archivos `stack.swarm.yaml` de Users, Tickets, Eventos y Órdenes. Conserva una red y una base por stack, y carga cada `.env` solo en su proceso. Requiere que los cuatro directorios y sus imágenes ECR ya existan en `/opt/eventpass` del manager; la instalación inicial de cada uno se hace con su CD o script individual. Para revisar y volver a aplicar las imágenes actualmente desplegadas desde AWS CLI local:

```sh
python scripts/deploy-all-aws-ssm.py
python scripts/deploy-all-aws-ssm.py --apply
```

El primer comando solo imprime el plan; el segundo envía el orquestador mediante SSM, ejecuta `docker stack deploy` para los cuatro stacks y exige cuatro APIs `2/2` y cuatro bases `1/1`. Muestra los nodos que ejecutan cada API y verifica las imágenes. En el manager también se puede ejecutar `sh /opt/eventpass/deploy-all-swarm.sh --plan` o `--apply`; para una primera instalación admite cuatro URI ECR con SHA completo en orden Users, Tickets, Eventos y Órdenes. El login a ECR usa una configuración temporal de Docker que se elimina al terminar. No se imprimen las variables de los `.env`.

En la prueba del 30-11-2026, manager y worker estaban `Ready/Active`; las cuatro APIs quedaron `2/2`, repartidas entre ambos nodos, y PostgreSQL/MySQL `1/1` por servicio. La sonda del Gateway pasó después del despliegue conjunto. Los IDs de SSM y el resultado se registran en `infra/aws/README.md`.

En AWS Academy (`us-east-1`), la imagen `eventpass-tickets:<commit>` se publica en un repositorio privado de ECR y se despliega desde el manager junto con Users. El clúster usa dos EC2 Amazon Linux 2023 y una etiqueta `eventpass_db=true` en el nodo con los volúmenes PostgreSQL. La autenticación en ECR se obtiene con AWS CLI y `docker login --password-stdin`; no requiere iniciar sesión en Docker Desktop.

En la prueba multinodo, Tickets alcanzó `2/2` réplicas repartidas entre manager y worker, escaló a `3/3` y volvió a `2/2`. La emisión con un JWT obtenido de Users respondió `201`, y la consulta desde el otro nodo respondió `200` con el ticket creado.

### Integración continua

`.github/workflows/ci.yml` se activa al publicar `develop`. En un runner Ubuntu 24.04 configura Java 21, ejecuta `./mvnw verify` con las pruebas independientes y construye la imagen Docker. Usa caché Maven, permisos de repositorio de solo lectura y revisiones fijas de las acciones oficiales.

También puede iniciarse manualmente desde la pestaña Actions del fork, seleccionando `CI Tickets` y la rama `develop`.

Para ejecutar CI durante el laboratorio, `develop` también se publica en el [fork de git-john-droid](https://github.com/git-john-droid/Tickets-EventPass), configurado localmente como remoto `ci`. `origin` sigue siendo el repositorio de entrega; las ramas feature permanecen locales.

### Despliegue continuo (CD)

`.github/workflows/cd.yml` está preparado para ejecutarse en el fork. Repite `mvnw verify`, construye una imagen etiquetada con el SHA completo del commit y la publica en ECR. Si el manager está encendido, usa Systems Manager Run Command para actualizar `stack.swarm.yaml` y `scripts/deploy-swarm.sh` en `/opt/eventpass/tickets`, desplegar en Swarm y esperar Tickets `2/2` y PostgreSQL `1/1`. El archivo `.env` debe existir previamente en ese directorio del manager; el workflow no lo almacena ni lo envía. El secreto JWT de Tickets debe coincidir con el de Users.

El stack usa `restart_policy: any` para recuperar aplicación y PostgreSQL tras reiniciar una EC2. El CD comprueba también que la imagen solicitada sea la que Swarm conserva y que la actualización no haya terminado en rollback.

En cada sesión de AWS Academy hay que renovar en el fork los secretos de Actions `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` y `AWS_SESSION_TOKEN`. El workflow puede iniciarse manualmente en `develop`. Para permitir que también se ejecute al publicar `develop`, configura la variable de Actions `CD_ENABLED=true` cuando el laboratorio esté listo. Si el manager está apagado, una ejecución automática publica la imagen y omite el despliegue; una ejecución manual informa el problema.

La ejecución manual [CD Tickets](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46221739952) completó Maven, ECR, SSM y Swarm con la imagen `724fa457ba8a5ce500a0601d9ba0bd39cd9607dd`. Tickets quedó `2/2` y PostgreSQL `1/1`. Junto con Users se probó registro `201`, login `200`, emisión `201` y consulta `200` desde nodos distintos. Las EC2 se detuvieron tras la prueba. El disparo automático por push sigue desactivado mientras el laboratorio está apagado.

Para demostrar CD desde un push, enciende ambos nodos, renueva los secretos AWS del fork y activa `CD_ENABLED` con `gh variable set CD_ENABLED --body true -R git-john-droid/Tickets-EventPass`. Publica `develop` en el remoto `ci`, revisa que el workflow termine con la imagen del commit publicado y desactiva el disparo con `gh variable delete CD_ENABLED -R git-john-droid/Tickets-EventPass` antes de detener el laboratorio.

Esto se probó con el [CI](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46240310381) y [CD](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46240310408) disparados por el push de `cee1507ac99da93a803c71029cbd4ee9909309b6`: ambos pasaron y Swarm ejecutó esa imagen con Tickets `2/2` y PostgreSQL `1/1`. `CD_ENABLED` se eliminó después de la prueba.

Para repetir la demostración de CI/CD desde un commit de documentación, primero verifica que las credenciales temporales del laboratorio estén vigentes en el fork y que `CD_ENABLED=true`. Con `develop` local por delante de ambos remotos, publica el mismo commit en `origin` y luego en `ci`. El segundo push activa Actions en el fork; comprueba el SHA en CI, CD, ECR y `eventpass-tickets_tickets` antes de concluir que el despliegue terminó. No se necesita publicar ninguna rama `docs/*`.

## Alcance y decisiones

- En el flujo asíncrono, Lambda solicita la emisión solo después de que Eventos confirmó una reserva. La ruta de servicio exige `X-EventPass-Service-Key`.
- La ruta heredada con JWT de `COMPRADOR` sigue disponible mientras se integran los otros repositorios; un comprador con ese JWT puede invocarla directamente. Se retirará tras verificar el flujo nuevo.
- Los reintentos posteriores a una emisión completada son idempotentes. Las emisiones de una misma orden se serializan con un advisory lock transaccional de PostgreSQL sobre `ordenId`, compartido por ambas réplicas; tras la primera transacción, las demás leen los tickets existentes. La restricción única `(orden_id, numero_en_orden)` sigue como defensa de la base. Las pruebas H2 desactivan ese lock específico de PostgreSQL; `infra/aws/smoke_concurrent_emission.py` comprueba el comportamiento real en Swarm.
- El 30-11-2026 la prueba en Swarm con ocho emisiones simultáneas de una orden terminó con un `201`, siete `200` y los mismos dos tickets en todas las respuestas. El [CI](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46518354472) y [CD](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46518354473) del código desplegado pasaron.
- No hay flujo de reembolso o cancelación en el contrato actual. Tickets no libera aforo y no borra tickets; esa coordinación correspondería a Orders y Events si el alcance cambiara.
- Las colas SQS, la Lambda consumidora y API Gateway están desplegados. Órdenes y Eventos operan en Swarm desde forks del estudiante, sin modificar los repositorios originales del equipo. La sonda `smokePrivate` comprobó las tres rutas internas sin escribir datos. El flujo real desde API Gateway, con JWT, cruzó Swarm → SQS → Lambda → Eventos/Tickets/Órdenes: emitió un ticket para una compra con cupo y rechazó otra sin cupo. Un duplicado anterior no creó tickets adicionales y un mensaje inválido llegó a la DLQ. Los comandos, protección de rutas y resultados están en `infra/aws/README.md`. Faltan los PR y el video individual.

## Información del proyecto

- Puerto local coordinado: Users `8080`, Tickets `8081`, Orders `8083`.
- El contrato entre servicios se documenta en `Contrato_Comunicacion_EventPass.md`, mantenido por el equipo fuera de este repositorio.
- Los cambios funcionales se integran primero en `develop`; `main` se reserva para versiones y releases.
