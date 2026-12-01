# Órdenes pendientes en SQS

El caso EventPass acepta una orden como pendiente y emite los tickets después de verificar el aforo. La cola no sustituye la base de Órdenes: el productor guarda la orden antes de enviar el mensaje. Tickets no publica mensajes; Lambda consume la cola y llama a Órdenes, Eventos y Tickets. Este recorrido se probó desde API Gateway con órdenes emitidas y rechazadas; los resultados aparecen más abajo.

## Colas de AWS Academy

Desde este repositorio, con AWS CLI configurado en la cuenta del laboratorio:

```sh
python infra/aws/provision_sqs.py
```

El script es idempotente y usa solo `us-east-1`. Crea o reconcilia estas colas estándar:

| Cola | Uso | Configuración |
|---|---|---|
| `eventpass-ordenes-pendientes` | Órdenes guardadas como pendientes, aún sin confirmar aforo. | Visibilidad 120 s, retención 4 días, espera de recepción 20 s, cifrado administrado por SQS. |
| `eventpass-ordenes-fallidas` | Mensajes que agotaron cinco recepciones sin completarse. | Retención 14 días, cifrado administrado por SQS; solo acepta redrive de la cola pendiente. |

El script consulta la cuenta activa y comprueba los ARN antes de asociar la cola de fallos. No guarda credenciales en archivos. El workflow `CD Tickets` lo ejecuta como etapa explícita de provisión cloud para IE5. Si una ejecución falla, se puede repetir sin borrar colas ni mensajes.

## Contrato v1 del mensaje

```json
{
  "version": 1,
  "tipo": "ORDEN_PENDIENTE",
  "ordenId": 901,
  "usuarioId": 12,
  "eventoId": 45,
  "cantidad": 2
}
```

No se envía el JWT del comprador ni una clave de servicio a SQS. Lambda usa `ordenId` para tolerar entregas repetidas, pide primero la reserva idempotente a Eventos y solicita la emisión a Tickets solo si hay aforo. Si falta cupo, registra la orden como `RECHAZADA` y completa el mensaje; los errores transitorios se reintentan y, tras agotar las recepciones, llegan a la cola de fallos. La actualización de estado se implementó en las rutas internas de Órdenes.

## Contrato de Tickets para Lambda

`POST /api/v1/interno/emisiones` acepta el mismo JSON de emisión que la ruta actual de Tickets (`ordenId`, `usuarioId`, `eventoId`, `cantidad`). Exige el encabezado `X-EventPass-Service-Key` igual a `INTERNAL_SERVICE_KEY` configurada localmente; la clave debe tener al menos 32 caracteres. Si queda vacía, la ruta rechaza todas las solicitudes. Un primer pedido válido responde `201`; un reintento idéntico devuelve `200` con los mismos códigos; datos distintos para la misma orden responden `409`.

Esta ruta no consulta el aforo: **Lambda debe reservarlo antes**. La ruta antigua `POST /api/v1/interno/tickets` conserva el JWT del comprador para clientes anteriores, pero no participa en el flujo SQS. La clave compartida se mantiene en el `.env` del manager y en la configuración de Lambda, fuera de Git y SQS. La integración Lambda → Tickets está desplegada y se probó con órdenes reales.

La provisión de las colas se verificó en la cuenta AWS Academy `058264497385`: cifrado SQS activo, redrive hacia la cola de fallos, y envío, recepción y borrado de un mensaje de prueba. Ambas colas quedaron sin mensajes visibles después de la prueba.

## Lambda consumidora

El código está en `lambda_ordenes/handler.py` y usa únicamente la biblioteca estándar de Python 3.12. Se prueba sin AWS ni otros microservicios:

```sh
python -m unittest discover -s infra/aws/lambda_ordenes -p 'test_*.py'
```

`deploy_lambda.py` empaqueta el código, crea o actualiza `eventpass-procesar-ordenes` con `LabRole` en la VPC del manager y crea el disparador de `eventpass-ordenes-pendientes` con `ReportBatchItemFailures`, tamaño de lote 1 y estado inicial **deshabilitado**. El timeout de Lambda es 20 s frente a los 120 s de visibilidad de SQS. El script se puede repetir; si ya existe un disparador activo, una ejecución sin `--enable` no lo apaga.

El workflow CD ejecuta este despliegue después de provisionar SQS. No habilita por sí mismo el disparador ni reemplaza la configuración de endpoints o clave de una función existente.

```sh
python infra/aws/deploy_lambda.py
```

Para habilitarlo después de desplegar Órdenes, Eventos y Tickets, define `ORDENES_BASE_URL`, `EVENTOS_BASE_URL`, `TICKETS_BASE_URL` e `INTERNAL_SERVICE_KEY` en el entorno que ejecuta el script y usa `python infra/aws/deploy_lambda.py --enable`. La clave debe ser la misma que Tickets recibe por su `.env` y tener al menos 32 caracteres. No la publiques en Git ni en SQS. La función se conecta a la subred y grupo de seguridad de las EC2; deben existir reglas de ingreso desde ese grupo para los puertos HTTP de los tres servicios.

### Contratos implementados en los forks de Órdenes y Eventos

- Órdenes guarda y confirma en su base una orden `PENDIENTE` antes de publicar el mensaje. `GET /api/v1/interno/ordenes/{ordenId}` devuelve `ordenId`, `usuarioId`, `eventoId`, `cantidad` y `estado`, con autenticación de servicio. Lambda compara esos datos con SQS antes de producir efectos.
- Órdenes acepta `PATCH /api/v1/interno/ordenes/{ordenId}/estado` con `{"estado":"EMITIDA"}` o `{"estado":"RECHAZADA","motivo":"AFORO_INSUFICIENTE"}`, de forma idempotente y autenticada. Una orden finalizada no puede cambiar al otro estado.
- Eventos expone `POST /api/v1/interno/eventos/{eventoId}/reservas` con `ordenId` y `cantidad`, idempotente por orden. Lambda reconoce la falta de cupos por HTTP `409` y `code: AFORO_INSUFICIENTE` en el JSON. Un `409` con otro código se reintenta y puede terminar en la cola de fallos. Eventos conserva el alias anterior durante la transición.
- Tickets responde a `POST /api/v1/interno/emisiones` con los códigos emitidos. Si falla la actualización final de Órdenes, un reintento vuelve a reservar y emitir con el mismo `ordenId`, sin duplicar la reserva ni los tickets.

La activación inicial se aplazó hasta desplegar los endpoints de Órdenes, Eventos y Tickets y configurar la clave compartida. Si esa configuración falta en otro entorno, la invocación devuelve el identificador en `batchItemFailures` para que SQS no confirme el mensaje como procesado.

En la primera fase de AWS Academy `058264497385` se comprobó que la función quedó `Active` en la VPC del manager, con runtime Python 3.12, timeout de 20 s y mapping SQS inicialmente `Disabled`. Una invocación directa con lote vacío respondió `200` y `{"batchItemFailures":[]}`. El mapping se habilitó después de integrar los cuatro servicios y procesó compras reales.

## Conexión privada Lambda → Tickets

Con manager y worker encendidos, añade `INTERNAL_SERVICE_KEY` de 32 o más caracteres al `.env` local de Tickets, fuera de Git, y ejecuta:

```sh
python infra/aws/configure_tickets_lambda.py
python infra/aws/smoke_tickets.py
```

El primer script sincroniza la clave con `/opt/eventpass/tickets/.env` del manager y con las variables de Lambda, configura `TICKETS_BASE_URL` con la IP privada actual del manager y permite TCP 8081 desde el mismo grupo de seguridad. Conserva las otras variables de Lambda y no habilita SQS. El segundo script espera `401` sin clave y `400` con clave y cuerpo inválido, por lo que no crea tickets. Después de actualizar la imagen de Tickets en Swarm, se puede invocar Lambda directamente con `{"smokeTickets":true}`: devuelve `{"ticketsReachable":true}` solo si alcanza la ruta autenticada y Tickets rechaza el cuerpo inválido.

El 29-11-2026 el [CD manual del fork](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46248735157) publicó la imagen `f3c66c7` en ECR y actualizó Tickets en Swarm. El smoke del manager devolvió `401`/`400`; la invocación directa de Lambda devolvió HTTP `200` y `ticketsReachable: true`. La clave usada en el laboratorio es sencilla y queda únicamente en los entornos, no en el repositorio. En esa fase el mapping SQS seguía deshabilitado; su habilitación y las compras completas se documentan en las secciones siguientes.

## Conexión privada Lambda → Órdenes, Eventos y Tickets

Con los cuatro stacks activos y la misma `INTERNAL_SERVICE_KEY` en sus `.env`, ejecuta desde este repositorio:

```sh
python infra/aws/deploy_lambda.py
python infra/aws/configure_private_lambda.py
python infra/aws/smoke_private_lambda.py
```

El primer script actualiza el código sin habilitar SQS; el segundo conserva la clave y configura las tres URL con la IP privada actual del manager. También verifica que Lambda comparta el grupo de seguridad y habilita solo el tráfico interno a `8083`/`8084` si falta. La sonda invoca Lambda con `smokePrivate`, comprueba `404` autenticado en una orden inexistente y `400` autenticado en solicitudes inválidas de reserva y emisión. No crea órdenes, reservas ni tickets. Un `401`, error de red o respuesta distinta hace fallar la prueba.

Órdenes tiene dos réplicas Swarm, una de las cuales puede ejecutarse en el worker. Ambos nodos requieren `LabInstanceProfile` para que el AWS SDK publique en SQS sin credenciales dentro del contenedor. Antes de activar el consumidor, configura `SQS_ENABLED=true` y la URL de la cola en `/opt/eventpass/ordenes/.env` y vuelve a desplegar su stack; confirma que una orden `PENDIENTE` aparezca en SQS. Luego habilita el mapping de Lambda. Conserva la visibilidad de la cola en 120 s frente al timeout de Lambda de 20 s.

### Prueba real desde el worker

`flow_lab.py` se ejecuta desde un nodo del clúster que alcance los cuatro puertos privados. Registra un comprador de prueba, inicia sesión, crea una orden, espera el estado final y comprueba tickets y aforo sin mostrar el JWT:

```sh
python3 flow_lab.py --manager-ip 172.31.93.167 --event-id 1 --quantity 2 --expect EMITIDA
python3 flow_lab.py --manager-ip 172.31.93.167 --event-id 1 --quantity 9 --expect RECHAZADA
```

El puerto `8080` de Users también debe aceptar tráfico desde el grupo de seguridad del clúster para que el worker ejecute registro/login. En la prueba del 30-11-2026, la primera orden quedó `EMITIDA`, generó dos tickets y redujo el aforo `5→3`; la segunda quedó `RECHAZADA` por `AFORO_INSUFICIENTE`, sin tickets ni cambio de aforo. Un mensaje idéntico de la primera orden llegó a Lambda, que registró `Orden 1 ya finalizada`; PostgreSQL mantuvo exactamente dos tickets y MySQL conservó tres cupos. Un mensaje con `usuarioId` distinto fue rechazado por discrepancia con la orden persistida cinco veces (logs de 12:32 a 12:40 UTC). A las 12:42 UTC la cola `eventpass-ordenes-fallidas` mostró un mensaje visible y la cola fuente quedó vacía. No se alteraron orden, tickets ni aforo.

## API Gateway y compra externa

`provision_gateway.py` crea una HTTP API pública con stage `$default`, VPC Link, ALB **interno** y cuatro target groups privados hacia las réplicas Swarm. El ALB recibe tráfico solo del grupo de seguridad del VPC Link; los puertos `8080`, `8081`, `8083` y `8084` de las EC2 solo aceptan tráfico del ALB o del propio grupo del clúster. Los healthchecks aceptan `200` y `401`: Users/Tickets protegen `/actuator/health` con JWT. El script usa la VPC del manager, dos subredes y la clave `JWT_SECRET_BASE64` del `.env` local de Users, sin escribirla en Git. Requiere AWS Academy activa, manager/worker encendidos y AWS CLI con permisos. Se puede repetir para reconciliar recursos. ALB y EC2 consumen créditos mientras estén encendidos.

En GitHub Actions, el CD de Tickets toma `JWT_SECRET_BASE64` de un secret del fork; localmente, el script acepta esa variable de entorno o el `.env` ignorado de Users. Tras desplegar Tickets, el workflow comprueba el worker, reconcilia Gateway/ALB/VPC Link/autorizador, espera que el enlace y los ocho destinos estén saludables, prueba las rutas públicas y bloqueadas y retira reglas CIDR directas a `8080`/`8081`. Si falta el secreto, la etapa falla sin imprimirlo. Las credenciales temporales AWS del fork también deben renovarse cuando rote AWS Academy. Con `CD_ENABLED=true`, un push a `develop` ejecuta estas etapas; `workflow_dispatch` permite repetirlas manualmente.

El push de `24d2daf` activó [CI Tickets](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46428457580) y [CD Tickets](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46428457454), ambos exitosos. CD publicó la imagen, desplegó Tickets en Swarm, reconcilió los recursos privados del Gateway, pasó `smoke_gateway.py` y ejecutó el cierre de acceso directo. Un intento previo falló por pasar el matcher `200,401` de ALB en formato shorthand de AWS CLI; se corrigió a JSON, se verificó localmente y el siguiente push completó todas las etapas. Los secrets se renovaron con valores del laboratorio sin registrarlos en Git ni en logs.

```sh
python infra/aws/provision_gateway.py
python infra/aws/smoke_gateway.py --gateway-url https://mgwgf1bfod.execute-api.us-east-1.amazonaws.com
python infra/aws/flow_lab.py --gateway-url https://mgwgf1bfod.execute-api.us-east-1.amazonaws.com --event-id 1 --quantity 1 --expect EMITIDA
python infra/aws/flow_lab.py --gateway-url https://mgwgf1bfod.execute-api.us-east-1.amazonaws.com --event-id 1 --quantity 9 --expect RECHAZADA
```

El Gateway expone solo registro y login, consultas de Eventos, operaciones propias de Users, compra/consulta de Órdenes, consulta de tickets propios y validación por STAFF. Las rutas con JWT pasan por `eventpass-gateway-jwt`, una Lambda que comprueba firma HMAC, emisor y expiración; cada microservicio vuelve a aplicar sus permisos por rol. No hay ruta de Gateway para `/api/v1/interno/*`, provisión de STAFF, escritura de Eventos ni `/actuator/*`. Tras las pruebas, `python infra/aws/provision_gateway.py --lock-down` retira reglas CIDR directas a `8080`/`8081`; no elimina SSH ni tráfico interno.

El 30-11-2026 la URL pública respondió `200` al consultar el evento `1`, `401` sin JWT y `403` con token inválido; las rutas internas/administrativas respondieron `404`. Desde esa URL, la orden `4` recorrió Gateway → Swarm → SQS → Lambda → Eventos/Tickets y terminó `EMITIDA` con un ticket y aforo `2→1`. La orden `5` terminó `RECHAZADA` por falta de aforo, sin tickets ni cambio de aforo. Tras retirar el acceso CIDR directo a `8080`/`8081`, la sonda externa volvió a pasar. Los originales de Órdenes y Eventos no se modificaron.

## Despliegue conjunto de Swarm

Desde este repositorio se ejecutó `python scripts/deploy-all-aws-ssm.py` para obtener un plan sin desplegar (`SSM 7bf19963-6427-44c2-b037-9d4f255fa071`) y `python scripts/deploy-all-aws-ssm.py --apply` para reconciliar los cuatro stacks con sus imágenes ECR actuales. La versión final, con login Docker temporal, pasó en `SSM 68556825-ac80-4b69-bfa6-0c9e3a6045f9`. Se comprobaron ocho servicios: Users, Tickets, Eventos y Órdenes `2/2` cada uno, y sus PostgreSQL/MySQL `1/1`. Las APIs estaban repartidas entre manager y worker, ambos `Ready/Active`. `smoke_gateway.py` pasó después de la primera aplicación. El script exige los directorios, `.env` y stacks ya instalados en `/opt/eventpass`; no sustituye el aprovisionamiento inicial del clúster ni mezcla las cuatro bases en un stack único.

### Compra externa durante el escalado

Con el mapping SQS → Lambda en estado `Enabled`, el manager en `2/2` y AWS CLI vigente:

```sh
python infra/aws/flow_scale_lab.py --gateway-url https://mgwgf1bfod.execute-api.us-east-1.amazonaws.com
```

La prueba crea un evento de tres cupos, inicia el escalado de Eventos a tres réplicas, exige observar `2/3` antes de enviar la compra por API Gateway, espera el resultado final de la orden, verifica tickets y aforo, espera `3/3` y restaura `2/2` incluso si falla la compra. Después ejecuta otra compra y comprueba el aforo final. Si el disparador SQS está deshabilitado, se detiene antes de crear datos o escalar.

El 30-11-2026 pasó con el evento `4`: la orden `10` fue aceptada `202/PENDIENTE` durante `2/3` y terminó `EMITIDA` con un ticket y aforo `3→2` mientras aún había `2/3` réplicas. Eventos alcanzó `3/3` y volvió a `2/2`; la orden `11` también terminó `EMITIDA`, con un ticket y aforo `2→1`. El mapping terminó `Enabled` y SQS sin mensajes pendientes. Esto prueba continuidad durante el escalado, no alta disponibilidad de la base MySQL, cuyo volumen sigue fijado al manager.

### Emisión simultánea en Tickets

```sh
python infra/aws/smoke_concurrent_emission.py
```

La sonda envía ocho solicitudes simultáneas con el mismo `ordenId` a la ruta interna del manager. Espera una respuesta `201`, siete `200`, cuerpos idénticos y exactamente dos tickets. Usa la clave local del `.env` de Tickets sin imprimirla. Requiere el código nuevo desplegado en las réplicas Swarm y PostgreSQL accesible; las pruebas unitarias con H2 desactivan el advisory lock mediante `app.emision.advisory-lock=false`.

El 30-11-2026, el push `91581b4` completó [CI](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46518354472) y [CD](https://github.com/git-john-droid/Tickets-EventPass/actions/runs/46518354473) automáticamente. El CD publicó la nueva imagen y la desplegó en Swarm. La sonda SSM `d5d606ec-2c45-4bf2-a8e5-f02eace380f1` ejecutó ocho emisiones para `ordenId=1796074713391281600`: un `201`, siete `200`, una respuesta única con dos tickets. El mapping SQS → Lambda permaneció `Enabled` y la cola fuente sin mensajes visibles ni en proceso.
